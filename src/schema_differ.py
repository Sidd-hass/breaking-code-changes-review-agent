"""Syntactic and semantic differ for OpenAPI / Swagger specs."""

import json
import logging
from typing import Dict, Any, List, Optional
import yaml
from .models import BreakingIssue, RiskCategory, RiskSeverity

logger = logging.getLogger(__name__)


def parse_openapi_spec(content: str) -> Optional[Dict[str, Any]]:
    """Parse JSON or YAML OpenAPI content."""
    try:
        if content.strip().startswith("{"):
            return json.loads(content)
        return yaml.safe_load(content)
    except Exception as e:
        logger.debug(f"Failed to parse OpenAPI spec: {e}")
        return None


def diff_openapi_specs(
    old_content: str, new_content: str, file_path: str = "openapi.json"
) -> List[BreakingIssue]:
    """Compare old vs new OpenAPI specs to detect contract breakages."""
    old_spec = parse_openapi_spec(old_content)
    new_spec = parse_openapi_spec(new_content)

    if not old_spec or not new_spec:
        return []

    issues: List[BreakingIssue] = []
    old_paths = old_spec.get("paths", {})
    new_paths = new_spec.get("paths", {})

    # 1. Check for removed endpoints or HTTP methods
    for path, old_methods in old_paths.items():
        if path not in new_paths:
            issues.append(
                BreakingIssue(
                    id=f"OAS-DEL-{len(issues)+1:03d}",
                    title=f"Removed API Endpoint '{path}'",
                    category=RiskCategory.API_CONTRACT_BREAK,
                    severity=RiskSeverity.CRITICAL,
                    file_path=file_path,
                    description=f"Path '{path}' was deleted from the OpenAPI specification.",
                    production_failure_scenario="Active clients, mobile apps, or third-party webhooks sending requests to this route will receive 404 Not Found.",
                    recommended_fix="Deprecate the endpoint with 'deprecated: true' before deleting it, or maintain a backward-compatible redirect.",
                )
            )
            continue

        new_methods = new_paths.get(path, {})
        for method, old_def in old_methods.items():
            if method.lower() in ("get", "post", "put", "delete", "patch"):
                if method not in new_methods:
                    issues.append(
                        BreakingIssue(
                            id=f"OAS-MTH-{len(issues)+1:03d}",
                            title=f"Removed HTTP {method.upper()} on '{path}'",
                            category=RiskCategory.API_CONTRACT_BREAK,
                            severity=RiskSeverity.CRITICAL,
                            file_path=file_path,
                            description=f"HTTP method {method.upper()} was removed from endpoint '{path}'.",
                            production_failure_scenario="Clients calling this endpoint with this HTTP method will receive 405 Method Not Allowed.",
                            recommended_fix="Preserve the method or support it alongside new routes.",
                        )
                    )

    # 2. Check for newly required query or path parameters
    for path, new_methods in new_paths.items():
        if path in old_paths:
            old_methods = old_paths[path]
            for method, new_def in new_methods.items():
                if method in old_methods and isinstance(new_def, dict):
                    old_params = {
                        p.get("name"): p
                        for p in old_methods[method].get("parameters", [])
                        if isinstance(p, dict)
                    }
                    new_params = {
                        p.get("name"): p
                        for p in new_def.get("parameters", [])
                        if isinstance(p, dict)
                    }

                    for param_name, param_obj in new_params.items():
                        is_now_required = param_obj.get("required", False)
                        was_required = old_params.get(param_name, {}).get("required", False) if param_name in old_params else False

                        if is_now_required and not was_required:
                            issues.append(
                                BreakingIssue(
                                    id=f"OAS-REQ-{len(issues)+1:03d}",
                                    title=f"Added Required Parameter '{param_name}' on {method.upper()} {path}",
                                    category=RiskCategory.API_CONTRACT_BREAK,
                                    severity=RiskSeverity.HIGH,
                                    file_path=file_path,
                                    description=f"Parameter '{param_name}' was made mandatory without backward compatibility.",
                                    production_failure_scenario="Existing clients will omit this parameter, causing 422 Unprocessable Entity / 400 Bad Request validation failures.",
                                    recommended_fix="Make the parameter optional or provide a default fallback value.",
                                )
                            )

    return issues
