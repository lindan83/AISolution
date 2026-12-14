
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

import os
from typing import Any, Dict, Optional

from PIL import Image
from google import genai
from google.genai import types

from .llm_provider import LLMProvider
from .llm_request import LLMRequest


class GeminiProvider(LLMProvider):
    def __init__(self, model: str = 'gemini-2.5-pro'):
        # 初始化授权
        super().__init__()
        os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = 'gemini_auth.json'
        os.environ['GOOGLE_GENAI_USE_VERTEXAI'] = 'True'
        os.environ['GOOGLE_CLOUD_LOCATION'] = 'us-central1'
        self.client = genai.Client()
        self.model = model

    def generate(self, req: LLMRequest) -> Optional[str]:
        contents = []
        if req.system:
            contents.append(req.system)
        if req.prompt:
            contents.append(req.prompt)
        if req.image_paths:
            for image_path in req.image_paths:
                contents.append(Image.open(image_path))
        kwargs: Dict[str, Any] = {
            "model": self.model,
            "contents": contents,
        }
        if req.response_format:
            config_kwargs: Dict[str, Any] = {"response_mime_type": "application/json"}
            schema = self._extract_json_schema(req.response_format)
            if schema:
                config_kwargs["response_schema"] = schema
            try:
                kwargs["config"] = types.GenerateContentConfig(**config_kwargs)
            except Exception:
                kwargs["config"] = types.GenerateContentConfig(response_mime_type="application/json")

        remaining = req.remaining_timeout()
        if req.is_inactive():
            raise TimeoutError('LLM request deadline expired before transport')
        if remaining is not None:
            config = kwargs.get('config') or types.GenerateContentConfig()
            config.http_options = types.HttpOptions(timeout=max(1, int(remaining * 1000)), retry_options=types.HttpRetryOptions(attempts=1))
            kwargs['config'] = config
        response = self.client.models.generate_content(**kwargs)

        # 统计usage
        usage = getattr(response, 'usage_metadata', None)
        if usage:
            self._accumulate_usage(getattr(usage, "prompt_token_count", 0), getattr(usage, "candidates_token_count", 0),
                                   getattr(usage, "total_token_count", 0))

        return response.text

    def name(self) -> str:
        return f'Gemini-{self.model}'

    def supported_models(self) -> list:
        models = self.client.models.list()
        supported = []
        for model in models:
            actions = (
                getattr(model, "supported_actions", None)
                or getattr(model, "supported_generation_methods", None)
            )
            if actions:
                normalized_actions = {
                    str(action).replace("_", "").lower()
                    for action in actions
                }
                if "generatecontent" not in normalized_actions:
                    continue

            name = self._normalize_model_name(getattr(model, "name", None))
            if name:
                supported.append(name)

        return sorted(set(supported))

    @staticmethod
    def _normalize_model_name(name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        name = str(name)
        if "/models/" in name:
            return name.rsplit("/models/", 1)[1]
        if name.startswith("models/"):
            return name.split("/", 1)[1]
        return name

    @staticmethod
    def _extract_json_schema(response_format: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not response_format:
            return None
        if response_format.get("type") == "json_schema":
            json_schema = response_format.get("json_schema") or {}
            return json_schema.get("schema") or (json_schema if "type" in json_schema else None)
        if response_format.get("type") in {"object", "array", "string", "number", "integer", "boolean"}:
            return response_format
        return None
