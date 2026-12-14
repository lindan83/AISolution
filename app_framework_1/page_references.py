"""Static navigation checks for generated Flutter and Android View projects."""

import posixpath
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from functools import cache

from .compose_utils import _compose_vm_close, _compose_vm_mask


_DART_NAME = r"[A-Za-z_$][\w$]*"


def _reachable(roots, references):
    visited = set()
    pending = list(roots)
    while pending:
        node = pending.pop()
        if node not in visited:
            visited.add(node)
            pending.extend(references(node))
    return visited


def _require_page_references(pages, visited, entry):
    missing = sorted(f"{name} ({path})" for (path, name), node in pages.items() if node not in visited)
    if missing:
        raise ValueError(f"Generated pages have no reference reachable from {entry}: " + ", ".join(missing))


def _dart_declarations(code):
    """Index classes, helpers and route table variables at library scope."""
    masked = _compose_vm_mask(code.replace("'''", '"""'))
    start = position = 0
    while delimiter := re.search(r"[({\[;]", masked[position:]):
        opening = position + delimiter.start()
        char = masked[opening]
        header = masked[start:opening]
        if char != ";":
            position = _compose_vm_close(masked, opening) + 1
            if char != "{":
                continue
            declaration = re.search(
                rf"\bclass\s+({_DART_NAME})|(?<![\w$])({_DART_NAME})\s*\([^=]*\)\s*(?:async\s*\*?\s*|sync\s*\*\s*)?$",
                header,
            )
            if not declaration:
                continue
            name = declaration[1] or declaration[2]
            yield name, masked[opening + 1:position - 1], bool(declaration[1])
        else:
            position = opening + 1
            expression_function = re.search(rf"(?<![\w$])({_DART_NAME})\s*\([^=]*\)\s*(?:async\s+)?=>", header)
            getter = re.search(rf"\bget\s+({_DART_NAME})\s*=>", header)
            variable = re.search(rf"({_DART_NAME})\s*=(?!=|>)", header)
            declaration = min(filter(None, (expression_function, getter, variable)), key=lambda match: match.start(), default=None)
            if declaration:
                yield declaration[1], header[declaration.end():], False
        start = position


def validate_flutter_page_references(files, package_name):
    libraries = {item["path"]: item["content"] for item in files
                 if item["path"].startswith("lib/") and item["path"].endswith(".dart")}
    declarations, pages = {}, {}
    imports, exports, parts = defaultdict(list), defaultdict(list), defaultdict(list)
    builder_routes = {}
    for path, code in libraries.items():
        for name, body, is_class in _dart_declarations(code):
            node = (path, name)
            declarations[node] = body
            if is_class and name.endswith(("Screen", "Page")):
                pages[node] = node
        for kind, uri, prefix in re.findall(
                r"""(?m)^\s*(import|export|part)\s+['"]([^'"]+\.dart)['"](?:\s+as\s+(\w+))?""", code):
            if uri.startswith(f"package:{package_name}/"):
                target = "lib/" + uri.split("/", 1)[1]
            elif ":" not in uri:
                target = posixpath.normpath(posixpath.join(posixpath.dirname(path), uri))
            else:
                continue
            if kind == "part" and target.endswith(".g.dart"):
                # The generated table can dispatch through extension members.
                builder_routes[path] = re.findall(r"@TypedGoRoute\s*<\s*(\w+)\s*>", _compose_vm_mask(code))
            if target not in libraries:
                continue
            if kind == "import":
                imports[path].append((prefix, target))
            elif kind == "export":
                exports[path].append(target)
            else:
                parts[path].append(target)

    owners = {part: path for path, attached in parts.items() for part in attached}

    @cache
    def resolve(path, name, prefix):
        owner = owners.get(path, path)
        local = [(library, name) for library in (owner, *parts[owner]) if (library, name) in declarations]
        if not prefix and local:
            return local
        if name.startswith("_"):
            return []
        visible = _reachable((target for alias, target in imports[owner] if alias == prefix), exports.__getitem__)
        return [(library, name) for path in visible for library in (path, *parts[path])
                if (library, name) in declarations]

    def references(node):
        for match in re.finditer(rf"(?<![\w.$])(?:({_DART_NAME})\s*\.\s*)?({_DART_NAME})", declarations[node]):
            prefix, name = match[1] or "", match[2]
            targets = resolve(node[0], name, prefix)
            if name == "$appRoutes":
                route_libraries = ([owners.get(node[0], node[0])] if not prefix else
                                   [path for alias, path in imports[node[0]] if alias == prefix])
                for path in route_libraries:
                    yield from ((path, route) for route in builder_routes.get(path, ()) if (path, route) in declarations)
            if prefix and not targets:
                # A property/static member access also references its receiver.
                targets = resolve(node[0], prefix, "")
                if re.match(r"\s*\(", declarations[node][match.end():]) or name == "new":
                    yield from targets
                else:
                    yield from (target for target in targets if target not in pages)
                continue
            constructor = re.match(r"\s*(?:\.\s*(?:new\b|\w+\s*\()|\()", declarations[node][match.end():])
            yield from (target for target in targets if target not in pages or constructor)

    entry = ("lib/main.dart", "main")
    if entry not in declarations:
        raise ValueError("Flutter navigation validation requires a top-level main() in lib/main.dart")
    _require_page_references(pages, _reachable([entry], references), "lib/main.dart main()")


