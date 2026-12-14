
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import logging
import os
import re
import sys
import traceback
from functools import wraps
from pathlib import Path

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG)
    ch.setFormatter(logging.Formatter('%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s'))
    logger.addHandler(ch)


def redact_log_text(value):
    text = str(value)
    for key, secret in os.environ.items():
        if secret and (key.startswith('LLM_') or any(word in key.upper()
                for word in ('TOKEN', 'PASSWORD', 'SECRET', 'API_KEY', 'INDEX_URL'))):
            text = text.replace(secret, '<redacted>')
    return re.sub(r'(https?://)[^\s/@]+:[^\s/@]+@', r'\1<redacted>@', text)


def log(message: str, level: int = logging.INFO, *args, **kwargs):
    """Log caller location, complete exception details and sanitized messages."""
    frame = sys._getframe(kwargs.pop('stacklevel', 1))
    extra = kwargs.get('extra') or {}
    record = logger.makeRecord(logger.name, level,
        fn=extra.get('filename_override', frame.f_code.co_filename),
        lno=extra.get('lineno_override', frame.f_lineno), msg=message, args=args, exc_info=None)
    text = record.getMessage()
    exception = kwargs.get('exc_info')
    if exception:
        info = sys.exc_info() if exception is True else exception
        if info[0] is not None:
            text += '\n' + ''.join(traceback.format_exception(*info))
    record.msg, record.args = redact_log_text(text), ()
    logger.handle(record)


def log_error(message, error=None):
    if error is not None:
        message += '\n' + ''.join(traceback.format_exception(type(error), error, error.__traceback__))
    log(message, logging.ERROR, stacklevel=2)
    if error is not None:
        error._task_error_logged = True


def log_diagnostic_file(path, level=logging.ERROR):
    """Replay complete diagnostics without truncation, through the task logger."""
    path = Path(path)
    if not path.is_file():
        return
    log(f'Diagnostic log: {path}', level, stacklevel=2)
    with path.open(encoding='utf-8', errors='replace') as stream:
        chunk = ''
        for line in stream:
            chunk += redact_log_text(line)
            if len(chunk) >= 16000:
                log(chunk.rstrip('\n'), level, stacklevel=2)
                chunk = ''
        if chunk:
            log(chunk.rstrip('\n'), level, stacklevel=2)


def log_exceptions(stage):
    """Log escaping errors at an API boundary without changing failure semantics."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except Exception as error:
                if not getattr(error, '_task_error_logged', False):
                    log_error(f'{stage} failed', error)
                    error._task_error_logged = True
                raise
        return wrapped
    return decorate
