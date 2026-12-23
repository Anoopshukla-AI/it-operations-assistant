"""API-key auth. Set APP_API_KEY (user) and/or APP_ADMIN_KEY (approve/admin).
No keys set = dev mode open (health reports auth: disabled-dev) — never deploy so.
Header: X-API-Key. Constant-time compare."""
import os, secrets
from fastapi import Header, HTTPException
def _keys():
    return os.getenv("APP_API_KEY",""), os.getenv("APP_ADMIN_KEY","")
def auth_mode():
    u,a=_keys(); return "api-key" if (u or a) else "disabled-dev"
async def require_user(x_api_key: str = Header(default="")):
    user,admin=_keys()
    if not (user or admin): return "dev"
    if (user and secrets.compare_digest(x_api_key,user)) or \
       (admin and secrets.compare_digest(x_api_key,admin)): return "user"
    raise HTTPException(401,"invalid or missing X-API-Key")
async def require_admin(x_api_key: str = Header(default="")):
    user,admin=_keys()
    if not (user or admin): return "dev"
    if admin and secrets.compare_digest(x_api_key,admin): return "admin"
    if user and secrets.compare_digest(x_api_key,user):
        raise HTTPException(403,"admin key required for approval")
    raise HTTPException(401,"invalid or missing X-API-Key")
