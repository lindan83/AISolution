#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Generate non-interactive app binding suggestions.

脚本定位：两阶段集成中的“绑定分析阶段”。
根据框架交付的交互、UI 契约、SDK 清单及可选 JSON 规则生成绑定。
"""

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


import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from .common_utils import (
    prepare_risk_control_input,
    resolve_api_input_path,
    resolve_app_input_path,
    resolve_integration_local_config,
    validate_app_framework_input,
    validate_input_path,
    validate_risk_control_options,
    write_file,
)
from .integration_contracts import load_contract
from .log_utils import log


SCRIPT_VERSION = "v1"


def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def merge_framework2_requirements(result, screens_manifest, requirements_path=None, *, contract=None, api_manifest=None):
    """Resolve explicit and shared rules against the framework handoff."""
    from .common_utils import bundled_resource
    from .integration_contracts import framework2_actions, resolve_shared_business_bindings

    explicit = []
    overrides = []
    for action in framework2_actions(screens_manifest):
        if isinstance(action.get('apiBinding'), dict) and action.get('id'):
            explicit.append(dict(action['apiBinding'], interactionId=action['id']))
    if requirements_path is not None:
        try:
            rules = load_json(requirements_path)
            if not isinstance(rules, dict):
                raise ValueError('JSON requirements must be an object')
            bindings = rules.get('bindings', [])
            validations = rules.get('prototypeValidationRules', [])
            overrides = rules.get('actionMappings', [])
            if not all(isinstance(value, list) for value in (bindings, validations, overrides)):
                overrides = []
                raise ValueError('bindings, prototypeValidationRules and actionMappings must be arrays')
            for binding in bindings:
                if isinstance(binding, dict) and isinstance(binding.get('interactionId'), str) and binding['interactionId']:
                    explicit.append(dict(binding, id=binding.get('id') if isinstance(binding.get('id'), str)
                                         and binding['id'] else binding['interactionId']))
                else:
                    result.setdefault('unresolvedEvents', []).append(
                        {'reason': 'Structured business binding needs an explicit interactionId'})
            result['prototypeValidationRules'] = validations
        except (ValueError, OSError) as error:
            result.setdefault('unresolvedEvents', []).append({'reason': str(error)})
    explicit_ids = {item.setdefault('id', item['interactionId']) for item in explicit}
    handled_interactions = {item['interactionId'] for item in explicit}
    if contract is None:
        contract = screens_manifest.get('uiBindingContract')
    resource = load_json(bundled_resource('resources/shared_business_binding_rules.json'))
    shared, unresolved = resolve_shared_business_bindings(screens_manifest, contract, api_manifest, resource, overrides)
    shared = [item for item in shared if item['interactionId'] not in handled_interactions]
    result.setdefault('unresolvedEvents', []).extend(
        item for item in unresolved if item.get('interactionId') not in handled_interactions)
    shared_ids = {item['id'] for item in shared}
    result['bindings'] = [item for item in result.get('bindings', [])
                          if item.get('id') not in explicit_ids | shared_ids] + shared + explicit
    return result


def run(
        requirements: Optional[str] = None,
        output: str = "outputs",
        appid: Optional[str] = None,
        app_input: Optional[str] = None,
        api_input: Optional[str] = None,
        rc_input: Optional[str] = None,
) -> Dict[str, Any]:
    validate_risk_control_options(rc_input)
    requirements_path = validate_input_path(requirements, "--requirements")
    if requirements_path is not None and requirements_path.suffix.lower() != ".json":
        raise ValueError("--requirements must be a structured JSON file")
    if not appid:
        raise ValueError("--appid is required")

    output_base = Path(output)
    app_dir = resolve_app_input_path(appid, output_base, app_input)
    api_dir = resolve_api_input_path(appid, output_base, api_input)
    screens_path = validate_input_path(app_dir / "screens_manifest.json", "screens_manifest_path", required=True)
    api_path = validate_input_path(api_dir / "api_manifest.json" if api_dir else None, "api_manifest_path")
    screens = load_json(screens_path)
    validate_app_framework_input(screens)
    contract_path = app_dir / "ui_binding_manifest.json"
    contract = load_contract(contract_path) if contract_path.is_file() else None
    api = load_json(api_path) if api_path else None
    appid = str(screens.get("appid") or (api or {}).get("appid") or appid)
    screens["localConfig"] = resolve_integration_local_config(screens, appid)
    risk = prepare_risk_control_input(rc_input, logger=log)
    selected_modules = (["api"] if api_path else []) + (["rc"] if risk["status"] == "ready" else [])
    result = {
        "schemaVersion": 1,
        "kind": "app_bindings" if api_path else "app_api_bindings",
        "module": "api",
        "appid": appid,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "inputs": {"screensManifestKind": screens.get("kind"), "apiManifestKind": (api or {}).get("kind")},
        "generationPolicy": {"requiresPageBindingHints": False, "explicitEventOnly": True},
        "selectedModules": selected_modules,
        "bindings": [],
        "unresolvedEvents": [],
    }
    merge_framework2_requirements(result, screens, requirements_path, contract=contract, api_manifest=api)
    metadata = {key: risk[key] for key in ("status", "reason", "features", "permissions")}
    if risk["status"] == "ready":
        metadata["identity"] = risk["manifest"].get("identity", {})
        metadata["archivePath"] = risk["archive_path"]
    if not api_path:
        log("stage=api status=skipped reason=api_input_unavailable")
        metadata["submission"] = "manual_api_hook_required"
    result["riskControl"] = metadata
    output_path = output_base / str(result["appid"]) / "app_api_bindings.json"
    write_file(json.dumps(result, ensure_ascii=False, indent=2), output_path)
    log(f"Generated {len(result['bindings'])} api binding suggestions into {output_path}")
    return result


def main():
    parser = argparse.ArgumentParser(description="Generate app integration bindings from structured manifests")
    parser.add_argument("--appid", required=True, help="APPID used to locate input and output artifacts")
    parser.add_argument("--app-input", required=True, help="Base directory containing <appid>/screens_manifest.json")
    parser.add_argument("--api-input", help="Optional base directory containing <appid>/api_manifest.json")
    parser.add_argument("--requirements", help="Optional app-specific JSON with bindings, actionMappings and prototypeValidationRules")
    parser.add_argument("--output", required=True, help="Output base directory for <appid>/app_api_bindings.json")
    parser.add_argument("--rc-input", help="Optional risk-control TAR file or HTTP/HTTPS URL")
    run(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
