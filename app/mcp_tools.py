"""MCP tools stub. Production: MCP server (Streamable HTTP) exposing these
as tools; read-only by default, write tools need HITL approval token."""

ASSETS = {"LAP-101": {"device": "ThinkPad T14", "warranty": "2027-03", "last_patch": "2026-12-10"}}
USERS = {"priya@example.com": {"name": "Priya", "dept": "Finance", "manager": "R. Mehta"}}

def asset_lookup(asset_id):
    return ASSETS.get(asset_id, {"error": "asset_not_found"})

def user_lookup(email):
    return USERS.get(email.lower(), {"error": "user_not_found"})

def create_ticket(summary, approved=False):
    if not approved:
        return {"error": "hitl_approval_required"}
    return {"ticket_id": "INC-1001", "summary": summary}

TOOLS = {"asset_lookup": asset_lookup, "user_lookup": user_lookup, "create_ticket": create_ticket}
