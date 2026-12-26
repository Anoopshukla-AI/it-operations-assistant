"""Multi-tenant identity + RBAC (framework-free, unit-testable).

Keys come from env, never code:
  ENTERPRISE_API_KEYS='{"<key>":{"tenant":"acme","user":"priya@acme.com","role":"agent"}}'
Legacy keys still work: APP_API_KEY -> tenant "default", role "agent";
APP_ADMIN_KEY -> tenant "default", role "admin". No keys = FAIL CLOSED
(503 auth_not_configured) unless ALLOW_DEV_AUTH=1 is set explicitly for
local demo only — never in a deployed environment.

A principal is bound to ONE tenant. X-Tenant-Id may repeat that tenant but
can never widen it; only platform_admin may name another tenant.
"""
import json, os, secrets
from dataclasses import dataclass

PERMISSIONS = {
    "requester": {"ticket:create", "ticket:read_own"},
    "viewer": {"ticket:read_tenant", "analytics:read", "trace:read", "eval:read",
               "remediation:read"},
    "agent": {"ticket:create", "ticket:read_tenant", "analytics:read", "trace:read",
              "eval:read", "remediation:propose", "remediation:read"},
    "approver": {"ticket:read_tenant", "ticket:approve", "analytics:read",
                 "trace:read", "eval:read", "remediation:approve", "remediation:read"},
    "admin": {"ticket:create", "ticket:read_tenant", "ticket:read_own",
              "ticket:approve", "analytics:read", "trace:read", "eval:read",
              "remediation:propose", "remediation:approve", "remediation:read"},
}
PERMISSIONS["platform_admin"] = PERMISSIONS["admin"] | {"tenant:cross"}
ROLES = tuple(PERMISSIONS)


class AuthError(Exception):
    def __init__(self, status, code):
        super().__init__(code); self.status, self.code = status, code


@dataclass(frozen=True)
class Principal:
    tenant_id: str
    user_id: str
    role: str

    def can(self, permission):
        return permission in PERMISSIONS.get(self.role, set())

    def require(self, permission):
        if not self.can(permission):
            raise AuthError(403, f"role_{self.role}_lacks_{permission}")
        return self

    def public(self):
        return {"tenant_id": self.tenant_id, "user_id": self.user_id,
                "role": self.role, "permissions": sorted(PERMISSIONS.get(self.role, []))}


def _enterprise_keys():
    raw = os.getenv("ENTERPRISE_API_KEYS", "")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}  # misconfig must fail closed for those keys, not crash app


def auth_configured():
    return bool(_enterprise_keys() or os.getenv("APP_API_KEY") or os.getenv("APP_ADMIN_KEY"))


def dev_auth_allowed():
    return os.getenv("ALLOW_DEV_AUTH", "") == "1"


def auth_mode():
    if auth_configured():
        return "rbac-multi-tenant"
    return "disabled-dev-explicit" if dev_auth_allowed() else "fail-closed-unconfigured"


def resolve_principal(api_key="", tenant_header=""):
    """Return Principal or raise AuthError(401/403). Constant-time key compare."""
    if not auth_configured():
        if dev_auth_allowed():
            return Principal("default", "dev", "admin")
        raise AuthError(503, "auth_not_configured")  # fail closed, never open
    found = None
    for key, spec in _enterprise_keys().items():
        if api_key and secrets.compare_digest(api_key, key):
            role = spec.get("role", "")
            if role in PERMISSIONS and spec.get("tenant"):
                found = Principal(str(spec["tenant"]), str(spec.get("user", "unknown")), role)
            break
    if found is None:
        admin, user = os.getenv("APP_ADMIN_KEY", ""), os.getenv("APP_API_KEY", "")
        if admin and api_key and secrets.compare_digest(api_key, admin):
            found = Principal("default", "admin", "admin")
        elif user and api_key and secrets.compare_digest(api_key, user):
            found = Principal("default", "user", "agent")
    if found is None:
        raise AuthError(401, "invalid_or_missing_api_key")
    if tenant_header and tenant_header != found.tenant_id:
        if found.can("tenant:cross"):
            return Principal(tenant_header, found.user_id, found.role)
        raise AuthError(403, "tenant_mismatch")  # header can never widen access
    return found