_ANDROID = "{http://schemas.android.com/apk/res/android}"
_RESOURCE = r"(layout|navigation)[./](\w+)"


def _android_xml(item):
    try:
        return ET.fromstring(item["content"])
    except ET.ParseError as error:
        raise ValueError(f"Invalid Android navigation or layout XML in {item['path']}: {error}") from error


def _android_classes(masked):
    declarations = list(re.finditer(r"(?<![.:\w])(?:(abstract|sealed)\s+)?(?:class|object)\s+(\w+)", masked))
    for index, match in enumerate(declarations):
        limit = declarations[index + 1].start() if index + 1 < len(declarations) else len(masked)
        end = match.end()
        header_parts = []
        while delimiter := re.search(r"[({;=]", masked[end:limit]):
            opening = end + delimiter.start()
            header_parts.append(masked[end:opening])
            if masked[opening] != "(":
                break
            end = _compose_vm_close(masked, opening) + 1
        else:
            opening = limit
            header_parts.append(masked[end:opening])
        if opening < limit and masked[opening] == "{":
            body = masked[opening + 1:_compose_vm_close(masked, opening)]
        else:
            body = ""
        base = re.search(r"(?:\bextends\s+|:\s*)([\w.]+)", "".join(header_parts))
        is_page = not match[1] and base and base[1].endswith(("Activity", "Fragment"))
        yield match[2], masked[match.end():opening] + body, is_page


def validate_android_page_references(files, namespace, *, navigation=None):
    from .android_utils import activity_declarations, pick_launcher_activity

    sources, pages, dependencies = {}, {}, defaultdict(set)
    roots, activities = set(), []
    for item in sorted(files, key=lambda item: (item["path"].endswith(".java"), item["path"])):
        path, code = item["path"], item["content"]
        if not path.endswith((".kt", ".java")):
            continue
        masked = _compose_vm_mask(code)
        activities.extend(activity_declarations(masked))
        package = re.search(r"(?m)^\s*package\s+([\w.]+)", masked)
        package = package[1] if package else namespace
        imports = {alias or name.rsplit(".", 1)[-1]: name for name, alias in
                   re.findall(r"(?m)^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?\s*;?\s*$", masked)}
        for name, body, is_page in _android_classes(masked):
            qualified = f"{package}.{name}"
            sources[qualified] = (package, imports, body)
            if is_page:
                pages[path, qualified] = qualified

    def qualified_name(name, package=namespace):
        if name.startswith("."):
            return package + name
        return name if "." in name else f"{package}.{name}"

    resources = set()
    for item in files:
        path = item["path"]
        resource = re.search(r"(?:^|/)res/(layout|navigation)(?:-[^/]+)?/(\w+)\.xml$", path)
        if resource:
            resource_key = "/".join(resource.groups())
            resources.add(resource_key)
            for element in _android_xml(item).iter():
                class_name = element.get(_ANDROID + "name") or element.get("class")
                if class_name:
                    dependencies[resource_key].add(qualified_name(class_name))
                for value in element.attrib.values():
                    if match := re.fullmatch("@" + _RESOURCE, value):
                        dependencies[resource_key].add("/".join(match.groups()))
        elif navigation is None and path == "app/src/main/AndroidManifest.xml":
            manifest = _android_xml(item)
            package = manifest.get("package") or namespace
            entries = manifest.findall("./application/activity") + manifest.findall("./application/activity-alias")
            for element in entries:
                name = element.get(_ANDROID + "targetActivity") or element.get(_ANDROID + "name")
                if not name:
                    continue
                qualified = qualified_name(name, package)
                launcher = any(category.get(_ANDROID + "name") in {
                    "android.intent.category.LAUNCHER", "android.intent.category.LEANBACK_LAUNCHER"}
                    for category in element.findall("./intent-filter/category"))
                if launcher or (element.get(_ANDROID + "exported") == "true" and element.find("intent-filter") is not None):
                    roots.add(qualified)
                for graph in element.findall("nav-graph"):
                    if match := re.fullmatch(r"@navigation/(\w+)", graph.get(_ANDROID + "value", "")):
                        dependencies[qualified].add("navigation/" + match[1])

    if navigation is not None:
        launcher = pick_launcher_activity(activities, navigation.get("start_screen"), None)
        if launcher:
            roots.add(launcher["full"])
    if not roots.intersection(sources):
        raise ValueError("Android View navigation validation requires a generated launcher Activity")

    bindings = {"".join(word.capitalize() for word in key.split("/")[1].split("_")) + "Binding": key
                for key in resources if key.startswith("layout/")}
    for owner, (package, imports, body) in sources.items():
        dependencies[owner].update("/".join(parts) for parts in re.findall(r"\bR\." + _RESOURCE, body))
        dependencies[owner].update(bindings[name] for name in re.findall(r"\b(\w+Binding)\s*\.\s*(?:inflate|bind)\s*\(", body)
                                   if name in bindings)
        calls = re.findall(r"\b([\w.]+?)(?=\s*(?:::class\b|\.class\b|\())", body)
        fragment_types = re.findall(r"\b(?:add|replace)\s*<\s*([\w.]+)\s*>\s*\(", body)
        for symbol in calls + fragment_types:
            name = imports.get(symbol) or qualified_name(symbol, package)
            if name in sources:
                dependencies[owner].add(name)
    _require_page_references(pages, _reachable(roots, dependencies.__getitem__), "the Android manifest entry")
