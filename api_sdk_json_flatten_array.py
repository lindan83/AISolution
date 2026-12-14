#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, List

import requests

from api_sdk.log_utils import logger

SUPPORTED_LANGUAGES = {"java", "kotlin", "dart"}
SUPPORTED_DATA_TYPES = {"map", "jsonobject"}
SUPPORTED_RESULT_TYPES = {"list", "array", "jsonarray"}
PARAM_TYPE_CHOICES = ["Map", "JsonObject"]
RETURN_TYPE_CHOICES = ["List", "Array", "JSONArray"]
IGNORED_ORIGIN_URI_PREFIXES = ("/tifi-slice/",)

def log(message: str, level: int = logging.INFO, *args, **kwargs):
    """记录日志"""
    logger.log(level, message, *args, **kwargs)


class JsonFlattenArrayGeneratorError(RuntimeError):
    pass


def _schema_key_parts(schema_key: str) -> Tuple[str, int]:
    match = re.match(r"^(.+)_v(\d+)$", schema_key)
    if not match:
        return schema_key, 0
    return match.group(1), int(match.group(2))


def _origin_uri_from_schema_base(schema_base: str) -> str:
    return "/" + schema_base.replace("_", "/")


def _strip_ignored_origin_uri_prefix(value: str) -> str:
    uri = str(value or "")
    for prefix in IGNORED_ORIGIN_URI_PREFIXES:
        if uri.startswith(prefix):
            return "/" + uri[len(prefix):]
    return uri


def _normalized_uri_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _strip_ignored_origin_uri_prefix(str(value)).lower())


def latest_predefined_schema_entries(api_doc: Dict[str, Any]) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    raw = api_doc.get("predefinedKeyJsonSchemaMap") or {}
    if not isinstance(raw, dict):
        return {}

    latest: Dict[str, Tuple[int, str, Dict[str, Any]]] = {}
    for schema_key, schema in raw.items():
        if not isinstance(schema, dict):
            continue
        base, version = _schema_key_parts(str(schema_key))
        existing = latest.get(base)
        if existing is None or version >= existing[0]:
            latest[base] = (version, str(schema_key), schema)
    return {base: (schema_key, schema) for base, (_, schema_key, schema) in latest.items()}


