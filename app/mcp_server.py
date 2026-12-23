"""Real MCP server (official mcp SDK, FastMCP) exposing IT-ops tools.

Run:
  python -m app.mcp_server                 # stdio (Claude Desktop / Cursor)
  MCP_TRANSPORT=streamable-http python -m app.mcp_server   # HTTP on :8001/mcp

Tools are read-only except create_ticket, which stays HITL-gated: it refuses
without approved=True, mirroring the agent's interrupt() approval.
Tool logic lives in app/mcp_tools.py so the agent and MCP server share it.
"""
import os
from .mcp_tools import asset_lookup, user_lookup, create_ticket
from .rag import retrieve

try:
    from mcp.server.fastmcp import FastMCP
except ImportError as e:  # mcp>=2 renamed FastMCP; requirements pins mcp<2
    raise SystemExit("Install MCP SDK: pip install 'mcp<2'") from e

mcp = FastMCP("it-operations-assistant", host="0.0.0.0", port=8001)

@mcp.tool()
def lookup_asset(asset_id: str) -> dict:
    """Look up an IT asset (device, warranty, last patch) by asset id, e.g. LAP-101."""
    return asset_lookup(asset_id)

@mcp.tool()
def lookup_user(email: str) -> dict:
    """Look up an employee (name, dept, manager) by work email."""
    return user_lookup(email)

@mcp.tool()
def search_sops(query: str, top_k: int = 2) -> list[dict]:
    """Hybrid BM25+vector search over approved IT SOPs. Returns cited chunks."""
    return [{k: r[k] for k in ("id", "title", "body", "score", "backend")}
            for r in retrieve(query, top_k=top_k)]

@mcp.tool()
def create_it_ticket(summary: str, approved: bool = False) -> dict:
    """Create an IT ticket. Write tool: requires human approval (approved=True)."""
    return create_ticket(summary, approved=approved)

if __name__ == "__main__":
    transport = os.getenv("MCP_TRANSPORT", "stdio")
    mcp.run(transport=transport)
