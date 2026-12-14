
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_modules_integration_1'
    if _PackagePath(__file__).resolve().parent.name != __package__:
        import types as _package_types
        _package = _package_types.ModuleType(__package__)
        _package.__path__ = [str(_PackagePath(__file__).resolve().parent)]
        _package_sys.modules.setdefault(__package__, _package)
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

from typing import Any, Dict, List, Optional
import threading
import time


class LLMRequest:
    """
    请求参数对象
    mode的含义
    fast      -> reasoning.effort = low
    balanced  -> reasoning.effort = medium
    precise   -> reasoning.effort = high
    creative  -> reasoning.effort = medium
    repair    -> reasoning.effort = high
    """

    def __init__(self,
                 prompt: str,
                 image_path: Optional[str] = None,
                 image_paths: Optional[List[str]] = None,
                 system: Optional[str] = None,
                 response_format: Optional[Dict[str, Any]] = None,
                 mode: str = "balanced",
                 timeout_seconds: Optional[float] = None):
        self.prompt = prompt
        self.system = system
        self.response_format = response_format
        if image_paths:
            self.image_paths = image_paths
        elif image_path:
            self.image_paths = [image_path]
        else:
            self.image_paths = []
        self.mode = mode
        self.deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        self.cancelled = threading.Event()
        self.error = None

    def remaining_timeout(self):
        return max(0.0, self.deadline - time.monotonic()) if self.deadline is not None else None

    def is_inactive(self):
        return self.cancelled.is_set() or (self.deadline is not None and self.remaining_timeout() <= 0)