def api_by_origin_uri(api_doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for api in api_doc.get("apis", []) or []:
        if isinstance(api, dict) and api.get("originUri"):
            origin_uri = str(api.get("originUri"))
            result[origin_uri] = api
            result[_strip_ignored_origin_uri_prefix(origin_uri)] = api
    return result


def api_for_predefined_schema_base(api_doc: Dict[str, Any], schema_base: str) -> Optional[Dict[str, Any]]:
    target = _normalized_uri_key(schema_base)
    for api in api_doc.get("apis", []) or []:
        if not isinstance(api, dict):
            continue
        origin_uri = str(api.get("originUri") or "")
        if _normalized_uri_key(origin_uri) == target:
            return api
    return None


def _field_meta_by_original_key(api: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in api.get("showReqKeys", []) or []:
        if isinstance(item, dict) and item.get("originalKey"):
            result[str(item.get("originalKey"))] = item
    return result


def _convert_schema_keys_to_obfuscated(
        schema: Dict[str, Any],
        field_meta: Dict[str, Dict[str, Any]],
        parent_original_path: str = "",
        parent_obfuscated_path: str = "",
) -> Dict[str, Any]:
    converted: Dict[str, Any] = {"list": bool(schema.get("list", False))}
    properties = []
    for prop in schema.get("properties", []) or []:
        if not isinstance(prop, dict) or prop.get("key") is None:
            continue
        local_original_key = str(prop.get("key"))
        original_path = f"{parent_original_path}.{local_original_key}" if parent_original_path else local_original_key
        meta = field_meta.get(original_path) or field_meta.get(local_original_key) or {}
        if not meta.get("key"):
            raise JsonFlattenArrayGeneratorError(f"Cannot found obfuscated key of {local_original_key}")
        full_obfuscated_key = str(meta.get("key"))
        if parent_obfuscated_path and full_obfuscated_key.startswith(parent_obfuscated_path + "."):
            local_obfuscated_key = full_obfuscated_key[len(parent_obfuscated_path) + 1:]
        else:
            local_obfuscated_key = full_obfuscated_key.split(".")[-1]
        converted_prop: Dict[str, Any] = {
            "key": local_obfuscated_key,
            "list": bool(prop.get("list", False)),
        }
        if isinstance(prop.get("properties"), list):
            nested = _convert_schema_keys_to_obfuscated(
                prop,
                field_meta,
                parent_original_path=original_path,
                parent_obfuscated_path=full_obfuscated_key,
            )
            converted_prop["properties"] = nested.get("properties", [])
        properties.append(converted_prop)
    converted["properties"] = properties
    return converted


def predefined_schema_for_api_doc(
        api_doc: Dict[str, Any],
        schema_key: Optional[str] = None,
        origin_uri: Optional[str] = None,
) -> Tuple[str, str, Dict[str, Any]]:
    entries = latest_predefined_schema_entries(api_doc)
    if not entries:
        raise JsonFlattenArrayGeneratorError("api_doc.predefinedKeyJsonSchemaMap is empty")

    selected_base = None
    selected_key = None
    selected_schema = None

    if schema_key:
        raw = api_doc.get("predefinedKeyJsonSchemaMap") or {}
        schema = raw.get(schema_key)
        if not isinstance(schema, dict):
            raise JsonFlattenArrayGeneratorError(f"schema key not found: {schema_key}")
        selected_base, _ = _schema_key_parts(schema_key)
        selected_key = schema_key
        selected_schema = schema
    elif origin_uri:
        target_base = origin_uri.strip("/").replace("/", "_")
        if target_base not in entries:
            normalized_target = _normalized_uri_key(origin_uri)
            matched_base = None
            for base in entries.keys():
                if _normalized_uri_key(_origin_uri_from_schema_base(base)) == normalized_target:
                    matched_base = base
                    break
            target_base = matched_base or target_base
        if target_base not in entries:
            raise JsonFlattenArrayGeneratorError(f"no predefined schema for originUri: {origin_uri}")
        selected_base = target_base
        selected_key, selected_schema = entries[target_base]
    elif len(entries) == 1:
        selected_base, (selected_key, selected_schema) = next(iter(entries.items()))
    else:
        selected_base = sorted(entries.keys())[0]
        selected_key, selected_schema = entries[selected_base]

    api = api_by_origin_uri(api_doc).get(_origin_uri_from_schema_base(selected_base))
    if api is None:
        api = api_for_predefined_schema_base(api_doc, selected_base)
    if not isinstance(api, dict):
        raise JsonFlattenArrayGeneratorError(f"api not found for predefined schema: {selected_key}")

    field_meta = _field_meta_by_original_key(api)
    converted_schema = _convert_schema_keys_to_obfuscated(selected_schema, field_meta)
    return selected_key, str(api.get("originUri") or _origin_uri_from_schema_base(selected_base)), converted_schema


def normalize_language(value: str) -> str:
    language = str(value or "").strip().lower()
    if language not in SUPPORTED_LANGUAGES:
        raise JsonFlattenArrayGeneratorError(f"Unsupported language: {value}. Supported: java, kotlin, dart")
    return language


def normalize_data_type(value: str) -> str:
    raw = str(value or "").strip().lower().replace("_", "")
    aliases = {
        "map": "map",
        "hashmap": "map",
        "jsonmap": "map",
        "map<string,object>": "map",
        "map<string,dynamic>": "map",
        "java.util.map<string,object>": "map",
        "kotlin.collections.map<string, any?>": "map",
        "jsonobject": "jsonobject",
        "json": "jsonobject",
        "object": "jsonobject",
        "org.json.jsonobject": "jsonobject",
    }
    result = aliases.get(raw)
    if result not in SUPPORTED_DATA_TYPES:
        raise JsonFlattenArrayGeneratorError(f"Unsupported data_type: {value}. Supported: Map, JsonObject")
    return result


def normalize_result_type(value: str) -> str:
    raw = str(value or "").strip().lower().replace("_", "")
    aliases = {
        "list": "list",
        "arraylist": "list",
        "java.util.list<object>": "list",
        "kotlin.collections.list<any?>": "map",
        "list<object>": "list",
        "array": "array",
        "object[]": "array",
        "jsonarray": "jsonarray",
        "org.json.jsonarray": "jsonarray",
    }
    result = aliases.get(raw)
    if result not in SUPPORTED_RESULT_TYPES:
        raise JsonFlattenArrayGeneratorError(f"Unsupported result_type: {value}. Supported: list, array, JSONArray")
    return result


def normalize_language_types(language: str, param_type: str, return_type: str) -> Tuple[str, str]:
    language = normalize_language(language)
    data_type = normalize_data_type(param_type)
    result_type = normalize_result_type(return_type)
    if language == "dart":
        if data_type == "jsonobject":
            data_type = "map"
        if result_type in {"array", "jsonarray"}:
            result_type = "list"
    return data_type, result_type


def validate_identifier(value: str, label: str) -> str:
    if not re.match(r"^[A-Za-z_$][A-Za-z0-9_$]*$", value or ""):
        raise JsonFlattenArrayGeneratorError(f"invalid {label}: {value}")
    return value


def validate_package_name(package_name: str) -> str:
    package_name = str(package_name or "").strip()
    if not package_name:
        return ""
    for part in package_name.split("."):
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", part):
            raise JsonFlattenArrayGeneratorError(f"Invalid package_name: {package_name}")
    return package_name


def camel_to_snake(value: str) -> str:
    s1 = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", value)
    s2 = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1)
    return s2.replace("-", "_").lower()


def java_string_literal(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def java_schema_literal(schema: Any, indent: str = "        ") -> str:
    if isinstance(schema, dict):
        lines = ["new java.util.LinkedHashMap<String, Object>() {{"]
        for key, value in schema.items():
            lines.append(f"{indent}    put({java_string_literal(str(key))}, {java_schema_literal(value, indent + '    ')});")
        lines.append(f"{indent}}}")
        return "\n".join(lines)
    if isinstance(schema, list):
        if not schema:
            return "new java.util.ArrayList<Object>()"
        lines = ["new java.util.ArrayList<Object>() {{"]
        for item in schema:
            lines.append(f"{indent}    add({java_schema_literal(item, indent + '    ')});")
        lines.append(f"{indent}}}")
        return "\n".join(lines)
    if isinstance(schema, bool):
        return "Boolean.TRUE" if schema else "Boolean.FALSE"
    if schema is None:
        return "null"
    if isinstance(schema, (int, float)):
        return str(schema)
    return java_string_literal(str(schema))


def kotlin_string_literal(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def kotlin_schema_literal(schema: Any, indent: str = "        ") -> str:
    if isinstance(schema, dict):
        if not schema:
            return "emptyMap<String, Any?>()"
        body = []
        for key, value in schema.items():
            body.append(f"{indent}{kotlin_string_literal(str(key))} to {kotlin_schema_literal(value, indent + '    ')}")
        return "mapOf(\n" + ",\n".join(body) + f"\n{indent[:-4]})"
    if isinstance(schema, list):
        if not schema:
            return "emptyList<Any?>()"
        body = [f"{indent}{kotlin_schema_literal(item, indent + '    ')}" for item in schema]
        return "listOf(\n" + ",\n".join(body) + f"\n{indent[:-4]})"
    if isinstance(schema, bool):
        return "true" if schema else "false"
    if schema is None:
        return "null"
    if isinstance(schema, (int, float)):
        return str(schema)
    return kotlin_string_literal(str(schema))


def dart_string_literal(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def dart_schema_literal(schema: Any, indent: str = "    ") -> str:
    if isinstance(schema, dict):
        if not schema:
            return "<String, dynamic>{}"
        lines = ["<String, dynamic>{"]
        for key, value in schema.items():
            lines.append(f"{indent}{dart_string_literal(str(key))}: {dart_schema_literal(value, indent + '  ')},")
        lines.append(f"{indent[:-2]}}}")
        return "\n".join(lines)
    if isinstance(schema, list):
        if not schema:
            return "<dynamic>[]"
        lines = ["<dynamic>["]
        for item in schema:
            lines.append(f"{indent}{dart_schema_literal(item, indent + '  ')},")
        lines.append(f"{indent[:-2]}]")
        return "\n".join(lines)
    if isinstance(schema, bool):
        return "true" if schema else "false"
    if schema is None:
        return "null"
    if isinstance(schema, (int, float)):
        return str(schema)
    return dart_string_literal(str(schema))


def schema_properties(schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [prop for prop in schema.get("properties", []) or [] if isinstance(prop, dict) and prop.get("key")]


def java_data_param_type(data_type: str) -> str:
    return "java.util.Map<String, Object>" if data_type == "map" else "org.json.JSONObject"


def java_result_type(result_type: str) -> str:
    return {
        "list": "java.util.List<Object>",
        "array": "Object[]",
        "jsonarray": "org.json.JSONArray",
    }[result_type]


def java_read_expr(source_expr: str, key: str, data_type: str) -> str:
    literal = java_string_literal(key)
    if data_type == "map" and source_expr == "json":
        return f"{source_expr}.get({literal})"
    if data_type == "jsonobject" and source_expr == "json":
        return f"(({source_expr}.has({literal}) && !{source_expr}.isNull({literal})) ? {source_expr}.opt({literal}) : null)"
    return f"readValue({source_expr}, {literal})"


def java_has_expr(source_expr: str, key: str, data_type: str) -> str:
    literal = java_string_literal(key)
    if data_type == "map" and source_expr == "json":
        return f"{source_expr}.containsKey({literal})"
    if data_type == "jsonobject" and source_expr == "json":
        return f"({source_expr}.has({literal}) && !{source_expr}.isNull({literal}))"
    return f"hasValue({source_expr}, {literal})"


def java_emit_flatten_object(
        properties: List[Dict[str, Any]],
        source_expr: str,
        target_expr: str,
        data_type: str,
        indent: str,
        counter: List[int],
) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({java_read_expr(source_expr, key, data_type)});")
            continue

        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}Object {value_var} = {java_read_expr(source_expr, key, data_type)};")
        lines.append(f"{indent}if (!{java_has_expr(source_expr, key, data_type)} || {value_var} == null) {{")
        lines.append(f"{indent}    {target_expr}.add(null);")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    java.util.List<?> {list_var} = asList({value_var});")
            lines.append(f"{indent}    if ({list_var} == null) {{")
            lines.append(f"{indent}        {target_expr}.add(null);")
            lines.append(f"{indent}    }} else {{")
            lines.append(f"{indent}        java.util.List<Object> {array_var} = new java.util.ArrayList<Object>();")
            lines.append(f"{indent}        for (Object {item_var} : {list_var}) {{")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}            java.util.List<Object> {element_var} = new java.util.ArrayList<Object>();")
            lines.extend(java_emit_flatten_object(nested, item_var, element_var, data_type, indent + "            ", counter))
            lines.append(f"{indent}            {array_var}.add({element_var});")
            lines.append(f"{indent}        }}")
            lines.append(f"{indent}        {target_expr}.add({array_var});")
            lines.append(f"{indent}    }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    java.util.List<Object> {array_var} = new java.util.ArrayList<Object>();")
            lines.extend(java_emit_flatten_object(nested, value_var, array_var, data_type, indent + "    ", counter))
            lines.append(f"{indent}    {target_expr}.add({array_var});")
        lines.append(f"{indent}}}")
    return lines


def generate_java_source(
        schema: Dict[str, Any],
        appid: str,
        package_name: str,
        class_name: str,
        function_name: str,
        data_type: str,
        result_type: str,
) -> str:
    _ = appid
    package_name = validate_package_name(package_name)
    class_name = validate_identifier(class_name, "class_name")
    function_name = validate_identifier(function_name, "function_name")
    param_type = java_data_param_type(data_type)
    return_type = java_result_type(result_type)
    if result_type == "array":
        return_expression = "list.toArray(new Object[0])"
    elif result_type == "jsonarray":
        return_expression = "new org.json.JSONArray(list)"
    else:
        return_expression = "list"
    package_line = f"package {package_name};\n\n" if package_name else ""
    body = "\n".join(java_emit_flatten_object(schema_properties(schema), "json", "list", data_type, "        ", [0]))
    return f'''{package_line}public final class {class_name} {{
    public static {return_type} {function_name}({param_type} json) {{
        java.util.List<Object> list = new java.util.ArrayList<Object>();
{body}
        return {return_expression};
    }}

    @SuppressWarnings("unchecked")
    private static java.util.List<?> asList(Object value) {{
        if (value instanceof java.util.List) {{
            return (java.util.List<?>) value;
        }}
        if (value instanceof org.json.JSONArray) {{
            org.json.JSONArray array = (org.json.JSONArray) value;
            java.util.List<Object> result = new java.util.ArrayList<Object>(array.length());
            for (int i = 0; i < array.length(); i++) {{
                Object item = array.opt(i);
                result.add(item == org.json.JSONObject.NULL ? null : item);
            }}
            return result;
        }}
        if (value != null && value.getClass().isArray()) {{
            int length = java.lang.reflect.Array.getLength(value);
            java.util.List<Object> result = new java.util.ArrayList<Object>(length);
            for (int i = 0; i < length; i++) {{
                result.add(java.lang.reflect.Array.get(value, i));
            }}
            return result;
        }}
        return null;
    }}

    @SuppressWarnings("unchecked")
    private static Object readValue(Object value, String key) {{
        if (value instanceof java.util.Map) {{
            return ((java.util.Map<String, Object>) value).get(key);
        }}
        if (value instanceof org.json.JSONObject) {{
            org.json.JSONObject object = (org.json.JSONObject) value;
            return object.has(key) && !object.isNull(key) ? object.opt(key) : null;
        }}
        return null;
    }}

    private static boolean hasValue(Object value, String key) {{
        if (value instanceof java.util.Map) {{
            return ((java.util.Map<?, ?>) value).containsKey(key);
        }}
        if (value instanceof org.json.JSONObject) {{
            org.json.JSONObject object = (org.json.JSONObject) value;
            return object.has(key) && !object.isNull(key);
        }}
        return false;
    }}

    private {class_name}() {{}}
}}
'''


def kotlin_data_param_type(data_type: str) -> str:
    return "Map<String, Any?>" if data_type == "map" else "org.json.JSONObject"


def kotlin_result_type(result_type: str) -> str:
    return {
        "list": "List<Any?>",
        "array": "Array<Any?>",
        "jsonarray": "org.json.JSONArray",
    }[result_type]


def kotlin_read_expr(source_expr: str, key: str, data_type: str) -> str:
    literal = kotlin_string_literal(key)
    if data_type == "map" and source_expr == "json":
        return f"{source_expr}[{literal}]"
    return f"readValue({source_expr}, {literal})"


def kotlin_has_expr(source_expr: str, key: str, data_type: str) -> str:
    literal = kotlin_string_literal(key)
    if data_type == "map" and source_expr == "json":
        return f"{source_expr}.containsKey({literal})"
    return f"hasValue({source_expr}, {literal})"


def kotlin_emit_flatten_object(
        properties: List[Dict[str, Any]],
        source_expr: str,
        target_expr: str,
        data_type: str,
        indent: str,
        counter: List[int],
) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({kotlin_read_expr(source_expr, key, data_type)})")
            continue

        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}val {value_var} = {kotlin_read_expr(source_expr, key, data_type)}")
        lines.append(f"{indent}if (!{kotlin_has_expr(source_expr, key, data_type)} || {value_var} == null) {{")
        lines.append(f"{indent}    {target_expr}.add(null)")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    val {list_var} = asList({value_var})")
            lines.append(f"{indent}    if ({list_var} == null) {{")
            lines.append(f"{indent}        {target_expr}.add(null)")
            lines.append(f"{indent}    }} else {{")
            lines.append(f"{indent}        val {array_var} = mutableListOf<Any?>()")
            lines.append(f"{indent}        {list_var}.forEach {{ {item_var} ->")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}            val {element_var} = mutableListOf<Any?>()")
            lines.extend(kotlin_emit_flatten_object(nested, item_var, element_var, data_type, indent + "            ", counter))
            lines.append(f"{indent}            {array_var}.add({element_var})")
            lines.append(f"{indent}        }}")
            lines.append(f"{indent}        {target_expr}.add({array_var})")
            lines.append(f"{indent}    }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}    val {array_var} = mutableListOf<Any?>()")
            lines.extend(kotlin_emit_flatten_object(nested, value_var, array_var, data_type, indent + "    ", counter))
            lines.append(f"{indent}    {target_expr}.add({array_var})")
        lines.append(f"{indent}}}")
    return lines


def generate_kotlin_source(
        schema: Dict[str, Any],
        appid: str,
        package_name: str,
        class_name: str,
        function_name: str,
        data_type: str,
        result_type: str,
) -> str:
    _ = appid
    package_name = validate_package_name(package_name)
    class_name = validate_identifier(class_name, "class_name")
    function_name = validate_identifier(function_name, "function_name")
    param_type = kotlin_data_param_type(data_type)
    return_type = kotlin_result_type(result_type)
    if result_type == "array":
        return_expression = "list.toTypedArray()"
    elif result_type == "jsonarray":
        return_expression = "org.json.JSONArray(list)"
    else:
        return_expression = "list"
    package_line = f"package {package_name}\n\n" if package_name else ""
    body = "\n".join(kotlin_emit_flatten_object(schema_properties(schema), "json", "list", data_type, "        ", [0]))
    return f'''{package_line}object {class_name} {{
    @JvmStatic
    fun {function_name}(json: {param_type}): {return_type} {{
        val list = mutableListOf<Any?>()
{body}
        return {return_expression}
    }}

    private fun asList(value: Any?): List<Any?>? {{
        return when (value) {{
            is List<*> -> value
            is org.json.JSONArray -> List(value.length()) {{ index ->
                val item = value.opt(index)
                if (item == org.json.JSONObject.NULL) null else item
            }}
            is Array<*> -> value.toList()
            else -> null
        }}
    }}

    private fun readValue(value: Any?, key: String): Any? {{
        return when (value) {{
            is Map<*, *> -> value[key]
            is org.json.JSONObject -> if (value.has(key) && !value.isNull(key)) value.opt(key) else null
            else -> null
        }}
    }}

    private fun hasValue(value: Any?, key: String): Boolean {{
        return when (value) {{
            is Map<*, *> -> value.containsKey(key)
            is org.json.JSONObject -> value.has(key) && !value.isNull(key)
            else -> false
        }}
    }}
}}
'''


def dart_result_type(result_type: str) -> str:
    return {
        "list": "List<dynamic>",
        "array": "List<dynamic>",
        "jsonarray": "List<dynamic>",
    }[result_type]


def dart_data_param_type(data_type: str) -> str:
    return "Map<String, dynamic>"


def dart_read_expr(source_expr: str, key: str) -> str:
    return f"{source_expr}[{dart_string_literal(key)}]"


def dart_has_expr(source_expr: str, key: str) -> str:
    return f"{source_expr}.containsKey({dart_string_literal(key)})"


def dart_emit_flatten_object(
        properties: List[Dict[str, Any]],
        source_expr: str,
        target_expr: str,
        indent: str,
        counter: List[int],
) -> List[str]:
    lines: List[str] = []
    for prop in properties:
        key = str(prop.get("key"))
        nested = schema_properties(prop)
        if not nested:
            lines.append(f"{indent}{target_expr}.add({dart_read_expr(source_expr, key)});")
            continue

        value_var = f"value{counter[0]}"
        counter[0] += 1
        lines.append(f"{indent}final {value_var} = {dart_read_expr(source_expr, key)};")
        lines.append(f"{indent}if (!{dart_has_expr(source_expr, key)} || {value_var} == null) {{")
        lines.append(f"{indent}  {target_expr}.add(null);")
        lines.append(f"{indent}}} else {{")
        if bool(prop.get("list", False)):
            list_var = f"list{counter[0]}"
            item_var = f"item{counter[0]}"
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}  final {list_var} = _asList({value_var});")
            lines.append(f"{indent}  if ({list_var} == null) {{")
            lines.append(f"{indent}    {target_expr}.add(null);")
            lines.append(f"{indent}  }} else {{")
            lines.append(f"{indent}    final {array_var} = <dynamic>[];")
            lines.append(f"{indent}    for (final {item_var} in {list_var}) {{")
            element_var = f"element{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}      final {element_var} = <dynamic>[];")
            lines.extend(dart_emit_flatten_object(nested, item_var, element_var, indent + "      ", counter))
            lines.append(f"{indent}      {array_var}.add({element_var});")
            lines.append(f"{indent}    }}")
            lines.append(f"{indent}    {target_expr}.add({array_var});")
            lines.append(f"{indent}  }}")
        else:
            array_var = f"array{counter[0]}"
            counter[0] += 1
            lines.append(f"{indent}  final {array_var} = <dynamic>[];")
            lines.extend(dart_emit_flatten_object(nested, value_var, array_var, indent + "  ", counter))
            lines.append(f"{indent}  {target_expr}.add({array_var});")
        lines.append(f"{indent}}}")
    return lines


