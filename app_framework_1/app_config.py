
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_1'
    _package_sys.modules.setdefault(__package__ + '.' + _PackagePath(__file__).stem,
                                    _package_sys.modules[__name__])

from pathlib import Path
from typing import Optional

from .llm_provider import LLMProvider


class AppConfig:
    """工程配置信息"""

    def __init__(self,
                 appid: str,
                 app_version:str,
                 appname: str,
                 packagename: str,
                 platform: str,
                 architecture: str,
                 design_dir: Path,
                 try_build: bool,
                 use_cache: bool,
                 version: str,
                 output: Path,
                 llm_provider: LLMProvider,
                 namespace: Optional[str] = None,
                 description_override: Optional[str] = None,
                 platform_description_override: Optional[str] = None
                 ):
        self.appid = appid
        self.app_version = app_version
        self.appname = appname
        self.packagename = packagename
        self.namespace = namespace or packagename
        self.platform = platform
        self.architecture = architecture
        self.design_dir = design_dir
        self.try_build = try_build
        self.use_cache = use_cache
        self.version = version
        self.output = output
        self.app_output_dir = output / appid
        self.project_dir = self.app_output_dir / "project"
        description_path = design_dir / f'{appid.lower()}_description.txt'
        if description_override is None and not description_path.exists():
            raise FileNotFoundError(description_path.name)
        self.description = description_override if description_override is not None else description_path.read_text(encoding='utf-8')
        platform_path = design_dir / f'platform_{platform}_prompt.txt'
        if platform_description_override is None and not platform_path.exists():
            raise FileNotFoundError(platform_path.name)
        self.platform_description = platform_description_override if platform_description_override is not None else platform_path.read_text(encoding='utf-8')
        self.llm_provider = llm_provider
