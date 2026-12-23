import os, sys
os.environ["APP_API_KEY"]="test-user-key"; os.environ["APP_ADMIN_KEY"]="test-admin-key"
os.environ["DB_PATH"]="/tmp/itops-test.db"
sys.path.insert(0,".")
from fastapi.testclient import TestClient
from app.main import app
from app.embeddings import embed, cosine, provider_info
from app.llm import draft_reply
c=TestClient(app)
def test_embeddings_semantic():
    info=provider_info(); assert info["dim"]==384
    if info["semantic"]:
        assert cosine(embed("vpn gateway error"),embed("remote connection fails")) > \
               cosine(embed("vpn gateway error"),embed("forgot my password"))
def test_llm_template_fallback():
    sop={"id":"SOP-002","title":"VPN","body":"Restart client."}
    d,src=draft_reply("Priya","VPN","gateway error",sop)
    assert "SOP-002" in d and src.startswith("template")
def test_auth_and_persistence():
    assert c.post("/ticket",json={"email":"a@b.com","subject":"VPN","message":"vpn gateway"}).status_code==401
    h={"X-API-Key":"test-user-key"}
    r=c.post("/ticket",headers=h,json={"email":"a@b.com","subject":"Access","message":"grant admin access"})
    assert r.status_code==200 and r.json()["status"]=="hitl_queue"
    tid=r.json()["trace_id"]
    assert c.post(f"/approve/{tid}",headers=h,json={"approved":True}).status_code==403
    r2=c.post(f"/approve/{tid}",headers={"X-API-Key":"test-admin-key"},json={"approved":True})
    assert r2.json()["status"]=="approved_and_sent"
    tickets=c.get("/tickets",headers=h).json()["tickets"]
    assert any(t["trace_id"]==tid and t["status"]=="approved_and_sent" for t in tickets)
    health=c.get("/health").json()
    assert health["auth"]=="api-key" and health["embeddings"]["dim"]==384