def generate_dart_source(
        schema: Dict[str, Any],
        appid: str,
        package_name: str,
        class_name: str,
        function_name: str,
        data_type: str,
        result_type: str,
) -> str:
    _ = appid
    _ = package_name
    _ = data_type
    class_name = validate_identifier(class_name, "class_name")
    function_name = validate_identifier(function_name, "function_name")
    param_type = dart_data_param_type(data_type)
    return_type = dart_result_type(result_type)
    body = "\n".join(dart_emit_flatten_object(schema_properties(schema), "json", "list", "    ", [0]))
    return f'''class {class_name} {{
  static {return_type} {function_name}({param_type} json) {{
    final list = <dynamic>[];
{body}
    return list;
  }}

  static List<dynamic>? _asList(dynamic value) {{
    if (value is List) {{
      return value;
    }}
    return null;
  }}
}}
'''


def generate_source(
        api_doc: Dict[str, Any],
        language: str,
        appid: str,
        package_name: str,
        class_name: str,
        function_name: str,
        param_type: str,
        return_type: str,
) -> str:
    language = normalize_language(language)
    data_type, result_type = normalize_language_types(language, param_type, return_type)
    _, _, schema = predefined_schema_for_api_doc(api_doc)
    if language == "java":
        return generate_java_source(schema, appid, package_name, class_name, function_name, data_type, result_type)
    if language == "kotlin":
        return generate_kotlin_source(schema, appid, package_name, class_name, function_name, data_type, result_type)
    if language == "dart":
        return generate_dart_source(schema, appid, package_name, class_name, function_name, data_type, result_type)
    raise JsonFlattenArrayGeneratorError(f"unsupported language: {language}")


