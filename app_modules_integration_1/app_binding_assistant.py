#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Generate non-interactive app binding suggestions.

脚本定位：两阶段集成中的“绑定分析阶段”。
它只根据 screens_manifest/api_manifest/自然语言需求生成结构化建议，
不直接修改 APP 源码；后续代码插槽补全应读取本脚本输出再生成代码。
"""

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


import argparse
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common_utils import extract_json, safe_json, write_file, resolve_api_input_path, resolve_app_input_path, validate_input_path
from .llm_request import LLMRequest
from .log_utils import log

SCRIPT_VERSION = "v1"


API_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "app_api_bindings",
        "strict": False,
        "schema": {
            "type": "object",
            "additionalProperties": True,
            "required": ["schemaVersion", "kind", "module", "bindings"],
            "properties": {
                "schemaVersion": {"type": "integer"},
                "kind": {"type": "string"},
                "module": {"type": "string"},
                "bindings": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
            },
        },
    },
}


KEYWORD_ALIASES = {
    "mobile": ["mobile", "phone", "手机号", "电话", "号码"],
    "otp": ["otp", "验证码", "verify", "verification"],
    "login": ["login", "signin", "登录"],
    "password": ["password", "密码", "pwd"],
    "register": ["register", "signup", "注册"],
    "reset": ["reset", "forget", "forgot", "重置", "忘记"],
    "home": ["home", "首页", "status", "状态"],
    "kyc": ["kyc", "profile", "资料", "认证", "实名"],
    "loan": ["loan", "borrow", "credit", "贷款", "借款", "授信"],
    "apply": ["apply", "submit", "申请", "提交"],
    "repay": ["repay", "repayment", "还款"],
    "history": ["history", "record", "记录", "历史"],
    "transaction": ["transaction", "流水", "资金", "trade"],
    "detail": ["detail", "详情"],
    "list": ["list", "列表", "分页"],
    "user": ["user", "用户", "personal", "个人"],
    "logout": ["logout", "登出", "退出"],
    "send": ["send", "发送", "resend"],
    "check": ["check", "检查", "校验", "是否", "registered"],
}


NON_API_TEXT = ["返回", "back", "arrow", "tab", "about", "官网", "email", "whatsapp", "浏览器", "拨号"]
BINDING_OUTPUT_FILE_BY_MODULE = {
    "api": "app_api_bindings.json",
}

PARAMETER_SOURCE_TYPES = {
    "state": {
        "description": "当前页面 UI 状态，例如输入框、选择器、开关、日期等。",
        "examples": ["state.mobile", "state.password", "state.otp"],
        "implementationHint": "后续代码生成时映射到当前页面/Presenter/ViewModel/Reducer 持有的页面状态。",
    },
    "route": {
        "description": "页面跳转参数，例如上一个页面传入的 mobile、loanId、orderId。",
        "examples": ["route.mobile", "route.loanId", "route.orderId"],
        "implementationHint": "后续代码生成时从 navigation arguments、Intent extras 或路由对象读取。",
    },
    "flow": {
        "description": "跨页面业务流程临时状态，例如注册、登录、重置密码流程中的中间值。",
        "examples": ["flow.mobile", "flow.verifyToken", "flow.resetToken"],
        "implementationHint": "后续代码生成时映射到流程级 Store、共享 ViewModel、Presenter 参数或本地临时缓存。",
    },
    "session": {
        "description": "登录会话或用户凭证，例如 token、userId、已登录手机号。",
        "examples": ["session.token", "session.userId", "session.mobile"],
        "implementationHint": "后续代码生成时从 SessionStore、AccountManager 或安全存储读取。",
    },
    "localConfig": {
        "description": "APP 本地配置，例如国家区号、渠道、appid、包名等。",
        "examples": ["localConfig.countryDialCode", "localConfig.channel", "localConfig.packageName"],
        "implementationHint": "后续代码生成时从 BuildConfig、远端配置、本地配置文件或初始化参数读取。",
    },
    "constant": {
        "description": "固定常量值。",
        "examples": ["constant('login')", "constant(3)", "constant(true)"],
        "implementationHint": "后续代码生成时直接写入业务代码或集中到常量定义。",
    },
    "device": {
        "description": "设备或系统信息，例如设备 ID、AndroidID、短信签名、APP 版本。",
        "examples": ["device.androidId", "device.deviceId", "device.smsHashCode"],
        "implementationHint": "后续代码生成时调用设备信息 Provider，并处理权限、缓存和降级策略。",
    },
    "paging": {
        "description": "分页状态，例如页码、页大小、offset、cursor。",
        "examples": ["paging.pageNo", "paging.pageSize", "paging.cursor"],
        "implementationHint": "后续代码生成时从列表状态、PagingSource 或分页控制器读取。",
    },
    "cache": {
        "description": "本地缓存，例如匿名 token、首页数据、用户资料。",
        "examples": ["cache.anonymousToken", "cache.homeData", "cache.userProfile"],
        "implementationHint": "后续代码生成时从本地缓存读取；如为空，需要结合业务前置流程补齐。",
    },
    "response": {
        "description": "前一个接口响应字段，适合多接口串联。",
        "examples": ["response.seed", "response.verifyToken", "response.userId"],
        "implementationHint": "后续代码生成时从前置接口结果读取，并按顺序编排异步调用。",
    },
    "computed": {
        "description": "本地计算结果，例如匿名 token、密码摘要、拼接后的完整手机号。",
        "examples": ["computed.anonymousToken", "computed.passwordHash", "computed.fullMobile"],
        "implementationHint": "后续代码生成时生成独立计算函数，并显式声明依赖来源。",
    },
    "form": {
        "description": "表单聚合对象，例如个人信息、工作信息、联系人信息。",
        "examples": ["form.personalInfo", "form.workingInfo", "form.familyContacts"],
        "implementationHint": "后续代码生成时从多个 state 字段组装 DTO/Map。",
    },
    "integrationPoint": {
        "description": "外部集成模块插入点，例如设备信息采集、风控采集或文件预处理。",
        "examples": ["integrationPoint.collectSubmitInfoPayload"],
        "implementationHint": "后续代码生成时调用 BindingIntegrationPoints 中的稳定函数；未集成具体模块时保留占位符实现。",
    },
}


def build_parameter_source_guide() -> str:
    """生成给 LLM 和人工审核阅读的参数来源说明文本。"""
    lines = ["参数来源说明："]
    for prefix, meta in PARAMETER_SOURCE_TYPES.items():
        examples = "、".join(meta.get("examples", [])[:3])
        lines.append(f"- {prefix}.xxx：{meta.get('description')}例如 {examples}。")
    lines.append(
        "这些前缀只描述“值从哪里来”，后续代码生成时必须根据 screens_manifest.architecture "
        "转换为 MVP/MVVM/MVI 对应真实代码；不要把它们直接当作固定变量名。"
    )
    return "\n".join(lines)


PARAMETER_SOURCE_GUIDE = build_parameter_source_guide()


def load_json(path: Path) -> Dict[str, Any]:
    """读取 JSON 文件，作为 manifest 输入。"""
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_text(value: Any) -> str:
    """统一文本格式，降低大小写、下划线、连字符对匹配的影响。"""
    return str(value or "").lower().replace("_", " ").replace("-", " ")


def tokenize(value: Any) -> List[str]:
    """将文本拆成匹配 token，并根据业务同义词补充标准 token。"""
    text = normalize_text(value)
    tokens = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", text)
    expanded = list(tokens)
    for canonical, aliases in KEYWORD_ALIASES.items():
        if any(alias.lower() in text for alias in aliases):
            expanded.append(canonical)
    return expanded


def token_set(value: Any) -> set:
    """返回去重后的 token 集合，便于计算交集。"""
    return set(tokenize(value))


def extract_requirement_sections(requirements: str) -> Dict[str, str]:
    """按 Markdown 标题切分自然语言需求，方便按页面名定位相关段落。"""
    sections: Dict[str, str] = {}
    matches = list(re.finditer(r"^#{2,4}\s+(.+?)\s*$", requirements, flags=re.MULTILINE))
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(requirements)
        sections[title] = requirements[start:end].strip()
    return sections


def screen_requirement_text(screen_name: str, requirements: str, sections: Dict[str, str]) -> str:
    """为指定页面提取最相关的需求文本；找不到时回退使用全文。"""
    normalized_name = normalize_text(screen_name)
    for title, body in sections.items():
        if normalize_text(title) == normalized_name or normalized_name in normalize_text(title):
            return body
    return "\n".join(
        body for title, body in sections.items()
        if normalized_name in normalize_text(title) or normalized_name in normalize_text(body)
    ) or requirements


def component_text(component: Dict[str, Any]) -> str:
    """把组件关键信息拼成一段文本，用于事件/API 匹配。"""
    return " ".join(str(component.get(key) or "") for key in ["id", "type", "text", "stateField", "actionHint"])


def api_text(api: Dict[str, Any]) -> str:
    """把 API 摘要、标签、请求/响应字段拼成一段文本，用于相似度评分。"""
    fields = api.get("requestFields", []) + api.get("responseFields", [])
    field_text = " ".join(
        " ".join(str(field.get(key) or "") for key in ["path", "name", "description"])
        for field in fields if isinstance(field, dict)
    )
    return " ".join([
        str(api.get("id") or ""),
        str(api.get("name") or ""),
        str(api.get("originUri") or ""),
        str(api.get("description") or ""),
        " ".join(str(tag) for tag in api.get("tags", []) or []),
        field_text,
    ])


def event_should_call_api(event_context: str, event_name: str) -> bool:
    """判断某个页面事件是否可能需要调用 API，先过滤纯导航/系统行为。"""
    text = normalize_text(event_context)
    if any(word in text for word in NON_API_TEXT):
        if not any(word in text for word in ["请求", "接口", "加载", "登录", "注册", "还款", "借款", "提交"]):
            return False
    if event_name == "onLoad":
        # The context itself contains "event=onLoad"; do not let that marker make every screen a load API.
        text_without_event_marker = text.replace("event=onload", "")
        return any(word in text_without_event_marker for word in ["页面加载", "进入页面后", "进入页面", "自动请求", "自动发送", "加载已有", "请求首页", "请求列表", "请求详情"])
    if event_name == "onValueChange":
        return any(word in text for word in ["输入 4 位", "输入4位", "输入完", "变化时", "更新时", "日期范围", "重新请求", "试算"])
    return any(word in text for word in [
        "请求", "接口", "调用", "提交", "登录", "注册", "otp", "验证码", "发送", "resend",
        "检查", "查询", "刷新", "加载", "还款", "借款", "申请", "确认", "confirm", "login", "register",
    ])


def score_api(event_context: str, api: Dict[str, Any]) -> Tuple[int, List[str]]:
    """对“页面事件上下文 ↔ API”进行启发式打分，并返回可解释原因。"""
    event_tokens = token_set(event_context)
    api_tokens = token_set(api_text(api))
    overlap = sorted(event_tokens & api_tokens)
    score = len(overlap) * 10
    reasons = [f"关键词匹配: {', '.join(overlap[:8])}"] if overlap else []

    text = normalize_text(event_context)
    origin = normalize_text(api.get("originUri"))
    tags = set(str(tag) for tag in api.get("tags", []) or [])
    for key, aliases in KEYWORD_ALIASES.items():
        if any(alias.lower() in text for alias in aliases) and (key in tags or any(alias.lower() in origin for alias in aliases)):
            score += 12
            reasons.append(f"业务意图匹配: {key}")

    if "onload" in text and any(word in origin for word in ["list", "detail", "info", "status", "profile", "home"]):
        score += 8
        reasons.append("页面加载适合查询类接口")
    if any(word in text for word in ["提交", "confirm", "register", "login", "apply", "repay"]) and any(
            word in origin for word in ["submit", "confirm", "register", "login", "apply", "repay"]):
        score += 10
        reasons.append("提交/确认动作匹配")

    return score, reasons


def source_prefix(source: Optional[str]) -> Optional[str]:
    """从 state.mobile / constant('x') 等来源表达式中提取来源类型。"""
    if not source:
        return None
    source = source.strip()
    if source.startswith("constant("):
        return "constant"
    match = re.match(r"^([A-Za-z][A-Za-z0-9_]*)\b", source)
    return match.group(1) if match else None


def parameter_source_info(source: Optional[str], evidence: Optional[str] = None) -> Dict[str, Any]:
    """生成单个参数来源的结构化说明，供人工审核和后续代码生成读取。"""
    prefix = source_prefix(source)
    meta = PARAMETER_SOURCE_TYPES.get(prefix or "", {})
    return {
        "source": source,
        "sourceType": prefix,
        "description": meta.get("description"),
        "implementationHint": meta.get("implementationHint"),
        "evidence": evidence,
    }


def parse_bool_text(value: Any) -> Optional[bool]:
    """解析提示词中的布尔值。"""
    text = normalize_text(value)
    if text in {"true", "yes", "y", "1", "是", "需要", "启用"}:
        return True
    if text in {"false", "no", "n", "0", "否", "不需要", "禁用"}:
        return False
    return None


def integration_point_id_from_source(source: Optional[str]) -> Optional[str]:
    """从 integrationPoint.collectXxx 提取稳定插入点 id。"""
    if not source:
        return None
    match = re.match(r"^integrationPoint\.([A-Za-z_][A-Za-z0-9_]*)", source.strip())
    return match.group(1) if match else None


def extract_integration_point_definitions(block: str) -> Dict[str, Dict[str, Any]]:
    """解析 AI_BINDING_HINTS 中 `插入点：` 结构化标记，供后续集成模块稳定识别。"""
    section = extract_block_section(block, "插入点") or extract_block_section(block, "集成插入点")
    definitions: Dict[str, Dict[str, Any]] = {}
    if section:
        point_id = first_block_field(section, ["id", "ID", "插入点 id", "插入点ID", "函数", "方法"])
        module = first_block_field(section, ["module", "模块", "集成模块"])
        output_type = first_block_field(section, ["outputType", "输出类型", "返回类型"])
        output_kotlin_type = first_block_field(section, ["outputKotlinType", "Kotlin返回类型", "Kotlin 类型"])
        output_description = first_block_field(section, ["outputDescription", "输出说明", "返回说明"])
        owner = first_block_field(section, ["implementationOwner", "实现方", "实现模块"])
        placeholder_raw = first_block_field(section, ["placeholderWhenMissing", "缺失时占位", "未集成时占位"])
        placeholder = parse_bool_text(placeholder_raw)
        if point_id:
            definitions[point_id] = {
                "id": point_id,
                "module": module or None,
                "outputType": output_type or None,
                "outputKotlinType": output_kotlin_type or None,
                "outputDescription": output_description or None,
                "placeholderWhenMissing": placeholder,
                "implementationOwner": owner or None,
            }

    # 兼容旧提示词：只写了 integrationPoint.collectXxx 时，也生成最小稳定标记。
    for match in re.finditer(r"integrationPoint\.([A-Za-z_][A-Za-z0-9_]*)", block or ""):
        point_id = match.group(1)
        definitions.setdefault(point_id, {
            "id": point_id,
            "module": "device_info_collection" if point_id == "collectSubmitInfoPayload" else None,
            "outputType": "obfuscatedMap" if point_id == "collectSubmitInfoPayload" else None,
            "outputKotlinType": "Map<String, Any?>" if point_id == "collectSubmitInfoPayload" else None,
            "outputDescription": "返回可直接提交给对应 API 的外部模块数据。",
            "placeholderWhenMissing": True,
            "implementationOwner": None,
        })
    return definitions


def attach_integration_point_metadata(mapping: Dict[str, Any], integration_points: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    """将 integrationPoint 元数据附加到参数映射，便于后续集成模块脚本读取。"""
    source = mapping.get("source")
    point_id = integration_point_id_from_source(source)
    if not point_id:
        return mapping
    point = dict((integration_points or {}).get(point_id) or {"id": point_id})
    point.setdefault("id", point_id)
    updated = dict(mapping)
    updated["sourceType"] = "integrationPoint"
    updated["integrationPoint"] = point
    source_info = dict(updated.get("sourceInfo") or parameter_source_info(source))
    source_info["sourceType"] = "integrationPoint"
    source_info["integrationPoint"] = point
    if not source_info.get("description"):
        source_info["description"] = PARAMETER_SOURCE_TYPES["integrationPoint"].get("description")
    if not source_info.get("implementationHint"):
        source_info["implementationHint"] = PARAMETER_SOURCE_TYPES["integrationPoint"].get("implementationHint")
    updated["sourceInfo"] = source_info
    return updated


def normalize_field_key(value: Any) -> str:
    """归一化字段名，用于匹配 request field 和绑定提示中的目标字段。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", normalize_text(value))


