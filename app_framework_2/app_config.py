
# Support direct execution while keeping every project import package-local.
if __package__ in (None, ''):
    import sys as _package_sys
    from pathlib import Path as _PackagePath
    _package_sys.path.insert(0, str(_PackagePath(__file__).resolve().parent.parent))
    __package__ = 'app_framework_2'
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
        from .technical_baselines import require_mvvm, technical_baseline, platform_requirements
        self.architecture = require_mvvm(architecture)
        self.technical_baseline = technical_baseline(platform)
        self.language = self.technical_baseline['language']
        self.design_dir = design_dir
        self.try_build = try_build
        self.use_cache = use_cache
        self.version = version
        self.output = output
        self.app_output_dir = output / appid
        self.project_dir = self.app_output_dir / "project"
        if description_override is None and (design_dir / 'interaction_document.json').is_file():
            from .interaction_inputs import app_description, load_interaction_design
            description_override = app_description(load_interaction_design(design_dir, appid=appid))
        if description_override is None:
            raise FileNotFoundError('interaction_document.json')
        self.description = description_override
        self.platform_description = platform_requirements(platform)
        if platform_description_override is not None and platform_description_override != self.platform_description:
            raise ValueError('Custom platform requirements cannot override the fixed UI technical baseline')
        self.llm_provider = llm_provider
