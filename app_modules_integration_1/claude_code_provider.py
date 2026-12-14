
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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

from .llm_provider import LLMProvider
from .llm_request import LLMRequest


class ClaudeCodeProvider(LLMProvider):
    """
    Claude Code CLI Provider.

    依赖：
        1. 本机已安装 Claude Code CLI
           macOS / Linux / WSL:
             curl -fsSL https://claude.ai/install.sh | bash

        2. 已完成登录：
             claude auth login

    说明：
        - 这里调用的是 Claude Code CLI，不是 Anthropic Messages API。
        - Claude Code 更适合“本地工程/代码仓库上下文”的任务。
        - image_paths 会以“本地文件路径说明”的方式附加到 prompt 中，
          由 Claude Code 自行读取/理解；它不是 OpenAI 那种 base64 image_url 直传。
    """

    _MODEL_ALIASES = [
        "default",
        "sonnet",
        "opus",
        "haiku",
        "opusplan",
    ]

    _KNOWN_MODELS = [
        "claude-opus-4-7",
        "claude-sonnet-4-6",
        "claude-opus-4-6",
        "claude-opus-4-5-20251101",
        "claude-haiku-4-5-20251001",
        "claude-sonnet-4-5-20250929",
    ]

    def __init__(self,
                 model: Optional[str] = None,
                 cli_path: str = "claude",
                 cwd: Optional[str] = None,
                 timeout: Optional[int] = 600,
                 permission_mode: Optional[str] = None,
                 tools: Optional[str] = None,
                 bare: bool = False,
                 max_turns: Optional[int] = None,
                 extra_args: Optional[List[str]] = None,
                 use_stdin: bool = True,
                 no_session_persistence: bool = True,
                 ):
        """
        :param model: Claude Code 模型，例如 "sonnet"、"opus"、"claude-opus-4-7"。
                      None 表示使用 Claude Code 默认配置。
        :param cli_path: claude 命令路径，默认 "claude"。
        :param cwd: Claude Code 执行目录。建议传项目根目录。
        :param timeout: subprocess 超时时间，单位秒。
        :param permission_mode:
            Claude Code 权限模式，例如：
              - "default"
              - "acceptEdits"
              - "plan"
              - "auto"
              - "dontAsk"
              - "bypassPermissions"
        :param tools:
            限制 Claude Code 可用工具，例如：
              - "" 禁用所有工具
              - "default" 默认工具
              - "Read"
              - "Read,Grep,Glob"
              - "Bash,Edit,Read"
        :param bare:
            是否开启 --bare。脚本化调用建议开启，减少自动发现 hooks、skills、plugins、
            MCP、CLAUDE.md 等带来的不确定性。
            如果你希望 Claude Code 自动读取项目 CLAUDE.md，可以传 False。
        :param max_turns: 限制 agentic turns，例如 1、3、5。
        :param extra_args: 额外 CLI 参数。
        """
        super().__init__()
        self.model = model
        self.cli_path = cli_path
        self.cwd = cwd
        self.timeout = timeout
        self.permission_mode = permission_mode
        self.tools = tools
        self.bare = bare
        self.max_turns = max_turns
        self.extra_args = extra_args or []
        self.use_stdin = use_stdin
        self.no_session_persistence = no_session_persistence

    def generate(self, req: LLMRequest) -> Optional[str]:
        remaining = req.remaining_timeout()
        if req.is_inactive():
            raise TimeoutError('LLM request deadline expired before subprocess')
        timeout = self.timeout
        if remaining is not None:
            timeout = min(timeout, remaining) if timeout is not None else remaining
        prompt = self._build_prompt(req)
        cmd = self._build_cmd(req, prompt)

        run_kwargs: Dict[str, Any] = {
            "cwd": self.cwd,
            "env": os.environ.copy(),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "universal_newlines": True,
            "timeout": timeout,
            "check": False,
        }

        if self.use_stdin:
            run_kwargs["input"] = prompt

        try:
            result = subprocess.run(cmd, **run_kwargs)
        except FileNotFoundError as e:
            raise RuntimeError(
                "未找到 Claude Code CLI。请先安装 Claude Code，并确保 `claude` 命令在 PATH 中。"
            ) from e
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"Claude Code 调用超时，timeout={timeout}s") from e

        if result.returncode != 0:
            raise RuntimeError(
                "Claude Code 调用失败\n"
                f"cmd: {self._redact_cmd(cmd)}\n"
                f"returncode: {result.returncode}\n"
                f"stderr:\n{result.stderr}\n"
                f"stdout:\n{result.stdout}"
            )

        return self._parse_response(result.stdout)

    def name(self) -> str:
        return f"ClaudeCode-{self.model}" if self.model else "ClaudeCode"

    def supported_models(self) -> list:
        models = set(self._MODEL_ALIASES)
        models.update(self._KNOWN_MODELS)
        models.update(self._models_from_cli_help())
        return sorted(models)

    def _models_from_cli_help(self) -> List[str]:
        timeout = 10
        if self.timeout is not None:
            timeout = min(max(int(self.timeout), 1), timeout)

        try:
            result = subprocess.run(
                [self.cli_path, "--help"],
                cwd=self.cwd,
                env=os.environ.copy(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                timeout=timeout,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
            return []

        text = f"{result.stdout}\n{result.stderr}"
        return self._extract_models_from_text(text)

    @classmethod
    def _extract_models_from_text(cls, text: str) -> List[str]:
        models = set()
        models.update(re.findall(r"\bclaude-(?:opus|sonnet|haiku)-[A-Za-z0-9_.-]+\b", text))

        for alias in cls._MODEL_ALIASES:
            if re.search(rf"(?<![A-Za-z0-9_-]){re.escape(alias)}(?![A-Za-z0-9_-])", text):
                models.add(alias)

        return sorted(models)


    def _build_cmd(self, req: LLMRequest, prompt: str) -> List[str]:
        cmd = [
            self.cli_path,
            "-p",
            "--output-format",
            "json",
        ]

        if self.bare:
            cmd.append("--bare")

        if self.no_session_persistence:
            cmd.append("--no-session-persistence")

        if self.model:
            cmd.extend(["--model", self.model])

        if self.permission_mode:
            cmd.extend(["--permission-mode", self.permission_mode])

        if self.tools is not None:
            cmd.extend(["--tools", self.tools])

        if self.max_turns is not None:
            cmd.extend(["--max-turns", str(self.max_turns)])

        if req.system:
            cmd.extend(["--append-system-prompt", req.system])

        json_schema = self._extract_json_schema(req.response_format)
        if json_schema:
            cmd.extend(["--json-schema", json.dumps(json_schema, ensure_ascii=False)])

        cmd.extend(self.extra_args)

        if self.use_stdin:
            # Avoid OS command-line length limits for large prompts.
            # Claude Code supports piped content in print mode; keep a small positional query.
            cmd.append(
                "Read the full task from stdin. Return only the requested result. "
                "If a JSON schema is provided, obey it exactly."
            )
        else:
            # Do not add `--` here: Claude Code docs show the prompt as a positional argument.
            cmd.append(prompt)

        return cmd

    def _build_prompt(self, req: LLMRequest) -> str:
        parts: List[str] = []

        if req.prompt:
            parts.append(req.prompt)

        if req.image_paths:
            image_lines = []
            for image_path in req.image_paths:
                path = Path(image_path).expanduser()
                if self.cwd and not path.is_absolute():
                    path = Path(self.cwd) / path
                image_lines.append(f"- {path.resolve()}")

            parts.append(
                "\n\n以下是本次请求关联的图片文件路径。"
                "请在需要时读取这些本地文件并结合图片内容回答：\n"
                + "\n".join(image_lines)
            )

        if req.response_format and not self._extract_json_schema(req.response_format):
            # 兼容 OpenAI 的 {"type": "json_object"} 这类格式。
            # Claude Code 更推荐 --json-schema；没有 schema 时只能通过 prompt 约束。
            response_type = req.response_format.get("type")
            if response_type == "json_object":
                parts.append(
                    "\n\n请只返回合法 JSON，不要返回 Markdown，不要使用 ```json 代码块。"
                )

        return "\n".join(parts)

    def _parse_response(self, stdout: str) -> Optional[str]:
        """
        Claude Code --output-format json 常见结构大致包含：
            {
              "result": "...",
              "usage": {
                "input_tokens": 123,
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": 456
              },
              ...
            }

        如果解析失败，则退化返回 stdout。
        """
        text = stdout.strip()
        if not text:
            return None

        data = self._loads_json_output(text)
        if data is None:
            return text

        usage = data.get("usage") or {}
        input_tokens = (
            int(usage.get("input_tokens") or 0)
            + int(usage.get("cache_creation_input_tokens") or 0)
            + int(usage.get("cache_read_input_tokens") or 0)
        )
        output_tokens = int(usage.get("output_tokens") or 0)
        self._add_usage(input_tokens, output_tokens)

        if "structured_output" in data:
            return json.dumps(data.get("structured_output"), ensure_ascii=False)

        # 普通文本结果
        if "result" in data:
            result = data.get("result")
            if result is None:
                return None
            if isinstance(result, str):
                return result
            return json.dumps(result, ensure_ascii=False)

        # 兜底：返回完整 JSON 字符串，避免吞结果
        return json.dumps(data, ensure_ascii=False)

    @staticmethod
    def _loads_json_output(text: str) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(text)
            return data if isinstance(data, dict) else {"result": data}
        except json.JSONDecodeError:
            pass

        # Fallback for rare cases where warnings/logs surround the JSON envelope.
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start : end + 1])
                return data if isinstance(data, dict) else {"result": data}
            except json.JSONDecodeError:
                return None
        return None

    def _add_usage(self, input_tokens: int, output_tokens: int) -> None:
        total_tokens = input_tokens + output_tokens

        # Compatible with LLMProvider implementations that define _accumulate_usage.
        accumulate = getattr(self, "_accumulate_usage", None)
        if callable(accumulate):
            accumulate(input_tokens, output_tokens, total_tokens)
            return

        # Compatible with the simple LLMProvider scaffold used in this project.
        self.total_input_tokens = getattr(self, "total_input_tokens", 0) + input_tokens
        self.total_output_tokens = getattr(self, "total_output_tokens", 0) + output_tokens
        self.total_tokens = getattr(self, "total_tokens", 0) + total_tokens

    @staticmethod
    def _extract_json_schema(response_format: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """
        兼容 OpenAI response_format 常见写法：

        1. OpenAI structured output:
            {
              "type": "json_schema",
              "json_schema": {
                "name": "xxx",
                "schema": {...}
              }
            }

        2. 直接传 Claude Code 可用 schema:
            {
              "type": "object",
              "properties": {...},
              "required": [...]
            }

        3. 普通 JSON object:
            {
              "type": "json_object"
            }
           这种没有 schema，无法转成 --json-schema。
        """
        if not response_format:
            return None

        if response_format.get("type") == "json_schema":
            json_schema = response_format.get("json_schema") or {}

            if "schema" in json_schema:
                return json_schema["schema"]

            # 有些调用方可能直接把 schema 内容放在 json_schema 下
            if "type" in json_schema:
                return json_schema

            return None

        # 如果本身就是 JSON Schema
        if response_format.get("type") in {
            "object",
            "array",
            "string",
            "number",
            "integer",
            "boolean",
        }:
            return response_format

        return None

    @staticmethod
    def _redact_cmd(cmd: List[str]) -> str:
        redacted: List[str] = []
        skip_next = False
        for part in cmd:
            if skip_next:
                redacted.append("<redacted>")
                skip_next = False
                continue
            redacted.append(part)
            if part in {"--append-system-prompt", "--json-schema"}:
                skip_next = True
        return " ".join(redacted)
