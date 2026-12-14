"""Shared, lazy OpenHands configuration for audit and compile-repair agents."""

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
import importlib
import subprocess
import sys
import site
import re
import tempfile
import hashlib
from pathlib import Path
from .log_utils import log, log_exceptions, redact_log_text

logger = logging.getLogger(__name__)


class OpenHandsDependencyError(RuntimeError):
    """The repair interpreter cannot load its required SDK/tools."""


def _import_openhands():
    from openhands.sdk import Agent, Conversation, LLM, Tool
    from openhands.tools.file_editor import FileEditorTool
    from openhands.tools.task_tracker import TaskTrackerTool
    from openhands.tools.terminal import TerminalTool


def _redact_install_output(text):
    return redact_log_text(text)


def _missing_openhands(error):
    return isinstance(error, ModuleNotFoundError) and (
        error.name == 'openhands' or (error.name or '').startswith(('openhands.sdk', 'openhands.tools')))


def _install_openhands_packages():
    # Serialize installations sharing a Python environment on Linux/macOS workers.
    identity = hashlib.sha256(os.path.realpath(sys.executable).encode()).hexdigest()[:20]
    lock_path = Path(tempfile.gettempdir()) / f'ai-gen-code-openhands-{identity}.lock'
    with lock_path.open('a') as lock:
        if os.name == 'posix':
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            _import_openhands()
            return  # Another worker may have installed the packages while we waited.
        except ImportError as error:
            if not _missing_openhands(error):
                raise
        command = [sys.executable, '-m', 'pip', 'install', '--disable-pip-version-check',
                   '--no-input', '--timeout', '30', '--retries', '1',
                   'openhands-sdk', 'openhands-tools']
        log('Installing missing OpenHands SDK/tools with Python %s', logging.WARNING, sys.executable)
        try:
            result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=180)
        except subprocess.TimeoutExpired as error:
            output = error.output or ''
            if isinstance(output, bytes):
                output = output.decode(errors='replace')
            log(output, logging.ERROR)
            raise OpenHandsDependencyError('OpenHands installation timed out after 180s; Python='
                + sys.executable + '\n' + _redact_install_output(output)[-12000:]) from error
        except OSError as error:
            raise OpenHandsDependencyError('Cannot start OpenHands installation; Python='
                                           + sys.executable + '; ' + str(error)) from error
        output = _redact_install_output(result.stdout or '')
        if output:
            log(output, logging.ERROR if result.returncode else logging.INFO)
        if result.returncode:
            raise OpenHandsDependencyError(f'OpenHands installation failed: pip exit={result.returncode}; '
                                           f'Python={sys.executable}\n{output[-12000:]}')
        log('OpenHands pip installation completed; verifying imports with %s', logging.INFO, sys.executable)
        importlib.invalidate_caches()
        # pip may fall back to a user site that did not exist when this process started.
        if site.ENABLE_USER_SITE:
            user_site = site.getusersitepackages()
            if Path(user_site).is_dir():
                site.addsitedir(user_site)
        _import_openhands()


@log_exceptions('OpenHands dependency initialization')
def require_openhands() -> None:
    """Install missing SDK/tools in this repair interpreter, then verify their imports."""
    log('OpenHands interpreter: executable=%s prefix=%s version=%s',
        logging.INFO, sys.executable, sys.prefix, sys.version.split()[0])
    try:
        _import_openhands()
    except ImportError as error:
        if not _missing_openhands(error):
            raise OpenHandsDependencyError('OpenHands import failed; Python='
                                           + sys.executable + '; ' + str(error)) from error
        try:
            _install_openhands_packages()
        except OpenHandsDependencyError:
            raise
        except (ImportError, OSError) as install_error:
            raise OpenHandsDependencyError('OpenHands remains unavailable after installation; Python='
                                           + sys.executable + '; ' + str(install_error)) from install_error


@log_exceptions('OpenHands model initialization')
def build_openhands_llm():
    options = {}
    for env, option in (("LLM_API_KEY", "api_key"), ("LLM_MODEL", "model"),
                        ("LLM_PROVIDER", "provider"), ("LLM_BASE_URL", "base_url")):
        value = os.environ.get(env)
        if not value:
            raise RuntimeError(f"Please set the {env} environment variable.")
        options[option] = value
    provider = options.pop("provider")
    if "/" not in options["model"]:
        options["model"] = f"{provider}/{options['model']}"
    from openhands.sdk import LLM
    apply_litellm_usage_compat_patch()

    def uses_responses_api(self) -> bool:
        return True

    # Keep the SDK's LLM type so conversation serialization and restoration agree.
    LLM.uses_responses_api = uses_responses_api
    logger.info("OpenHands API mode: responses")
    return LLM(**options)


def apply_litellm_usage_compat_patch() -> None:
    """Patch LiteLLM usage wrappers for OpenHands versions that access optional cache fields directly.

    Some LiteLLM versions omit or delete prompt_tokens_details.cache_creation_tokens
    when the provider does not return cache-write usage. Certain OpenHands releases
    read that attribute directly instead of via getattr(..., 0), causing:
    'PromptTokensDetailsWrapper' object has no attribute 'cache_creation_tokens'.
    Returning 0 for absent optional cache counters keeps accounting compatible and
    does not change request/response behavior.
    """
    try:
        from litellm.types import utils as litellm_utils
    except Exception as patch_error:
        logger.warning("Skip LiteLLM usage compatibility patch: %s", type(patch_error).__name__)
        return

    cls = getattr(litellm_utils, "PromptTokensDetailsWrapper", None)
    if cls is None or getattr(cls, "_xcreditech_usage_compat_patched", False):
        return

    original_getattr = getattr(cls, "__getattr__", None)
    optional_zero_fields = {
        "cache_creation_tokens",
        "cache_write_tokens",
        "cached_tokens",
        "cache_read_input_tokens",
    }

    def compat_getattr(self, name):
        if name in optional_zero_fields:
            if name == "cache_creation_tokens":
                for alias in ("cache_write_tokens", "cache_creation_input_tokens"):
                    try:
                        value = original_getattr(self, alias) if original_getattr else object.__getattribute__(self, alias)
                    except Exception:
                        value = None
                    if value is not None:
                        return value
            if name == "cache_write_tokens":
                for alias in ("cache_creation_tokens", "cache_creation_input_tokens"):
                    try:
                        value = original_getattr(self, alias) if original_getattr else object.__getattribute__(self, alias)
                    except Exception:
                        value = None
                    if value is not None:
                        return value
            return 0
        if original_getattr:
            return original_getattr(self, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    cls.__getattr__ = compat_getattr
    cls._xcreditech_usage_compat_patched = True