def field_name_candidates(field: Dict[str, Any]) -> List[str]:
    """提取请求字段可用于匹配的名称集合，包括 path 的最后一级。"""
    values = []
    for key in ["name", "path"]:
        raw = str(field.get(key) or "").strip()
        if not raw:
            continue
        values.append(raw)
        values.append(raw.split(".")[-1].split("/")[-1])
    return [value for value in values if value]


def extract_parameter_source_hints(text: str) -> List[Dict[str, Any]]:
    """从自然语言需求/页面绑定提示中解析 `target <- source.xxx` 参数来源说明。"""
    hints = []
    if not text:
        return hints
    source_pattern = (
        r"(?:[A-Za-z][A-Za-z0-9_]*\.[A-Za-z0-9_.$\[\]-]+|"
        r"constant\([^\n;；,，)]+\)|"
        r"constant\([^\n]+?\))"
    )
    pattern = re.compile(
        rf"(?P<target>[A-Za-z0-9_.$\[\]-]+)\s*(?:<-|<=|←|来自|来源于)\s*(?P<source>{source_pattern})",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        target = match.group("target").strip().strip("`：:")
        source = match.group("source").strip().strip("`。.;；,，")
        if not target or not source:
            continue
        hints.append({
            "target": target,
            "targetKey": normalize_field_key(target),
            "source": source,
            "sourceInfo": parameter_source_info(source, evidence=match.group(0)),
            "reason": "页面说明/业务需求中显式声明参数来源",
        })
    return hints


def api_candidate_from_manifest(api: Dict[str, Any], score: int = 100, reason: str = "AI_BINDING_HINTS 显式指定 originUri") -> Dict[str, Any]:
    """把 api_manifest 中的接口摘要转换为 binding 的候选接口结构。"""
    return {
        "apiId": api.get("id"),
        "originUri": api.get("originUri"),
        "apiName": api.get("originUri"),
        "method": api.get("method"),
        "description": api.get("description"),
        "score": score,
        "confidence": 1.0 if score >= 100 else min(0.99, round(score / 100, 2)),
        "reasons": [reason],
    }


def api_origin_index(apis: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按 originUri 建立索引，originUri 是业务绑定说明使用的明文接口名。"""
    indexed = {}
    for api in apis:
        if isinstance(api, dict) and api.get("originUri"):
            indexed[str(api.get("originUri"))] = api
    return indexed


def extract_origin_uris(text: str) -> List[str]:
    """从文本中提取 /xxx/yyy 形式的 originUri，并保持首次出现顺序。"""
    origins = []
    seen = set()
    for match in re.finditer(r"/[A-Za-z0-9_./-]+", text or ""):
        origin = match.group(0).rstrip("。.;；,，)）]")
        if origin and origin not in seen:
            origins.append(origin)
            seen.add(origin)
    return origins


def split_explicit_hint_blocks(binding_hints: str) -> List[str]:
    """按 `- 事件：xxx` 切分页面 AI_BINDING_HINTS 中的显式业务事件块。"""
    if not binding_hints:
        return []
    pattern = re.compile(r"(?m)^\s*-\s*事件\s*[:：]")
    matches = list(pattern.finditer(binding_hints))
    blocks = []
    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(binding_hints)
        block = binding_hints[start:end].strip()
        if block:
            blocks.append(block)
    return blocks


def extract_block_field(block: str, label: str) -> str:
    """从事件块中读取 `标签：值` 的单行字段。"""
    pattern = re.compile(rf"(?m)^(?P<indent>[ \t]*)(?:-[ \t]*)?{re.escape(label)}[ \t]*[:：][ \t]*(?P<value>[^\r\n]*)")
    matches = list(pattern.finditer(block))
    if not matches:
        return ""
    match = min(matches, key=lambda item: len(item.group("indent").replace("\t", "    ")))
    return match.group("value").strip()


def first_block_field(block: str, labels: List[str]) -> str:
    """按优先级读取多个可能标签的单行字段。"""
    for label in labels:
        value = extract_block_field(block, label)
        if value:
            return value
    return ""


def looks_like_block_label(line: str) -> bool:
    """判断一行是否像 AI_BINDING_HINTS 的结构化标签行。"""
    return bool(re.match(r"^[ \t]*(?:-[ \t]*)?[\u4e00-\u9fffA-Za-z0-9_]+(?:[ \t]+[A-Za-z0-9_./-]+)*[ \t]*[:：]", line))


def extract_block_section(block: str, label: str) -> str:
    """从事件块中读取 `标签：` 后到下一个同级标签前的多行内容。"""
    lines = block.splitlines()
    label_pattern = re.compile(rf"^(?P<indent>[ \t]*)(?:-[ \t]*)?{re.escape(label)}[ \t]*[:：][ \t]*(?P<value>.*)$")
    label_matches = []
    for index, line in enumerate(lines):
        match = label_pattern.match(line)
        if match:
            label_matches.append((index, match, len(match.group("indent").replace("\t", "    "))))
    if not label_matches:
        return ""
    index, match, base_indent = min(label_matches, key=lambda item: item[2])
    values = []
    first_value = match.group("value").strip()
    if first_value:
        values.append(first_value)
    for next_line in lines[index + 1:]:
        next_indent = len(re.match(r"^[ \t]*", next_line).group(0).replace("\t", "    "))
        if next_line.strip() and next_indent <= base_indent and looks_like_block_label(next_line):
            break
        values.append(next_line.rstrip())
    return "\n".join(values).strip()


def extract_origin_context(block: str, origin: str) -> str:
    """提取某个 originUri 附近的局部描述，用于前置/条件接口参数解析。"""
    if not origin:
        return ""
    lines = block.splitlines()
    for index, line in enumerate(lines):
        if origin not in line:
            continue
        base_indent = len(re.match(r"^[ \t]*", line).group(0).replace("\t", "    "))
        values = [line.strip()]
        for next_line in lines[index + 1:]:
            if not next_line.strip():
                break
            next_indent = len(re.match(r"^[ \t]*", next_line).group(0).replace("\t", "    "))
            if next_indent < base_indent:
                break
            if next_indent <= base_indent and looks_like_block_label(next_line) and origin not in next_line:
                break
            values.append(next_line.strip())
        return "\n".join(values).strip()
    return ""


def split_step_sections(block: str) -> List[Dict[str, str]]:
    """解析 `第一步接口/第二步接口` 这类串联接口块。"""
    pattern = re.compile(r"(?m)^[ \t]*(第[一二三四五六七八九十0-9]+步接口)[ \t]*[:：]")
    matches = list(pattern.finditer(block))
    steps = []
    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(block)
        section = block[start:end].strip()
        steps.append({"label": match.group(1), "text": section})
    return steps


def extract_conditional_api_sections(block: str) -> List[Dict[str, Any]]:
    """解析错误码、失败处理等条件触发接口，避免放入主 steps。"""
    origin_line = first_block_field(block, ["条件触发接口", "条件 originUri", "条件接口", "失败触发接口", "错误触发接口"])
    origins = extract_origin_uris(origin_line)
    if not origins:
        return []
    condition = first_block_field(block, ["条件触发时机", "条件", "触发条件"]) or extract_block_section(block, "失败处理")
    mapping_text = extract_block_section(block, "条件接口请求参数") or extract_block_section(block, "条件请求参数")
    return [{
        "trigger": "conditional",
        "condition": condition,
        "originUri": origin,
        "context": "\n".join(part for part in [condition, mapping_text] if part),
    } for origin in origins]


def parse_success_failure_policy(block: str) -> Dict[str, Any]:
    """从 AI_BINDING_HINTS 中直接提取成功/失败处理，减少泛化误判。"""
    success_text = extract_block_section(block, "成功处理") or extract_block_field(block, "成功处理")
    failure_text = extract_block_section(block, "失败处理") or extract_block_field(block, "失败处理")
    navigate = None
    nav_match = re.search(r"(?:跳转|返回|navigate)\s*([A-Za-z0-9_#-]+)", success_text, flags=re.IGNORECASE)
    if nav_match:
        navigate = nav_match.group(1)
    effects = []
    if any(word in success_text for word in ["保存登录态", "保存 token", "保存token", "用户信息"]):
        effects.append("saveSession")
    if any(word in success_text for word in ["倒计时", "resend", "刷新", "更新页面", "更新 state", "清空"]):
        effects.append("updateState")
    return {
        "rawSuccess": success_text,
        "rawFailure": failure_text,
        "navigate": navigate,
        "effects": effects,
        "failure": {"toast": "response.message" if "toast" in normalize_text(failure_text) else None},
    }


def extract_explicit_hint_events(screen: Dict[str, Any], requirement: str = "") -> List[Dict[str, Any]]:
    """解析 AI_BINDING_HINTS 中明确列出的业务事件；未列出的组件事件不再启发式绑定。"""
    events = []
    screen_name = str(screen.get("name") or "")
    for block in split_explicit_hint_blocks(screen_binding_hints(screen)):
        event_id = extract_block_field(block, "事件")
        if not event_id:
            continue
        local_event_id = event_id
        if screen_name and local_event_id.startswith(f"{screen_name}."):
            local_event_id = local_event_id[len(screen_name) + 1:]
        event_parts = local_event_id.split(".")
        action = extract_block_field(block, "动作") or event_id.split(".")[-1]
        intent = extract_block_field(block, "接口意图")
        target_screen = first_block_field(block, ["目标页面", "跳转目标", "导航目标"])
        trigger_text = first_block_field(block, ["触发文案", "控件文案"])
        navigation_params = extract_parameter_source_hints(
            extract_block_section(block, "参数传递") or extract_block_section(block, "导航参数")
        )
        candidate_line = first_block_field(block, ["主 originUri", "主接口 originUri", "主调用 originUri", "主接口", "主调用接口", "候选 originUri"])
        execution_mode = extract_block_field(block, "执行方式")
        candidate_origins = extract_origin_uris(candidate_line)
        step_sections = split_step_sections(block)
        explicit_step_origins = []
        for step_section in step_sections:
            explicit_step_origins.extend(extract_origin_uris(first_block_field(
                step_section.get("text", ""),
                ["候选 originUri", "主 originUri", "接口 originUri", "originUri"],
            )))
        all_origins = extract_origin_uris(block)
        conditional_api_sections = extract_conditional_api_sections(block)
        conditional_origins = {
            str(section.get("originUri"))
            for section in conditional_api_sections
            if isinstance(section, dict) and section.get("originUri")
        }
        integration_points = extract_integration_point_definitions(block)
        has_no_api = not candidate_origins and any(word in normalize_text(intent + "\n" + candidate_line) for word in ["无业务接口", "不请求接口", "无 api", "no api"])
        if not candidate_origins:
            has_no_api = True
        if explicit_step_origins:
            steps = explicit_step_origins
        elif normalize_text(execution_mode) == "sequential":
            dependency_origins = [origin for origin in all_origins if origin not in candidate_origins and origin not in conditional_origins]
            steps = dependency_origins + candidate_origins
        else:
            steps = candidate_origins
        if "/security/initDeviceSeed" in steps and "/security/getSmsCode" in candidate_origins:
            steps = [origin for origin in steps if origin not in {"/security/initDeviceSeed", "/security/getSmsCode"}]
            steps = ["/security/initDeviceSeed", "/security/getSmsCode"] + steps
        events.append({
            "id": event_id,
            "event": event_parts[-1] if event_parts else event_id,
            "componentId": ".".join(event_parts[:-1]) or None,
            "action": action,
            "intent": intent,
            "targetScreen": target_screen,
            "triggerText": trigger_text,
            "navigationParameters": navigation_params,
            "candidateOrigins": candidate_origins,
            "allOrigins": all_origins,
            "apiRequired": not has_no_api and bool(candidate_origins),
            "executionMode": normalize_text(execution_mode) or ("sequential" if len(steps) > 1 else "single"),
            "steps": steps,
            "stepSections": step_sections,
            "conditionalApiSections": conditional_api_sections,
            "integrationPoints": integration_points,
            "success": parse_success_failure_policy(block),
            "requestContext": extract_block_section(block, "请求参数") or block,
            "context": "\n".join(part for part in [requirement, block] if part),
        })
    return events


def explicit_request_mapping(block_context: str, api: Dict[str, Any],
                             integration_points: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """只根据 AI_BINDING_HINTS 中显式 `field <- source` 生成参数映射，避免全字段噪声。"""
    api_fields = api.get("requestFields", []) or []
    hints = extract_parameter_source_hints(block_context)
    mappings = []
    for hint in hints:
        target = hint.get("target")
        matched_field = next(
            (field for field in api_fields if isinstance(field, dict) and find_explicit_parameter_hint(field, [hint])),
            None,
        )
        mapping = {
            "target": matched_field.get("path") if matched_field else target,
            "targetType": (matched_field or {}).get("type") or "Any",
            "source": hint.get("source"),
            "sourceInfo": hint.get("sourceInfo") or parameter_source_info(hint.get("source")),
            "confidence": 1.0,
            "requiredManualCheck": False,
            "mappingReason": hint.get("reason"),
        }
        mappings.append(attach_integration_point_metadata(mapping, integration_points))
    return mappings


def default_request_mapping_for_origin(origin: str) -> List[Dict[str, Any]]:
    """为少数固定前置接口提供安全默认参数映射，弥补简写前置流程。"""
    if origin == "/security/initDeviceSeed":
        source = "device.androidId"
        return [{
            "target": "deviceId",
            "targetType": "String",
            "source": source,
            "sourceInfo": parameter_source_info(source, evidence="匿名 token 种子接口固定使用设备 ID"),
            "confidence": 1.0,
            "requiredManualCheck": False,
            "mappingReason": "固定前置接口默认参数映射",
        }]
    return []


def find_explicit_parameter_hint(field: Dict[str, Any], hints: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """查找请求字段是否存在显式 `field <- source.xxx` 绑定提示。"""
    field_keys = {normalize_field_key(value) for value in field_name_candidates(field)}
    for hint in hints:
        target_key = hint.get("targetKey")
        if target_key and target_key in field_keys:
            return hint
    return None


def collect_state_sources(screen: Dict[str, Any]) -> List[Dict[str, str]]:
    """收集可作为请求参数来源的页面状态、路由参数、登录态和分页参数。"""
    sources = []
    for component in screen.get("components", []) or []:
        if not isinstance(component, dict):
            continue
        field = component.get("stateField")
        if field:
            sources.append({"source": f"state.{field}", "name": str(field), "type": "state"})
    sources.extend([
        {"source": "route.loanId", "name": "loanId", "type": "route"},
        {"source": "route.orderId", "name": "orderId", "type": "route"},
        {"source": "route.transactionId", "name": "transactionId", "type": "route"},
        {"source": "flow.mobile", "name": "mobile", "type": "flow"},
        {"source": "flow.verifyToken", "name": "verifyToken", "type": "flow"},
        {"source": "flow.resetToken", "name": "resetToken", "type": "flow"},
        {"source": "session.token", "name": "token", "type": "session"},
        {"source": "session.mobile", "name": "mobile", "type": "session"},
        {"source": "localConfig.countryDialCode", "name": "country", "type": "localConfig"},
        {"source": "localConfig.countryIso2", "name": "countryCode", "type": "localConfig"},
        {"source": "localConfig.channel", "name": "channel", "type": "localConfig"},
        {"source": "device.androidId", "name": "deviceId", "type": "device"},
        {"source": "device.smsHashCode", "name": "smsHashCode", "type": "device"},
        {"source": "computed.anonymousToken", "name": "anonymousToken", "type": "computed"},
        {"source": "paging.pageNo", "name": "pageNo", "type": "paging"},
        {"source": "paging.pageSize", "name": "pageSize", "type": "paging"},
    ])
    return sources


def map_request_fields(api: Dict[str, Any], screen: Dict[str, Any], event_context: str = "") -> List[Dict[str, Any]]:
    """把 API 请求字段映射到最可能的页面状态/路由/session/paging 来源。"""
    sources = collect_state_sources(screen)
    explicit_hints = extract_parameter_source_hints(event_context)
    mappings = []
    for field in api.get("requestFields", []) or []:
        if not isinstance(field, dict):
            continue
        field_name = str(field.get("name") or field.get("path") or "")
        explicit_hint = find_explicit_parameter_hint(field, explicit_hints)
        if explicit_hint:
            source = explicit_hint.get("source")
            mappings.append({
                "target": field.get("path") or field_name,
                "targetType": field.get("type") or "Any",
                "source": source,
                "sourceInfo": explicit_hint.get("sourceInfo") or parameter_source_info(source),
                "confidence": 1.0,
                "requiredManualCheck": False,
                "mappingReason": explicit_hint.get("reason"),
            })
            continue
        field_tokens = token_set(" ".join([field_name, str(field.get("description") or "")]))
        best = None
        best_score = 0
        for source in sources:
            source_tokens = token_set(source.get("name"))
            score = len(field_tokens & source_tokens)
            if field_name and normalize_text(field_name) in normalize_text(source.get("name")):
                score += 2
            if score > best_score:
                best_score = score
                best = source
        source = best.get("source") if best and best_score > 0 else None
        mappings.append({
            "target": field.get("path") or field_name,
            "targetType": field.get("type") or "Any",
            "source": source,
            "sourceInfo": parameter_source_info(
                source,
                evidence=f"请求字段 `{field_name}` 与候选来源 `{best.get('source')}` 名称匹配" if source and best else None,
            ),
            "confidence": min(1.0, best_score / 3) if best else 0,
            "requiredManualCheck": not bool(best and best_score > 0),
            "mappingReason": "字段名/描述与可用参数来源启发式匹配" if source else "未找到可靠参数来源，需要人工补充",
        })
    return mappings


def top_api_candidates(event_context: str, apis: List[Dict[str, Any]], top_k: int, threshold: int) -> List[Dict[str, Any]]:
    """筛选并返回分数达到 threshold 的前 top_k 个候选接口。"""
    scored = []
    for api in apis:
        score, reasons = score_api(event_context, api)
        if score >= threshold:
            scored.append((score, api, reasons))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [
        {
            "apiId": api.get("id"),
            "originUri": api.get("originUri"),
            "apiName": api.get("originUri"),
            "method": api.get("method"),
            "description": api.get("description"),
            "score": score,
            "confidence": min(0.99, round(score / 100, 2)),
            "reasons": reasons[:5],
        }
        for score, api, reasons in scored[:top_k]
    ]


def infer_success_policy(screen_name: str, event_context: str, screen: Dict[str, Any]) -> Dict[str, Any]:
    """从需求和页面路由中推断成功后的状态更新、导航和副作用建议。"""
    text = normalize_text(event_context)
    routes = screen.get("routes", []) or []
    route_targets = [route.get("to") for route in routes if isinstance(route, dict) and route.get("to")]
    navigate = None
    for target in route_targets:
        if normalize_text(target) in text:
            navigate = target
            break
    if navigate is None and route_targets and any(word in text for word in ["跳转", "navigate", "进入"]):
        navigate = route_targets[0]
    effects = []
    if any(word in text for word in ["保存", "token", "登录态"]):
        effects.append("saveSession")
    if any(word in text for word in ["刷新", "reload", "重新请求"]):
        effects.append("refreshState")
    return {
        "stateUpdate": "update related screen state from response",
        "navigate": navigate,
        "effects": effects,
        "failure": {"toast": "response.message"},
    }


def build_event_context(screen: Dict[str, Any], requirement: str, event_name: str,
                        component: Optional[Dict[str, Any]] = None) -> str:
    """构造事件匹配上下文，合并页面、状态描述、需求文本和组件信息。"""
    states_text = "\n".join(str(state.get("description") or "") for state in screen.get("states", []) if isinstance(state, dict))
    state_binding_hints = "\n".join(
        str(state.get("bindingHints") or "")
        for state in screen.get("states", [])
        if isinstance(state, dict) and state.get("bindingHints")
    )
    parts = [
        f"screen={screen.get('name')}",
        f"feature={screen.get('feature')}",
        f"event={event_name}",
        PARAMETER_SOURCE_GUIDE,
        requirement,
        str(screen.get("bindingHints") or ""),
        state_binding_hints,
        states_text,
    ]
    if component:
        parts.append(component_text(component))
    return "\n".join(parts)


def screen_binding_hints(screen: Dict[str, Any]) -> str:
    """返回页面级绑定提示；为空表示该页面不参与 API 绑定生成。"""
    return str(screen.get("bindingHints") or "").strip()


def binding_enabled_screen_names(screens_manifest: Dict[str, Any]) -> set:
    """收集存在 AI_BINDING_HINTS 的页面名，后续 AI refine 也只能保留这些页面。"""
    names = set()
    for screen in screens_manifest.get("screens", []) or []:
        if isinstance(screen, dict) and screen_binding_hints(screen):
            names.add(str(screen.get("name") or ""))
    return names


def filter_bindings_by_enabled_screens(result: Dict[str, Any], screens_manifest: Dict[str, Any]) -> Dict[str, Any]:
    """过滤 AI 返回结果，避免为缺失 AI_BINDING_HINTS 的页面补出绑定建议。"""
    enabled_names = binding_enabled_screen_names(screens_manifest)
    enabled_ids = {s.get("pageId") for s in screens_manifest.get("screens", []) if s.get("pageId") and s.get("name") in enabled_names}
    bindings = result.get("bindings", []) if isinstance(result, dict) else []
    result["bindings"] = [
        binding for binding in bindings
        if isinstance(binding, dict) and (str(binding.get("screen") or "") in enabled_names or binding.get("pageId") in enabled_ids)
    ]
    return result


def truncate_text(text: Any, limit: int = 12000) -> str:
    """限制传入 LLM 的文本长度，避免 context_length_exceeded。"""
    value = str(text or "")
    if len(value) <= limit:
        return value
    half = max(0, limit // 2)
    return value[:half] + "\n...<truncated>...\n" + value[-half:]


def compact_screen_for_ai(screen: Dict[str, Any]) -> Dict[str, Any]:
    """保留 AI 精修绑定所需的页面字段，丢弃大段 UI 描述。"""
    components = []
    for component in screen.get("components", []) or []:
        if not isinstance(component, dict):
            continue
        components.append({
            "id": component.get("id"),
            "type": component.get("type"),
            "text": component.get("text"),
            "state": component.get("state"),
            "stateField": component.get("stateField"),
            "events": component.get("events"),
            "actionHint": component.get("actionHint"),
        })
    return {
        "name": screen.get("name"),
        "pageId": screen.get("pageId"),
        "feature": screen.get("feature"),
        "events": screen.get("events"),
        "bindingHints": truncate_text(screen.get("bindingHints"), 8000),
        "components": components,
        "routes": screen.get("routes", []),
    }


def collect_relevant_api_origins(draft: Dict[str, Any], screens_manifest: Dict[str, Any], requirements: str) -> set:
    """收集 AI 精修需要看的 originUri，避免传入完整 api_manifest。"""
    origins = set(re.findall(r"/[A-Za-z0-9_./-]+", requirements or ""))
    for screen in screens_manifest.get("screens", []) or []:
        if isinstance(screen, dict):
            origins.update(re.findall(r"/[A-Za-z0-9_./-]+", str(screen.get("bindingHints") or "")))
    for binding in draft.get("bindings", []) or []:
        if not isinstance(binding, dict):
            continue
        selected = binding.get("selectedApi")
        if isinstance(selected, dict) and selected.get("originUri"):
            origins.add(str(selected.get("originUri")))
        for candidate in binding.get("candidates", []) or []:
            if isinstance(candidate, dict) and candidate.get("originUri"):
                origins.add(str(candidate.get("originUri")))
    return origins


def compact_api_for_ai(api: Dict[str, Any]) -> Dict[str, Any]:
    """压缩单个 API，只保留绑定判断与参数映射所需字段。"""
    request_fields = []
    for field in api.get("requestFields", []) or []:
        if not isinstance(field, dict):
            continue
        request_fields.append({
            "path": field.get("path"),
            "name": field.get("name"),
            "type": field.get("type"),
            "description": truncate_text(field.get("description"), 240),
        })
    response_fields = []
    for field in api.get("responseFields", []) or []:
        if not isinstance(field, dict):
            continue
        response_fields.append({
            "path": field.get("path"),
            "name": field.get("name"),
            "type": field.get("type"),
            "description": truncate_text(field.get("description"), 240),
        })
    return {
        "id": api.get("id"),
        "description": truncate_text(api.get("description"), 400),
        "originUri": api.get("originUri"),
        "method": api.get("method"),
        "requestEntity": api.get("requestEntity"),
        "responseEntity": api.get("responseEntity"),
        "requestFields": request_fields,
        "responseFields": response_fields,
        "tags": api.get("tags", []),
    }


def compact_candidate_for_ai(candidate: Dict[str, Any]) -> Dict[str, Any]:
    """压缩候选接口，避免候选说明撑爆 LLM 上下文。"""
    return {
        "apiId": candidate.get("apiId"),
        "originUri": candidate.get("originUri"),
        "apiName": candidate.get("apiName"),
        "method": candidate.get("method"),
        "score": candidate.get("score"),
        "confidence": candidate.get("confidence"),
        "reasons": candidate.get("reasons", [])[:5] if isinstance(candidate.get("reasons"), list) else [],
    }


def compact_request_mapping_for_ai(mapping: Dict[str, Any]) -> Dict[str, Any]:
    """压缩参数映射，只保留 AI 调整绑定所需的目标、来源和证据。"""
    source_info = mapping.get("sourceInfo") if isinstance(mapping.get("sourceInfo"), dict) else {}
    return {
        "target": mapping.get("target"),
        "targetType": mapping.get("targetType"),
        "source": mapping.get("source"),
        "sourceType": source_info.get("sourceType"),
        "integrationPoint": mapping.get("integrationPoint") or source_info.get("integrationPoint"),
        "confidence": mapping.get("confidence"),
        "requiredManualCheck": mapping.get("requiredManualCheck"),
        "mappingReason": truncate_text(mapping.get("mappingReason"), 180),
        "evidence": truncate_text(source_info.get("evidence"), 180),
    }


def compact_binding_for_ai(binding: Dict[str, Any]) -> Dict[str, Any]:
    """压缩绑定草稿，防止把完整输出 JSON 再次塞回模型。"""
    candidates = binding.get("candidates") if isinstance(binding.get("candidates"), list) else []
    request_mapping = binding.get("requestMapping") if isinstance(binding.get("requestMapping"), list) else []
    selected_api = binding.get("selectedApi") if isinstance(binding.get("selectedApi"), dict) else None
    return {
        "id": binding.get("id"),
        "module": binding.get("module"),
        "screen": binding.get("screen"),
        "state": binding.get("state"),
        "componentId": binding.get("componentId"),
        "event": binding.get("event"),
        "action": binding.get("action"),
        "selectedApi": compact_candidate_for_ai(selected_api) if selected_api else None,
        "candidates": [compact_candidate_for_ai(candidate) for candidate in candidates[:5] if isinstance(candidate, dict)],
        "requestMapping": [
            compact_request_mapping_for_ai(mapping)
            for mapping in request_mapping
            if isinstance(mapping, dict)
        ],
        "success": binding.get("success"),
        "status": binding.get("status"),
    }


def compact_ai_context(draft: Dict[str, Any], screens_manifest: Dict[str, Any],
                       api_manifest: Dict[str, Any], requirements: str) -> Dict[str, Any]:
    """构造 LLM 精修用小上下文，防止完整清单超过模型上下文窗口。"""
    enabled_names = binding_enabled_screen_names(screens_manifest)
    relevant_origins = collect_relevant_api_origins(draft, screens_manifest, requirements)
    compact_screens = [
        compact_screen_for_ai(screen)
        for screen in screens_manifest.get("screens", []) or []
        if isinstance(screen, dict) and str(screen.get("name") or "") in enabled_names
    ]
    compact_apis = [
        compact_api_for_ai(api)
        for api in api_manifest.get("apis", []) or []
        if isinstance(api, dict) and str(api.get("originUri") or "") in relevant_origins
    ]
    compact_draft = {
        key: draft.get(key)
        for key in [
            "schemaVersion", "kind", "module", "appid", "generatedAt", "inputs",
            "generationPolicy", "skippedScreens",
        ]
        if key in draft
    }
    compact_draft["bindings"] = [
        compact_binding_for_ai(binding)
        for binding in draft.get("bindings", []) or []
        if isinstance(binding, dict)
    ]
    return {
        "requirements": truncate_text(requirements, 30000),
        "screens_manifest": {
            "schemaVersion": screens_manifest.get("schemaVersion"),
            "kind": screens_manifest.get("kind"),
            "appid": screens_manifest.get("appid"),
            "platform": screens_manifest.get("platform"),
            "architecture": screens_manifest.get("architecture"),
            "screens": compact_screens,
        },
        "api_manifest": {
            "schemaVersion": api_manifest.get("schemaVersion"),
            "kind": api_manifest.get("kind"),
            "appid": api_manifest.get("appid"),
            "language": api_manifest.get("language"),
            "packageName": api_manifest.get("packageName"),
            "sdkName": api_manifest.get("sdkName"),
            "apis": compact_apis,
        },
        "draft_bindings": compact_draft,
    }


def generate_api_bindings(screens_manifest: Dict[str, Any], api_manifest: Dict[str, Any],
                          requirements: str, top_k: int = 5, threshold: int = 10) -> Dict[str, Any]:
    """根据页面 AI_BINDING_HINTS 中显式列出的业务事件生成 API 绑定建议。"""
    sections = extract_requirement_sections(requirements)
    apis = [api for api in api_manifest.get("apis", []) or [] if isinstance(api, dict)]
    api_index = api_origin_index(apis)
    bindings = []
    skipped_screens = []
    non_api_events = []
    unresolved_events = []

    for screen in screens_manifest.get("screens", []) or []:
        if not isinstance(screen, dict):
            continue
        screen_name = str(screen.get("name") or "")
        if not screen_binding_hints(screen):
            skipped_screens.append({
                "screen": screen_name,
                "reason": "missing AI_BINDING_HINTS; skip API binding generation",
            })
            continue

        requirement = screen_requirement_text(screen_name, requirements, sections)
        explicit_events = extract_explicit_hint_events(screen, requirement)
        if not explicit_events:
            skipped_screens.append({
                "screen": screen_name,
                "reason": "AI_BINDING_HINTS contains no explicit `事件：` block; skip heuristic API binding",
            })
            continue

        for explicit_event in explicit_events:
            event_id = str(explicit_event.get("id") or "")
            if not explicit_event.get("apiRequired"):
                non_api_events.append({
                    "screen": screen_name,
                    "id": f"{screen_name}.{event_id}" if not event_id.startswith(f"{screen_name}.") else event_id,
                    "event": explicit_event.get("event"),
                    "componentId": explicit_event.get("componentId"),
                    "action": explicit_event.get("action"),
                    "triggerText": explicit_event.get("triggerText") or None,
                    "targetScreen": explicit_event.get("targetScreen") or None,
                    "parameters": explicit_event.get("navigationParameters") or [],
                    "reason": "AI_BINDING_HINTS marks this event as no business API",
                })
                continue

            candidate_origins = explicit_event.get("candidateOrigins") or []
            candidates = []
            missing_origins = []
            for origin in candidate_origins[:top_k]:
                api = api_index.get(origin)
                if api:
                    candidates.append(api_candidate_from_manifest(api))
                else:
                    missing_origins.append(origin)

            if not candidates:
                unresolved_events.append({
                    "screen": screen_name,
                    "id": f"{screen_name}.{event_id}" if not event_id.startswith(f"{screen_name}.") else event_id,
                    "event": explicit_event.get("event"),
                    "action": explicit_event.get("action"),
                    "candidateOrigins": candidate_origins,
                    "missingOrigins": missing_origins,
                    "reason": "AI_BINDING_HINTS specified originUri but none were found in api_manifest",
                })
                continue

            selected = candidates[0]
            selected_origin = str(selected.get("originUri") or "")
            selected_api = api_index.get(str(selected.get("originUri")), {})
            integration_points = explicit_event.get("integrationPoints") if isinstance(explicit_event.get("integrationPoints"), dict) else {}
            steps = []
            step_sections_by_origin = {}
            for step_section in explicit_event.get("stepSections") or []:
                section_text = step_section.get("text", "") if isinstance(step_section, dict) else ""
                for origin in extract_origin_uris(first_block_field(section_text, ["候选 originUri", "主 originUri", "接口 originUri", "originUri"])):
                    step_sections_by_origin[origin] = section_text
            for origin in explicit_event.get("steps") or []:
                api = api_index.get(origin)
                if not api and origin not in candidate_origins:
                    continue
                step_context = step_sections_by_origin.get(origin)
                if not step_context:
                    step_context = str(explicit_event.get("requestContext") or "") if origin == selected_origin else extract_origin_context(str(explicit_event.get("context") or ""), origin)
                step_mapping = explicit_request_mapping(step_context, api or {}, integration_points) or default_request_mapping_for_origin(origin)
                steps.append({
                    "type": "api" if api else "missing_api",
                    "originUri": origin,
                    "apiId": api.get("id") if api else None,
                    "method": api.get("method") if api else None,
                    "description": api.get("description") if api else None,
                    "requestMapping": step_mapping,
                    "success": parse_success_failure_policy(step_context),
                })
            on_error_steps = []
            for conditional in explicit_event.get("conditionalApiSections") or []:
                if not isinstance(conditional, dict):
                    continue
                origin = conditional.get("originUri")
                api = api_index.get(str(origin))
                if not api:
                    missing_origins.append(str(origin))
                    continue
                on_error_steps.append({
                    "type": "api",
                    "trigger": conditional.get("trigger"),
                    "condition": conditional.get("condition"),
                    "originUri": origin,
                    "apiId": api.get("id"),
                    "method": api.get("method"),
                    "description": api.get("description"),
                    "requestMapping": explicit_request_mapping(str(conditional.get("context") or ""), api, integration_points),
                })

            normalized_event_id = event_id if event_id.startswith(f"{screen_name}.") else f"{screen_name}.{event_id}"
            binding = {
                "id": normalized_event_id,
                "module": "api",
                "screen": screen_name,
                "state": None,
                "componentId": explicit_event.get("componentId"),
                "event": explicit_event.get("event"),
                "action": explicit_event.get("action"),
                "intent": explicit_event.get("intent"),
                "apiRequired": True,
                "executionMode": explicit_event.get("executionMode") or "single",
                "selectedApi": selected,
                "candidates": candidates,
                "steps": steps,
                "onErrorSteps": on_error_steps,
                "missingOrigins": missing_origins,
                "requestMapping": explicit_request_mapping(str(explicit_event.get("requestContext") or explicit_event.get("context") or ""), selected_api, integration_points),
                "success": explicit_event.get("success") or parse_success_failure_policy(str(explicit_event.get("context") or "")),
                "status": "suggested" if not missing_origins else "needs_review",
            }
            bindings.append(binding)

    if screens_manifest.get("uiBindingContract"):
        from .integration_contracts import enrich_bindings_with_contract
        bindings = enrich_bindings_with_contract({"bindings": bindings}, screens_manifest["uiBindingContract"])["bindings"]
    if screens_manifest.get('platform') == 'flutter':
        from .common_utils import normalize_sms_request_bindings
        bindings = normalize_sms_request_bindings(bindings, api_manifest)
    return {
        "schemaVersion": 1,
        "kind": "app_bindings",
        "module": "api",
        "appid": screens_manifest.get("appid") or api_manifest.get("appid"),
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "inputs": {
            "screensManifestKind": screens_manifest.get("kind"),
            "apiManifestKind": api_manifest.get("kind"),
        },
        "generationPolicy": {
            "requiresPageBindingHints": True,
            "missingBindingHintsBehavior": "skip_screen",
            "explicitEventOnly": True,
            "noApiEventBehavior": "skip_api_binding",
            "description": "Only explicit events in AI_BINDING_HINTS are eligible; blank/no-business originUri events are skipped.",
        },
        "skippedScreens": skipped_screens,
        "nonApiEvents": non_api_events,
        "unresolvedEvents": unresolved_events,
        "parameterSourceGuide": PARAMETER_SOURCE_GUIDE,
        "parameterSourceTypes": PARAMETER_SOURCE_TYPES,
        "bindings": bindings,
    }

def extract_risk_control_events(screens_manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Read only explicit collection events; no SDK candidates or invented APIs."""
    result = []
    for screen in screens_manifest.get('screens', []) or []:
        for event in extract_explicit_hint_events(screen):
            if 'collectSubmitInfoPayload' not in event.get('integrationPoints', {}):
                continue
            result.append({key: event.get(key) for key in ('id', 'event', 'componentId', 'action', 'triggerText')} | {
                'screen': screen['name'], 'integrationPoint': event['integrationPoints']['collectSubmitInfoPayload']})
    return result


def resolve_binding_output_path(output_base_dir: str, appid: str, module: str) -> Path:
    """将输出目录基地址解析为固定文件路径：<output>/<appid>/<固定文件名>。"""
    if module not in BINDING_OUTPUT_FILE_BY_MODULE:
        raise ValueError(f"Unsupported module: {module}")
    appid = str(appid or "").strip()
    if not appid:
        raise ValueError("Missing appid in screens_manifest/api_manifest")
    return Path(output_base_dir) / appid / BINDING_OUTPUT_FILE_BY_MODULE[module]


def prepare_manifest_inputs(appid: Optional[str], output: str, app_input: Optional[str],
                            api_input: Optional[str]) -> Tuple[Path, Optional[Path], str]:
    """解析本地输入目录，并返回 manifest 路径与输出基目录。"""
    if not appid:
        raise ValueError("--appid is required")
    screens_manifest_path, api_manifest_path = resolve_manifest_input_paths(
        appid=appid,
        output=output,
        app_input=app_input,
        api_input=api_input,
    )
    return screens_manifest_path, api_manifest_path, output


def resolve_manifest_input_paths(appid: Optional[str], output: str, app_input: Optional[str],
                                 api_input: Optional[str]) -> Tuple[Path, Optional[Path]]:
    """解析 screens_manifest/api_manifest 输入路径。"""
    output_base = Path(output)
    screens_manifest_path = resolve_app_input_path(appid, output_base, app_input) / "screens_manifest.json"
    api_input_path = resolve_api_input_path(appid, output_base, api_input)
    api_manifest_path = api_input_path / "api_manifest.json" if api_input_path is not None else None
    return screens_manifest_path, api_manifest_path


def build_provider(args):
    """根据命令行参数创建可选 LLM provider；none 表示只使用确定性规则。"""
    if args.provider == "none":
        return None
    if args.provider == "openai":
        from .litellm_provider import LiteLLMProvider
        return LiteLLMProvider()
    if args.provider == "gemini":
        from .gemini_provider import GeminiProvider
        return GeminiProvider()
    if args.provider == "claude-code":
        from .claude_code_provider import ClaudeCodeProvider
        return ClaudeCodeProvider(
            model=args.claude_model,
            cli_path=args.claude_cli_path,
            cwd=args.claude_cwd,
            timeout=args.claude_timeout,
            permission_mode=args.claude_permission_mode,
            tools=args.claude_tools,
            bare=args.claude_bare,
            max_turns=args.claude_max_turns,
            extra_args=args.claude_extra_arg or [],
            use_stdin=args.claude_use_stdin,
            no_session_persistence=args.claude_no_session_persistence,
        )
    raise ValueError(f"Unsupported provider: {args.provider}")


def refine_with_ai(provider, draft: Dict[str, Any], screens_manifest: Dict[str, Any],
                   api_manifest: Dict[str, Any], requirements: str) -> Dict[str, Any]:
    """在启发式草稿基础上调整候选和映射，但不发明输入外内容。"""
    if provider is None:
        return draft
    ai_context = compact_ai_context(draft, screens_manifest, api_manifest, requirements)
    log(
        "AI refine compact context: "
        f"screens={len(ai_context['screens_manifest'].get('screens', []))}, "
        f"apis={len(ai_context['api_manifest'].get('apis', []))}, "
        f"bindings={len(ai_context['draft_bindings'].get('bindings', []))}"
    )
    prompt = f"""
You are a senior mobile app integration architect.

Task: refine API bindings for a generated mobile app. This is a non-interactive batch task.

Rules:
- Refine only API bindings against the supplied SDK manifest; collection integration is selected independently from rc_input. Preserve declared integrationPoint identifiers.
- Do not invent APIs outside api_manifest.
- API names in requirements/binding hints refer to api_manifest.originUri, not obfuscatedUri/uri.
- selectedApi must identify the clear-text originUri; never use obfuscatedUri as the API name.
- Do not invent screens or components outside screens_manifest.
- Only screens with non-empty screen.bindingHints are eligible for bindings.
- Never create binding suggestions for screens that are absent from draft_bindings because their AI_BINDING_HINTS block is missing.
- Keep output JSON structure compatible with the provided draft.
- If uncertain, keep status="suggested" and include candidates/reasons instead of making a hard decision.
- Prefer bindings supported by requirements text.
- Preserve pageId, eventId and uiContractVersion exactly; never regenerate stable IDs from names.
- Preserve abstract requestMapping sources such as state.xxx/localConfig.xxx/session.xxx; do not turn them into concrete code variables.
- Preserve requestMapping.sourceInfo, requestMapping.integrationPoint, parameterSourceGuide and parameterSourceTypes.
- When requirements or binding hints contain `field <- source.xxx`, use that explicit source with confidence=1.0 unless it conflicts with api_manifest request fields.
- If requestMapping.source is null, keep requiredManualCheck=true and explain why in mappingReason.

{PARAMETER_SOURCE_GUIDE}

requirements:
{ai_context['requirements']}

screens_manifest:
{json.dumps(ai_context['screens_manifest'], ensure_ascii=False)}

api_manifest:
{json.dumps(ai_context['api_manifest'], ensure_ascii=False)}

draft_bindings:
{json.dumps(ai_context['draft_bindings'], ensure_ascii=False)}

Return JSON only.
"""
    if len(prompt) > 180000:
        log(
            f"AI refine prompt is still too large ({len(prompt)} chars); fallback to heuristic draft",
            logging.WARNING,
        )
        return draft
    text = provider.generate(LLMRequest(
        prompt=prompt,
        system="You output JSON only.",
        response_format=API_RESPONSE_FORMAT,
        mode="precise",
    ))
    if not text:
        return draft
    try:
        refined = safe_json(extract_json(text))
        if isinstance(refined, dict) and isinstance(refined.get("bindings"), list):
            refined.setdefault("generationPolicy", draft.get("generationPolicy"))
            refined.setdefault("skippedScreens", draft.get("skippedScreens", []))
            refined.setdefault("parameterSourceGuide", PARAMETER_SOURCE_GUIDE)
            refined.setdefault("parameterSourceTypes", PARAMETER_SOURCE_TYPES)
            refined = filter_bindings_by_enabled_screens(refined, screens_manifest)
            if screens_manifest.get("uiBindingContract"):
                from .integration_contracts import enrich_bindings_with_contract
                refined = enrich_bindings_with_contract(refined, screens_manifest["uiBindingContract"])
            return refined
    except Exception as exc:
        log(f"AI refined binding parse failed, fallback to heuristic draft: {exc}")
    return draft


def run(
        requirements: str = "",
        output: str = "outputs",
        appid: Optional[str] = None,
        app_input: Optional[str] = None,
        api_input: Optional[str] = None,
        provider: str = "none",
        top_k: int = 5,
        threshold: int = 10,
        claude_cli_path: str = "claude",
        claude_model: Optional[str] = None,
        claude_cwd: Optional[str] = None,
        claude_timeout: int = 600,
        claude_permission_mode: Optional[str] = None,
        claude_tools: Optional[str] = None,
        claude_max_turns: Optional[int] = None,
        claude_extra_arg: Optional[List[str]] = None,
        claude_bare: bool = False,
        claude_use_stdin: bool = True,
        claude_no_session_persistence: bool = True,
        rc_input: Optional[str] = None,
) -> Dict[str, Any]:
    """函数入口"""
    from .common_utils import prepare_risk_control_input, validate_app_framework_input, validate_risk_control_options
    validate_risk_control_options(rc_input)
    if not requirements:
        from .common_utils import bundled_resource
        requirements = str(bundled_resource('resources/business_requirements.md'))
    validate_input_path(requirements, "--requirements", required=True)

    args = argparse.Namespace(
        provider=provider,
        claude_cli_path=claude_cli_path,
        claude_model=claude_model,
        claude_cwd=claude_cwd,
        claude_timeout=claude_timeout,
        claude_permission_mode=claude_permission_mode,
        claude_tools=claude_tools,
        claude_max_turns=claude_max_turns,
        claude_extra_arg=claude_extra_arg or [],
        claude_bare=claude_bare,
        claude_use_stdin=claude_use_stdin,
        claude_no_session_persistence=claude_no_session_persistence,
    )

    screens_manifest_path, api_manifest_path, effective_output = prepare_manifest_inputs(
        appid=appid,
        output=output,
        app_input=app_input,
        api_input=api_input,
    )
    validate_input_path(screens_manifest_path, "screens_manifest_path", required=True)
    validate_input_path(api_manifest_path, "api_manifest_path")
    screens_manifest_data = load_json(screens_manifest_path)
    validate_app_framework_input(screens_manifest_data)
    risk = prepare_risk_control_input(rc_input, logger=log)
    selected_modules = (["api"] if api_manifest_path is not None else []) + (["rc"] if risk['status'] == 'ready' else [])
    if api_manifest_path is None:
        log("stage=api status=skipped reason=api_input_unavailable")
        if not selected_modules:
            return {"status": "skipped", "reason": "no_valid_integration_input", "appid": appid,
                    "selectedModules": [], "riskControl": {key: risk[key] for key in ('status', 'reason', 'features', 'permissions')}}
        result = {"schemaVersion": 1, "kind": "app_api_bindings", "module": "api", "appid": appid,
                  "selectedModules": selected_modules, "bindings": [], "riskControl": {
                      **{key: risk[key] for key in ('status', 'reason', 'features', 'permissions')},
                      "bindings": extract_risk_control_events(screens_manifest_data), "archivePath": risk['archive_path'],
                      "submission": "manual_api_hook_required"}}
        output_path = resolve_binding_output_path(effective_output, str(appid), "api")
        write_file(json.dumps(result, ensure_ascii=False, indent=2), output_path)
        return result
    from .integration_contracts import recover_html_binding_hints
    screens_manifest_data = recover_html_binding_hints(Path(screens_manifest_path).parent, screens_manifest_data)
    api_manifest_data = load_json(api_manifest_path)
    requirements_text = Path(requirements).read_text(encoding="utf-8")

    draft = generate_api_bindings(
        screens_manifest=screens_manifest_data,
        api_manifest=api_manifest_data,
        requirements=requirements_text,
        top_k=top_k,
        threshold=threshold,
    )
    llm_provider = build_provider(args)
    result = refine_with_ai(llm_provider, draft, screens_manifest_data, api_manifest_data, requirements_text)
    result['selectedModules'] = selected_modules
    metadata = {key: risk[key] for key in ('status', 'reason', 'features', 'permissions')}
    if risk['status'] == 'ready':
        metadata['identity'] = risk['manifest'].get('identity', {})
        metadata['archivePath'] = risk['archive_path']
    result['riskControl'] = metadata
    for binding in result.get('bindings', []):
        mappings = list(binding.get('requestMapping', []))
        for step in binding.get('steps', []):
            mappings.extend(step.get('requestMapping', []))
        if any(str(mapping.get('source', '')).startswith('integrationPoint.collectSubmitInfoPayload') for mapping in mappings):
            binding['riskControl'] = dict(metadata)
            binding['postSubmit'] = {'targetScreen': 'loan_apply', 'missingDestination': 'user_completion_hook'}
    output_path = resolve_binding_output_path(effective_output, str(result.get("appid") or appid or ""), "api")
    write_file(json.dumps(result, ensure_ascii=False, indent=2), output_path)
    log(f"Generated {len(result.get('bindings', []))} api binding suggestions into {output_path}")
    return result


def main():
    """CLI 入口"""
    parser = argparse.ArgumentParser(description="Generate app integration bindings from manifests and requirements")
    parser.add_argument("--appid", required=True, help="APPID; used with output base dirs to resolve manifest paths")
    parser.add_argument("--app-input", required=True, help="Existing app base dir and <app-input>/<appid> artifact; screens_manifest.json must exist")
    parser.add_argument("--api-input", default=None, help="Optional API SDK base dir; <api-input>/<appid>; omitted/empty disables API; supplied base and <appid> directory must exist")
    parser.add_argument("--requirements", default=None, help="Optional task-specific requirements file; defaults to bundled resources/business_requirements.md")
    parser.add_argument("--output", required=True, help="输出目录基地址；写入 <output>/<appid>/app_api_bindings.json")
    parser.add_argument("--rc-input", default=None, help="Optional local tar (must exist) or HTTP/HTTPS URL; omitted/empty disables RC; download failures abort; artifact errors skip RC")
    parser.add_argument("--provider", default="none", choices=["openai", "gemini", "claude-code", "none"])
    parser.add_argument("--top-k", type=int, default=5, help="每个页面事件最多保留多少个候选接口")
    parser.add_argument("--threshold", type=int, default=10, help="候选接口的最低匹配分数门槛")

    parser.add_argument("--claude-cli-path", default="claude")
    parser.add_argument("--claude-model", default=None)
    parser.add_argument("--claude-cwd", default=None)
    parser.add_argument("--claude-timeout", type=int, default=600)
    parser.add_argument("--claude-permission-mode", default=None)
    parser.add_argument("--claude-tools", default=None)
    parser.add_argument("--claude-max-turns", type=int, default=None)
    parser.add_argument("--claude-extra-arg", action="append", default=[])
    parser.add_argument("--claude-bare", dest="claude_bare", action="store_true", default=False)
    parser.add_argument("--no-claude-bare", dest="claude_bare", action="store_false")
    parser.add_argument("--claude-use-stdin", dest="claude_use_stdin", action="store_true", default=True)
    parser.add_argument("--no-claude-use-stdin", dest="claude_use_stdin", action="store_false")
    parser.add_argument("--claude-no-session-persistence", dest="claude_no_session_persistence", action="store_true", default=True)
    parser.add_argument("--no-claude-no-session-persistence", dest="claude_no_session_persistence", action="store_false")

    args = parser.parse_args()

    run(
        requirements=args.requirements,
        output=args.output,
        appid=args.appid,
        app_input=args.app_input,
        api_input=args.api_input,
        provider=args.provider,
        top_k=args.top_k,
        threshold=args.threshold,
        claude_cli_path=args.claude_cli_path,
        claude_model=args.claude_model,
        claude_cwd=args.claude_cwd,
        claude_timeout=args.claude_timeout,
        claude_permission_mode=args.claude_permission_mode,
        claude_tools=args.claude_tools,
        claude_max_turns=args.claude_max_turns,
        claude_extra_arg=args.claude_extra_arg,
        claude_bare=args.claude_bare,
        claude_use_stdin=args.claude_use_stdin,
        claude_no_session_persistence=args.claude_no_session_persistence,
        rc_input=args.rc_input,
    )


if __name__ == "__main__":
    main()