def output_file_path(output_dir: str, language: str, class_name: str) -> Path:
    language = normalize_language(language)
    class_name = validate_identifier(class_name, "class_name")
    suffix = {"java": ".java", "kotlin": ".kt", "dart": ".dart"}[language]
    filename = camel_to_snake(class_name) + suffix if language == "dart" else class_name + suffix
    return Path(output_dir) / filename


def write_generated_file(source: str, output_dir: str, language: str, class_name: str) -> Path:
    path = output_file_path(output_dir, language, class_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def generate_file_from_api_doc(
        api_doc: Dict[str, Any],
        language: str,
        appid: str,
        package_name: str,
        class_name: str,
        function_name: str,
        param_type: str,
        return_type: str,
        output_dir: str,
) -> Path:
    source = generate_source(
        api_doc,
        language=language,
        appid=appid,
        package_name=package_name,
        class_name=class_name,
        function_name=function_name,
        param_type=param_type,
        return_type=return_type,
    )
    return write_generated_file(source, output_dir, language, class_name)


def rewrite_url(url: str) -> str:
    pattern = r'(?<=/help/)[^?]+(?=\?basePath=)'
    return re.sub(pattern, 'reqRespRewrite', url)


def load_api_doc_from_url(url : str):
    url = rewrite_url(url)
    response = requests.get(url)
    if response.ok:
        return response.text
    raise JsonFlattenArrayGeneratorError("Client Error for %s, code: %d" %(url, response.status_code))


def load_api_doc(path: str):
    if path.startswith("http://") or path.startswith("https://"):
        doc_json_str = load_api_doc_from_url(path)
        d: Dict[str, Any] = json.loads(doc_json_str)
    else:
        api_doc_path = Path(path)
        d: Dict[str, Any] = json.loads(api_doc_path.read_text(encoding="utf-8"))
    clean_d: Dict[str, Any] = {'protocol': d.get("protocol", "JSON")}
    protocol = d.get("protocol", "JSON")
    apis = d.get("apis", [])
    clean_apis = []
    submit_info_apis = []
    for api in apis:
        if protocol == "PROTOBUF":
            proto_name = api.get("garbleProtoName", "")
            proto_source = api.get("garbleProtoSource", "")
            req_proto_main_type = api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
            resp_proto_main_type = api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")

            if not proto_name or not proto_source or not req_proto_main_type or not resp_proto_main_type:
                # 对于 PROTOBUF 协议，仅提取 PROTOBUF 定义接口
                continue
            clean_api = {
                "originUri": api["originUri"],
                "uri": api["uri"],
                "uriDesc": api.get("uriDesc", ""),
                "showReqKeys": api["showReqKeys"],
                "showRespKeys": api["showRespKeys"],
                "protoName": proto_name,
                "protoSource": proto_source,
                "reqProtoMainType": req_proto_main_type,
                "respProtoMainType": resp_proto_main_type
            }
            clean_apis.append(clean_api)
        else:
            # 专门处理util/submitInfo多版本共存情况
            if api.get("originUri", "").endswith("util/submitInfo"):
                submit_info_apis.append(api)
            else:
                clean_api = {
                    "originUri": api["originUri"],
                    "uri": api["uri"],
                    "uriDesc": api.get("uriDesc", ""),
                    "showReqKeys": api["showReqKeys"],
                    "showRespKeys": api["showRespKeys"],
                    "protoName": api.get("garbleProtoName", ""),
                    "protoSource": api.get("garbleProtoSource", ""),
                    "reqProtoMainType": api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", ""),
                    "respProtoMainType": api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
                }
                clean_apis.append(clean_api)

    if len(submit_info_apis) > 1:
        index = -1
        max_tag_length = 0
        for idx, submit_info_api in enumerate(submit_info_apis):
            if submit_info_api.get("tags", []):
                tag_length = len(submit_info_api.get("tags", []))
                if tag_length > max_tag_length:
                    index = idx
                    max_tag_length = tag_length
        # 取tags最长的元素
        submit_info_api = submit_info_apis[index]
    elif len(submit_info_apis) == 1:
        submit_info_api = submit_info_apis[0]
    else:
        submit_info_api = None

    if submit_info_api:
        clean_submit_info_api = {
            "originUri": submit_info_api["originUri"],
            "uri": submit_info_api["uri"],
            "uriDesc": submit_info_api.get("uriDesc", ""),
            "showReqKeys": submit_info_api["showReqKeys"],
            "showRespKeys": submit_info_api["showRespKeys"],
            "protoName": submit_info_api.get("garbleProtoName", ""),
            "protoSource": submit_info_api.get("garbleProtoSource", ""),
            "reqProtoMainType": submit_info_api.get("reqDynamicProtoMainTypeInfo", {}).get("protoMainType", ""),
            "respProtoMainType": submit_info_api.get("respDynamicProtoMainTypeInfo", {}).get("protoMainType", "")
        }
        clean_apis.append(clean_submit_info_api)

    clean_d["apis"] = clean_apis

    plugins = d.get("basePathConfigs", [])
    filtered_plugin_keys = ["CryptoPlugin", "BasePathRequestRewritePlugin", "BasePathResponseRewritePlugin"]
    for plugin in plugins:
        if plugin["configKey"] in filtered_plugin_keys:
            plugin_name = plugin["configKey"]
            plugin_config = json.loads(plugin["configValue"])
            if plugin_name == "BasePathRequestRewritePlugin":
                config_value = plugin_config["renameHeaders"]
                clean_d["headersMapping"] = config_value
            elif plugin_name == "CryptoPlugin":
                clean_d["requestEncryption"] = plugin_config
            elif plugin_name == "BasePathResponseRewritePlugin":
                clean_d["responseMapping"] = plugin_config

    if d.get("predefinedKeyJsonSchemaMap"):
        clean_d["predefinedKeyJsonSchemaMap"] = d.get("predefinedKeyJsonSchemaMap", {})

    if clean_d.get("predefinedKeyJsonSchemaMap"):
        # 配置了predefinedKeyJsonSchema协议，要求必须存在pxgw_customization_extra_headers的混淆key
        headers_mapping = clean_d.get("headersMapping", {})
        if "pxgw_customization_extra_headers" not in headers_mapping.values():
            # 未配置请求头名称混淆
            raise JsonFlattenArrayGeneratorError("pxgw_customization_extra_headers name is not obfuscated.")
        header_keys = clean_d.get("requestEncryption", {}).get("headerValueMix", {}).get("headerKeys", [])
        if "pxgw_customization_extra_headers" not in header_keys:
            raise JsonFlattenArrayGeneratorError("pxgw_customization_extra_headers name and value is not obfuscated.")

    return clean_d


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate standalone JSON flatten-array helper source")
    parser.add_argument("api_doc", help="Path to api_doc JSON")
    parser.add_argument("--language", required=True, choices=sorted(SUPPORTED_LANGUAGES))
    parser.add_argument("--appid", required=True)
    parser.add_argument("--package-name", default="", help="Package path. Ignored for dart")
    parser.add_argument("--class-name", required=True)
    parser.add_argument("--function-name", required=True)
    parser.add_argument("--param-type", required=True, choices=PARAM_TYPE_CHOICES, help="java/kotlin: Map or JsonObject; dart: JsonObject is mapped to Map")
    parser.add_argument("--return-type", required=True, choices=RETURN_TYPE_CHOICES, help="java/kotlin: List, Array, JSONArray; dart: Array/JSONArray are mapped to List")
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()

    api_doc = load_api_doc(args.api_doc)
    try:
        output_path = generate_file_from_api_doc(
            api_doc,
            language=args.language,
            appid=args.appid,
            package_name=args.package_name,
            class_name=args.class_name,
            function_name=args.function_name,
            param_type=args.param_type,
            return_type=args.return_type,
            output_dir=args.output_dir,
        )
    except JsonFlattenArrayGeneratorError as exc:
        log(f"error: {exc}", level=logging.ERROR)
        raise SystemExit(1)
    log(f"Generated files into {output_path}.")


if __name__ == "__main__":
    main()

# python3 api_sdk_json_flatten_array.py http://119.13.84.31:9090/help/reqRespRewriteTable\?basePath\=/nryuxwxk --appid twinkate-nigeria, --language dart --package-name com.twinkate.network --class-name FlattenUtils --function-name flattenToArray --param-type Map --return-type List --output-dir outputs/api/flatten_api/twinkate-nigeria
