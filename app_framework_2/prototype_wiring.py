"""Index the generated prototype's replacement points from its actual source."""

import re
from pathlib import Path

from .compose_utils import _compose_vm_close, _compose_vm_mask


PROTOTYPE_WIRING_MANIFEST = "prototype_wiring_manifest.json"

PROTOTYPE_WIRING_RULES = """
PROTOTYPE WIRING POINTS (all native platforms):
- Give every placeholder at a key interaction its own replaceable method, called by the generated
  interaction handler. Use names starting with prototypeValidate, prototypeRequestPermission or
  prototypeBusiness, respectively. Use an ordinary block-bodied Kotlin/Java/Dart method.
- Put this source comment immediately above the method declaration, using the exact interaction ID
  and actual method name: // @builder2-wiring <interactionId> <validation|permission|business> <methodName>
- Each stub returns Boolean/boolean/bool and its body is only `return true`. This permits the
  prototype to continue and conveys no real business result. In a named UI handler in the same file,
  use this exact control flow: `if (!prototypeBusinessExample(inputs)) { showUnavailable(); return; }`
  (omit semicolons where appropriate). Apply it to every stub call. Put the protected actions
  and navigation after this guard. In the false branch
  clear busy state, retain the draft and show the documented error or a localized unavailable message.
  There must be no navigation, result callback or persistent business write in this branch.
- Do not mark implemented checks or real platform actions as stubs. Keep ordinary UI event handlers
  and typed result receivers separate. The builder derives prototype_wiring_manifest.json from
  native source; do not emit this file yourself.
- An optional entry-time app update check uses a typed lifecycle callback and an independent
  local deadline. Do not add a prototype business guard to that callback.
"""

_PREFIXES = {
    "validation": "prototypeValidate",
    "permission": "prototypeRequestPermission",
    "business": "prototypeBusiness",
}
_MARKER = re.compile(
    r"^\s*//\s*@builder2-wiring\s+(\S+)\s+(validation|permission|business)\s+([A-Za-z_]\w*)\s*$"
)
_DECLARATION = re.compile(
    r"(?m)^[ \t]*(?:(?:private|public|protected|internal|static|final)\s+)*"
    r"(?P<declaration>fun|void|boolean|bool)\s+"
    r"(?P<method>prototype(?:Validate|RequestPermission|Business)\w*)\s*\("
)


def _is_guarded_call(masked, position):
    if not re.search(r'\bif\s*\(\s*!\s*$', masked[:position]):
        return False
    args_end = _compose_vm_close(masked, masked.index('(', position))
    block = re.match(r'\s*\)\s*\{', masked[args_end + 1:])
    if not block:
        return False
    opening = args_end + block.end()
    closing = _compose_vm_close(masked, opening)
    # Nullable handlers use null to stop without emitting a navigation intent.
    branch = masked[opening + 1:closing]
    return bool(re.fullmatch(r'(?s)\s*\S.*?[;\n]\s*return(?:[ \t]+null)?\s*;?\s*', branch))


