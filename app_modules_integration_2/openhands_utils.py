"""Shared, lazy OpenHands configuration for audit and compile-repair agents."""

# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_modules_integration_2'
    if _PackagePath(__file__).resolve().parent.name != __package__:
        import types as _package_types
        _package = _package_types.ModuleType(__package__)
        _package.__path__ = [str(_PackagePath(__file__).resolve().parent)]
        _package_sys.modules.setdefault(__package__, _package)
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

import logging
import os

logger = logging.getLogger(__name__)


def require_openhands() -> None:
    """Dependencies must be provisioned before a task; never mutate hosts via pip."""
    try:
        from openhands.sdk import Agent, Conversation, LLM, Tool
        from openhands.tools.file_editor import FileEditorTool
        from openhands.tools.task_tracker import TaskTrackerTool
        from openhands.tools.terminal import TerminalTool
    except ImportError as error:
        raise RuntimeError("OpenHands SDK/tools unavailable in this interpreter; provision openhands-sdk and openhands-tools") from error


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

