"""Native UI request scheduling: shared retry, timeout and lifecycle for both modes."""

import logging
import math
import random
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from queue import Empty, Queue


def is_context_length_error(error):
    """Detect provider context-limit errors, including errors wrapped by a gateway."""
    if getattr(error, 'code', None) == 'context_length_exceeded':
        return True
    message = str(error).lower()
    return any(marker in message for marker in (
        'context_length_exceeded', 'context length exceeded', 'contextwindowexceeded',
        'exceeds the context window', 'maximum context length',
        'prompt is too long', 'input is too long for the model',
    ))


def retry_details(error):
    if is_context_length_error(error):
        return False, False, None
    response = getattr(error, 'response', None)
    status = getattr(error, 'status_code', None) or getattr(response, 'status_code', None) or getattr(error, 'code', None)
    message = str(error).lower()
    limited = status == 429 or bool(re.search(r'\b429\b|rate.?limit|too many requests|quota', message))
    transient = status in {408, 500, 502, 503, 504} or any(term in message for term in (
        'timeout', 'timed out', 'connection reset', 'connection error', 'temporarily unavailable', '502', '503', '504'))
    headers = getattr(response, 'headers', None) or getattr(error, 'headers', None) or {}
    raw = headers.get('retry-after') or headers.get('Retry-After') or getattr(error, 'retry_after', None)
    delay = None
    if raw is not None:
        try:
            delay = max(0.0, float(raw))
        except (ValueError, TypeError):
            try:
                date = parsedate_to_datetime(str(raw))
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                delay = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (ValueError, TypeError, OverflowError):
                pass
    return limited, limited or transient, delay


class ParallelRequestScheduler:
    """Bounded workers with a shared request-start gate and rate-limit cooldown."""
    def __init__(self, provider, workers=3, qps=0.5, max_attempts=8, timeout_seconds=600):
        from .log_utils import log
        if workers < 1 or not math.isfinite(qps) or qps <= 0 or max_attempts < 1 or timeout_seconds <= 0:
            raise ValueError('workers, qps, attempts and timeout must be positive')
        self.provider = provider
        self.workers = workers
        self.interval = 1 / qps
        self.max_attempts = max_attempts
        self.timeout_seconds = timeout_seconds
        self.queue = Queue()
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.next_start = 0.0
        self.cooldown_until = 0.0
        self.active = set()
        self.threads = [threading.Thread(target=self._worker, daemon=True, name=f'interaction-llm-{i+1}')
                        for i in range(workers)]
        for thread in self.threads:
            thread.start()
        log(f'UI builder parallel requests: workers={workers} qps={qps} max_attempts={max_attempts}')

    def submit(self, req, cb, name=''):
        with self.lock:
            if self.closed.is_set():
                raise RuntimeError('UI builder request scheduler is closed')
            self.queue.put((req, cb, name))

    def _acquire(self, req):
        while not self.closed.is_set() and not req.is_inactive():
            with self.lock:
                now = time.monotonic()
                delay = max(self.next_start, self.cooldown_until) - now
                if delay <= 0:
                    self.next_start = now + self.interval
                    return True
            remaining = req.remaining_timeout()
            self.closed.wait(min(delay, 0.1, remaining if remaining is not None else delay))
        return False

    def _pause(self, req, seconds):
        end = time.monotonic() + seconds
        while not self.closed.is_set() and not req.is_inactive():
            delay = end - time.monotonic()
            if delay <= 0:
                return
            remaining = req.remaining_timeout()
            self.closed.wait(min(delay, 0.1, remaining if remaining is not None else delay))

    def _execute(self, req, name):
        # Analysis requests previously had no transport deadline. In parallel mode,
        # start their deadline when a worker takes ownership, not while queued.
        from .log_utils import log
        if req.deadline is None:
            req.deadline = time.monotonic() + self.timeout_seconds
        for attempt in range(self.max_attempts):
            if not self._acquire(req):
                req.error = TimeoutError(f'Request cancelled/deadline expired: {name}')
                return None
            try:
                result = self.provider.generate(req)
                if req.is_inactive():
                    req.error = TimeoutError(f'Request deadline expired: {name}')
                    return None
                req.error = None
                return result
            except Exception as error:
                req.error = error
                limited, retryable, retry_after = retry_details(error)
                if not retryable or attempt + 1 == self.max_attempts or req.is_inactive():
                    return None
                delay = max(min(30, 2 ** attempt) + random.random(), retry_after or 0)
                if limited:
                    with self.lock:
                        self.cooldown_until = max(self.cooldown_until, time.monotonic() + delay)
                log(f'UI builder retry: task={name} attempt={attempt+1}/{self.max_attempts} '
                    f'rate_limited={limited} wait_s={delay:.2f} error={error}', logging.WARNING)
                self._pause(req, delay)
        return None

    def _worker(self):
        from .log_utils import log
        while not self.closed.is_set():
            try:
                req, cb, name = self.queue.get(timeout=0.1)
            except Empty:
                continue
            with self.lock:
                self.active.add(req)
                if self.closed.is_set():
                    req.cancelled.set()
            try:
                result = self._execute(req, name)
                try:
                    cb(result)
                except Exception as error:
                    log(f'UI builder callback failed: task={name} error={error}', logging.ERROR)
            finally:
                with self.lock:
                    self.active.discard(req)
                self.queue.task_done()

    def close(self):
        from .log_utils import log
        with self.lock:
            self.closed.set()
            for req in self.active:
                req.cancelled.set()
        while True:
            try:
                req, cb, name = self.queue.get_nowait()
            except Empty:
                break
            req.cancelled.set()
            req.error = TimeoutError(f'Request scheduler closed: {name}')
            try:
                cb(None)
            except Exception as error:
                log(f'UI builder callback failed: task={name} error={error}', logging.ERROR)
            finally:
                self.queue.task_done()


class Scheduler(ParallelRequestScheduler):
    """Serial scheduler using the same implementation with one worker."""

    def __init__(self, provider, qps=0.5, retries=8, timeout_seconds=600):
        super().__init__(provider, workers=1, qps=qps, max_attempts=retries,
                         timeout_seconds=timeout_seconds)