def collect_prototype_wiring(files, navigation):
    """Require each named stub to be declared, annotated and called in its source file."""
    by_id = {}
    for action in navigation.get("actions", []):
        by_id.setdefault(action["id"], []).append(action)
    points = []
    for item in files:
        path, source = item["path"], item["content"]
        if Path(path).suffix not in {".kt", ".java", ".dart"} or path.endswith(".g.dart"):
            continue
        masked = _compose_vm_mask(source)
        declarations = list(_DECLARATION.finditer(masked))
        declared = {match.start("method") for match in declarations}
        strict = navigation.get("guardedPrototypeWiring", False)
        lines = source.splitlines()
        markers = {line: text for line, text in enumerate(lines, 1)
                   if re.match(r"^\s*//\s*@builder2-wiring\b", text)}
        for declaration in declarations:
            line = masked.count("\n", 0, declaration.start()) + 1
            method = declaration["method"]
            location = f"{path}:{line}"
            marker = _MARKER.fullmatch(markers.pop(line - 1, ""))
            if not marker or marker[3] != method or not method.startswith(_PREFIXES[marker[2]]):
                raise ValueError(f"{location}: {method} needs its matching @builder2-wiring marker")
            interaction_id, kind, _ = marker.groups()
            actions = by_id.get(interaction_id)
            if not actions:
                raise ValueError(f"{location}: unknown wiring interaction {interaction_id}")
            if any(action.get("kycExit") or action.get("localKycRetention") for action in actions):
                raise ValueError(f"{location}: {interaction_id} is local KYC navigation and must not use a prototype stub")
            if kind == "permission" and any(action.get("platformPermission") for action in actions):
                raise ValueError(f"{location}: {interaction_id} has a concrete platformPermission and needs a real runtime request")
            parameters_end = _compose_vm_close(masked, declaration.end() - 1)
            body = re.match(r"\s*(?::\s*(Boolean|Unit)\s*)?\{", masked[parameters_end + 1:])
            if not body:
                raise ValueError(f"{location}: {method} needs a block body")
            return_type = body[1] or declaration["declaration"]
            boolean = return_type in {"Boolean", "boolean", "bool"}
            valid_types = {"Boolean", "boolean", "bool"} if strict or kind == "validation" else {
                "fun", "Unit", "void", "Boolean", "boolean", "bool"
            }
            if return_type not in valid_types:
                raise ValueError(f"{location}: {method} has an invalid {kind} return type")
            body_start = parameters_end + body.end()
            body_end = _compose_vm_close(masked, body_start)
            statement = source[body_start + 1:body_end].strip()
            valid = re.fullmatch(r"return\s+true\s*;?", statement) if boolean else not statement
            if not valid:
                raise ValueError(f"{location}: {method} has an invalid {kind} placeholder body")
            # Exclude declarations. A comment, string or disconnected declaration is not a call.
            calls = [m.start() for m in re.finditer(rf"\b{re.escape(method)}\s*\(", masked)
                     if m.start() not in declared]
            caller_lines = [masked.count("\n", 0, position) + 1 for position in calls]
            if not caller_lines:
                raise ValueError(f"{location}: {method} must be called by the interaction handler in this file")
            guarded = boolean and all(_is_guarded_call(masked, position) for position in calls)
            if strict and not guarded:
                raise ValueError(f"{location}: every {method} call needs an unavailable branch that returns")
            point = {
                "interactionId": interaction_id, "kind": kind, "status": "pending",
                "source": {
                    "path": path, "symbol": method, "signature": source[declaration.start():body_start].strip(),
                    "line": line, "callLines": caller_lines,
                },
                "sourceScreens": list(dict.fromkeys(action["screen"] for action in actions)),
                "triggerElementIds": list(dict.fromkeys(
                    element for action in actions for element in action.get("triggerElementIds") or [])),
                "defaultBehavior": ("allow_prototype_validation" if kind == "validation" else
                                    "allow_prototype_continuation" if boolean else "no_operation"),
            }
            if guarded:
                point["guardedContinuation"] = True
            points.append(point)
        if markers:
            raise ValueError(f"{path}:{min(markers)}: @builder2-wiring must precede a prototype stub declaration")
    manifest = {"schemaVersion": 1, "kind": "prototype_wiring_manifest",
                "points": sorted(points, key=lambda point: (point["source"]["path"], point["source"]["line"]))}
    if navigation.get("guardedPrototypeWiring"):
        attached = {point["interactionId"] for point in points if point["kind"] in ("permission", "business")}
        manifest["unresolved"] = [
            {"interactionId": action["id"], "screen": action["screen"], "reason": "business_rule_or_hook_required"}
            for action in navigation.get("actions", [])
            if action.get("requiresBusinessWiring") and action["id"] not in attached
        ]
    return manifest


def written_prototype_wiring(project_dir, platform, navigation):
    project = Path(project_dir)
    roots = ("lib", "android/app/src/main") if platform == "flutter" else ("app/src/main",)
    files = [{"path": path.relative_to(project).as_posix(), "content": path.read_text(encoding="utf-8")}
             for root in roots for path in (project / root).rglob("*")
             if path.is_file() and path.suffix in {".kt", ".java", ".dart"}]
    return collect_prototype_wiring(files, navigation)
