import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.agent import run_ticket
from app.guardrails import mask_pii
from app.mcp_tools import create_ticket

def test_password_cited():
    r = run_ticket("priya@example.com", "Password locked", "forgot password locked")
    assert r["status"] == "draft_ready" and "SOP-001" in r["citations"]

def test_access_hitl():
    r = run_ticket("priya@example.com", "Access", "grant admin access")
    assert r["status"] == "hitl_queue"

def test_pii_masked():
    assert "priya@example.com" not in mask_pii("mail priya@example.com 9876543210")

def test_write_tool_needs_approval():
    assert create_ticket("x")["error"] == "hitl_approval_required"
    assert create_ticket("x", approved=True)["ticket_id"]
