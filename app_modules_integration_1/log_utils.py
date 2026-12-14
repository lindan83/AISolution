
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

import inspect
import logging

logger = logging.getLogger(__name__)
logger.setLevel(logging.DEBUG)
ch = logging.StreamHandler()
ch.setLevel(logging.DEBUG)
ch.setFormatter(logging.Formatter('%(asctime)s - %(filename)s:%(lineno)d - %(levelname)s - %(message)s'))
logger.addHandler(ch)


def log(message: str, level: int = logging.INFO, *args, **kwargs):
    """记录日志"""

    # 获取调用方，避免输出 filename 为本文件而是获取真实来源文件
    frame = inspect.currentframe()
    outer = inspect.getouterframes(frame)[1]
    filename = outer.filename
    lineno = outer.lineno

    extra = kwargs.get('extra', {})
    extra.update({'filename_override': filename, 'lineno_override': lineno})
    kwargs['extra'] = extra

    _log_with_override(level, message, *args, **kwargs)


def _log_with_override(level, message, *args, **kwargs):
    record = logger.makeRecord(logger.name, level, fn=kwargs['extra'].get('filename_override'),
                               lno=kwargs['extra'].get('lineno_override'), msg=message, args=args, exc_info=None)
    logger.handle(record)
