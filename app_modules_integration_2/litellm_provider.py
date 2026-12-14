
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

import base64
import mimetypes
import os
from io import BytesIO
from typing import Optional

from openai import OpenAI

from .llm_provider import LLMProvider
from .llm_request import LLMRequest


class LiteLLMProvider(LLMProvider):
    """
        LiteLLM Responses API Provider

        适用于：
        1. 文本生成
        2. 图片 + 文本多模态输入
        3. reasoning model，例如 gpt-5.5
        4. 结构化 JSON 输出
    """

    def __init__(self):
        super().__init__()

        key = os.environ.get("LLM_API_KEY")
        if not key:
            raise RuntimeError("Please set the LLM_API_KEY environment variable.")

        model = os.getenv("LLM_MODEL")
        if not model:
            raise RuntimeError("Please set the LLM_MODEL environment variable.")

        base_url = os.getenv("LLM_BASE_URL")
        if not base_url:
            raise RuntimeError("Please set the LLM_BASE_URL environment variable.")

        self.client = OpenAI(base_url=base_url, api_key=key)
        self.model = model

        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_tokens = 0

    def generate(self, req: LLMRequest) -> Optional[str]:
        """
        生成内容
        :param req:请求对象
        :return: JSON输出
        """
        input_items = self._build_input_items(req)

        kwargs = {
            "model": self.model,
            "input": input_items
        }

        # system 指令
        if req.system:
            kwargs["instructions"] = req.system

        # reasoning effort：替代 temperature 控制的一部分
        reasoning = self._build_reasoning(req)
        if reasoning:
            kwargs["reasoning"] = reasoning

        # 结构化
        text_config = self._build_text_config(req)
        if text_config:
            kwargs["text"] = text_config

        remaining = req.remaining_timeout()
        if req.is_inactive():
            raise TimeoutError('LLM request deadline expired before transport')
        client = self.client.with_options(timeout=remaining, max_retries=0) if remaining is not None else self.client
        response = client.responses.create(**kwargs)

        # 统计usage
        self._accumulate_response_usage(response)

        return self._extract_output_text(response)

    def name(self) -> str:
        return f"OpenAI-{self.model}"

    def supported_models(self) -> list:
        """查询支持的模型列表"""
        models = self.client.models.list()
        return sorted([model.id for model in models])

    def _build_input_items(self, req: LLMRequest) -> list:
        """
        构建输入，此处不含system部分
        :param req: 请求对象
        :return:
        """
        user_content = []

        if req.prompt:
            user_content.append({
                "type": "input_text",
                "text": req.prompt
            })

        if req.image_paths:
            for image_path in req.image_paths:
                user_content.append({
                    "type": "input_image",
                    "image_url": f"data:{self._mime(image_path)};base64,{self._encode_image(image_path)}"
                })

        if not user_content:
            user_content.append({
                "type": "input_text",
                "text": ""
            })

        return [
            {
                "role": "user",
                "content": user_content
            }
        ]


    def _build_reasoning(self, req: LLMRequest) -> Optional[dict]:
        """
        根据req.mode控制 reasoning effort
        - fast
        - balanced
        - precise
        - creative
        - repair

        :param req: 请求对象
        :return:
        """

        mode = getattr(req, "mode", "balanced")

        if mode == "fast":
            return {
                "effort":"low"
            }
        if mode == "precise":
            return {
                "effort":"high"
            }
        if mode == "repair":
            return {
                "effort":"high"
            }
        if mode == "creative":
            return {
                "effort":"medium"
            }
        return {
            "effort":"medium"
        }


    @staticmethod
    def _build_text_config(req: LLMRequest) -> Optional[dict]:
        """
        输出结构化配置
        :param req:
        :return:
        """

        if not req.response_format:
            return None

        # 已经是Responses API的text配置
        response_format = req.response_format
        if "format" in response_format:
            return response_format

        # JSON mode
        if response_format.get("type") == "json_object":
            return {
                "format": {
                    "type":"json_object"
                }
            }

        # JSON schema
        if response_format.get("type") == "json_schema":
            json_schema = response_format.get("json_schema", {})
            return {
                "format": {
                    "type":"json_schema",
                    "name": json_schema.get("name", "response_schema"),
                    "schema": json_schema.get("schema", {}),
                    "strict": json_schema.get("strict", True)
                }
            }

        # 兜底
        return {
            'format': response_format
        }


    def _accumulate_response_usage(self, response):
        """
        统计usage
        :param response: 响应数据
        :return:
        """
        usage = getattr(response, "usage", None)
        if not usage:
            return

        input_tokens = getattr(usage, "input_tokens", 0) or 0
        output_tokens = getattr(usage, "output_tokens", 0) or 0
        total_tokens = getattr(usage, "total_tokens", 0) or (input_tokens + output_tokens)
        self._accumulate_usage(input_tokens, output_tokens, total_tokens)


    @staticmethod
    def _extract_output_text(response) -> Optional[str]:
        """
        优先使用output_text
        如果 SDK 版本较旧或某些返回结构没有 output_text，
        则从 response.output 里做兜底提取。
        :param response: 响应结果
        :return:
        """

        output_text = getattr(response, "output_text", None)
        if output_text:
            return output_text

        output = getattr(response, "output", None)
        if not output:
            return None

        texts = []

        for item in output:
            content = getattr(item, "content", None)
            if not content:
                continue

            for part in content:
                part_type = getattr(part, "type", None)
                text = getattr(part, "text", None)
                if part_type == "output_text" and text:
                    texts.append(text)

        if texts:
            return "\n".join(texts)
        return None

    @staticmethod
    def _encode_image(image_path: str) -> str:
        """读取图片并编码"""
        with open(image_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")

    @staticmethod
    def _mime(path):
        """获取图片的MIME类型"""
        mime, _ = mimetypes.guess_type(path)
        return mime or "image/png"

    @staticmethod
    def _encode_image_obj(image):
        """
        编码Image对象
        :param image:
        :return:
        """
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        return base64.b64encode(buffer.getvalue()).decode("utf-8")
