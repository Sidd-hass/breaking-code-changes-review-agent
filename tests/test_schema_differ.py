import pytest
from src.schema_differ import diff_openapi_specs
from src.models import RiskCategory, RiskSeverity

OLD_SPEC = """
{
  "openapi": "3.0.0",
  "paths": {
    "/users": {
      "get": { "summary": "Get users" },
      "post": { "summary": "Create user" }
    },
    "/orders/{id}": {
      "get": {
        "parameters": [
          { "name": "id", "in": "path", "required": true }
        ]
      }
    }
  }
}
"""

NEW_SPEC = """
{
  "openapi": "3.0.0",
  "paths": {
    "/users": {
      "get": { "summary": "Get users" }
    },
    "/orders/{id}": {
      "get": {
        "parameters": [
          { "name": "id", "in": "path", "required": true },
          { "name": "client_token", "in": "query", "required": true }
        ]
      }
    }
  }
}
"""


def test_diff_openapi_removed_method():
    issues = diff_openapi_specs(OLD_SPEC, NEW_SPEC)
    assert len(issues) == 2
    
    # 1. Removed POST /users
    deleted_post = next(i for i in issues if "POST" in i.title)
    assert deleted_post.category == RiskCategory.API_CONTRACT_BREAK
    assert deleted_post.severity == RiskSeverity.CRITICAL

    # 2. Added required parameter client_token
    new_required_param = next(i for i in issues if "client_token" in i.title)
    assert new_required_param.category == RiskCategory.API_CONTRACT_BREAK
    assert new_required_param.severity == RiskSeverity.HIGH
