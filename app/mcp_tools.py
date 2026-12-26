"""MCP tool logic with a real ITSM adapter path + honest stub labelling.

Live mode (set both): ITSM_BASE_URL + ITSM_TOKEN
  GET  {ITSM_BASE_URL}/users/{email}    -> employee record
  GET  {ITSM_BASE_URL}/assets/{id}      -> asset record
  POST {ITSM_BASE_URL}/tickets {summary} -> {"ticket_id": ...}
Responses are returned with verified=True, source="itsm".

Without ITSM config: sample directory/asset data, always labelled
verified=False, source="sample_stub" — never presented as measured fact.
create_ticket then persists a unique ticket to the local SQLite store
(mode="local_store", verified=False), never a fixed INC-1001.

Write gate (fail closed): approved=True alone is self-asserted and NOT
enough. MCP_APPROVAL_TOKEN must be configured server-side and matched;
if it is unset the write is refused (approval_not_configured) unless
ALLOW_DEV_AUTH=1 for local demo only.
"""
import os, secrets, uuid
from urllib.parse import quote

ASSETS = {"LAP-101": {"device": "ThinkPad T14", "warranty": "2027-03", "last_patch": "2026-12-10"}}
USERS = {"priya@example.com": {"name": "Priya", "dept": "Finance", "manager": "R. Mehta"}}


def _itsm():
    base, token = os.getenv("ITSM_BASE_URL", "").rstrip("/"), os.getenv("ITSM_TOKEN", "")
    return (base, token) if base and token else (None, None)


def _itsm_get(path):
    base, token = _itsm()
    import httpx
    r = httpx.get(base + path, headers={"Authorization": f"Bearer {token}"}, timeout=10)
    r.raise_for_status()
    return r.json()


def asset_lookup(asset_id):
    if _itsm()[0]:
        try:
            return {**_itsm_get(f"/assets/{quote(str(asset_id), safe='')}"),
                    "verified": True, "source": "itsm"}
        except Exception as e:
            return {"error": "itsm_lookup_failed", "detail": type(e).__name__, "verified": False}
    rec = ASSETS.get(asset_id)
    if not rec:
        return {"error": "asset_not_found", "verified": False, "source": "sample_stub"}
    return {**rec, "verified": False, "source": "sample_stub"}


def user_lookup(email):
    if _itsm()[0]:
        try:
            return {**_itsm_get(f"/users/{quote(str(email).lower(), safe='@.')}"),
                    "verified": True, "source": "itsm"}
        except Exception as e:
            return {"error": "itsm_lookup_failed", "detail": type(e).__name__, "verified": False}
    rec = USERS.get(str(email).lower())
    if not rec:
        return {"error": "user_not_found", "verified": False, "source": "sample_stub"}
    return {**rec, "verified": False, "source": "sample_stub"}


def create_ticket(summary, approved=False, approval_token=""):
    if not approved:
        return {"error": "hitl_approval_required"}
    token = os.getenv("MCP_APPROVAL_TOKEN", "")
    if not token:
        if os.getenv("ALLOW_DEV_AUTH", "") != "1":
            return {"error": "approval_not_configured"}  # fail closed
    elif not secrets.compare_digest(approval_token or "", token):
        return {"error": "approval_token_required"}
    base, itsm_token = _itsm()
    if base:
        try:
            import httpx
            r = httpx.post(base + "/tickets", json={"summary": summary},
                           headers={"Authorization": f"Bearer {itsm_token}"}, timeout=10)
            r.raise_for_status()
            data = r.json()
            return {"ticket_id": data.get("ticket_id") or data.get("id"),
                    "summary": summary, "verified": True, "source": "itsm"}
        except Exception as e:
            return {"error": "itsm_create_failed", "detail": type(e).__name__, "verified": False}
    # Local durable store: unique id, persisted, honestly not an external ITSM.
    ticket_id = "INC-" + uuid.uuid4().hex[:8].upper()
    try:
        from . import store
        store.save_ticket("", summary, summary,
                          {"trace_id": ticket_id, "category": "other",
                           "status": "created_via_mcp", "citations": [],
                           "confidence": None, "draft": "", "draft_source": "mcp",
                           "reasons": []},
                          tenant_id=os.getenv("MCP_TENANT_ID", "default"),
                          requester="mcp")
    except Exception as e:
        return {"error": "local_store_failed", "detail": type(e).__name__, "verified": False}
    return {"ticket_id": ticket_id, "summary": summary,
            "verified": False, "source": "local_store"}


TOOLS = {"asset_lookup": asset_lookup, "user_lookup": user_lookup, "create_ticket": create_ticket}
