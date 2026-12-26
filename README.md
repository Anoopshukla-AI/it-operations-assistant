# IT Operations Assistant

**Status: In progress** — portfolio project, no fake metrics. Built to show production patterns, not a demo chatbot.
Live demo: https://anoopshukla-ai.github.io/it-operations-assistant/

## Real problem
IT helpdesks drown in repetitive tickets: password resets, VPN failures, access requests, "laptop slow hai". Engineers spend hours on L1 work, real incidents wait, and answers differ by who replies. A plain LLM chatbot is dangerous here — it can hallucinate a fix, leak another team's SOP, or approve access it should never approve.

## What this does
Ticket in → classify → search approved SOPs (hybrid RAG with citations) → check asset/user via MCP tools → draft resolution → **human approval for risky actions (LangGraph interrupt)** → reply + audit log. Low confidence or sensitive request = escalate, never guess.

```
Ticket (n8n webhook / form / email)
  → validate + dedupe (n8n, JS Code node)
  → LangGraph StateGraph: classify → retrieve SOP → draft → guardrails
  → conditional edge: HITL interrupt()  |  finalize
  → resume with Command(resume={approved}) → approved reply / rejected
  → tracing span per node + eval gate on golden cases
```

## Stack — real vs stub (honest table)
| Skill | Where | Real or stub |
|---|---|---|
| LangGraph agent | `app/agent.py` — StateGraph, TypedDict state, conditional edges, SqliteSaver checkpointer when `langgraph-checkpoint-sqlite` installed, else MemorySaver + durable SQLite pending-approval store, `interrupt()` HITL + `Command(resume)` | **Real** (langgraph 1.x). HITL approval survives restart via `pending_approvals`. Fallback sequential runner if not installed |
| MCP server | `app/mcp_server.py` — official `mcp` SDK FastMCP, stdio + streamable-http, 4 tools | **Real server**; ITSM adapter live when `ITSM_BASE_URL`+`ITSM_TOKEN` set, else sample data labelled `verified: false` and tickets persist locally with unique ids |
| Advanced RAG | `app/rag.py` — BM25 (rank-bm25) + vector cosine, RRF fusion, title rerank, citations | **Real hybrid logic**; embeddings are **real semantic** bge-small-en-v1.5 via fastembed ONNX (384-dim, local, no key); Gemini/OpenAI embedding APIs supported via env; hashing only as labelled fallback. Which provider is actually active: `GET /health` → `embeddings.provider` (or `app.embeddings.provider_info()`); force with `EMBED_PROVIDER` |
| pgvector | `db/schema.sql` (HNSW + tsvector), `app/pgvector_store.py` (RRF in SQL), compose `pgvector/pgvector:pg16` | **Real code + schema**, auto-used when `DATABASE_URL` set; not load-tested (no Docker on dev box) |
| Tracing | `app/tracing.py` — JSONL spans per node, `/traces` endpoint | **Real local tracing**; Langfuse/LangSmith export is a swap point, not wired |
| Evaluation | `eval/` — 16 golden cases (`eval/cases.jsonl`), `results.json` + `dashboard.html`, citation accuracy + HITL precision | **Real**, exit-1 gate for CI. `results.json` is a recorded run (check its `run_at` + `engine`), not a live result — rerun to refresh |
| FastAPI | `app/main.py` — `/health`, `/ticket`, `/approve/{trace_id}` (resumes graph), `/traces`, `/eval/summary` | **Real** |
| n8n + JavaScript | `n8n/it-ticket-intake.json` — webhook, JS validation/dedupe | Importable workflow; needs your n8n + Gmail credential |
| LLM drafting | `draft_node` in `app/agent.py` | **Real LLM when key set** (`app/llm.py`: Gemini `GEMINI_API_KEY` or OpenAI `OPENAI_API_KEY`, SOP-grounded prompt + citation guard); no key/error/ungrounded = SOP template fallback, `draft_source` reported |
| Guardrails / HITL | `app/guardrails.py` — sensitive/injection/low-confidence gate, PII mask | Real rules; keyword-based, not an ML classifier |
| Docker | `Dockerfile`, `docker-compose.yml` (api + mcp + pgvector db) | Compose ready; verify on a Docker host |

## Quickstart
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload     # http://localhost:8000/health
.venv/bin/python eval/run_eval.py            # 16 golden cases + dashboard (rewrites results.json)
.venv/bin/python -m pytest tests/ -q         # unit tests
.venv/bin/python -m app.mcp_server           # MCP over stdio
MCP_TRANSPORT=streamable-http .venv/bin/python -m app.mcp_server  # :8001/mcp
docker compose up                            # api + mcp + pgvector (DATABASE_URL wired)
```
No API key needed: retrieval and drafting are deterministic so eval is reproducible.

## Demo vs production (read this before judging either)
- **Public GitHub Pages page** (`index.html`): static UI only. With no backend
  reachable it falls back to a clearly-labelled in-page simulation — no real
  ticket is created and no data is sent anywhere. That simulation proves
  nothing about the backend.
- **Backend in this repo** (`app/`, FastAPI + LangGraph): the real system.
  The same `index.html` calls it (`/ticket`, `/approve/{id}`, `/tickets`)
  when you set the API base URL + keys on the page (see Real app mode).
  GitHub Pages does **not** host this API — deploy it separately
  (Render/Railway/VPS) and set `CORS_ORIGINS` to the Pages origin.
- So: a working backend in GitHub does not mean the public demo is
  connected to it, and the public demo working does not prove the backend.
  Verify the backend directly: `GET /health` (reports auth mode, embedding
  provider, LLM provider), then `POST /ticket` with your API key.
- `eval/dashboard.html` — recorded eval run: pass rate, citation accuracy,
  HITL precision, latency, per-case table. Check the run date on it;
  `python eval/run_eval.py` regenerates it (16 cases, exit-1 on failure).

## Roadmap
- Week 1: intake + dedupe + SOP RAG + citations ✅
- Week 2: real LangGraph checkpointing + interrupt HITL ✅ · MCP server ✅
- Week 3: pgvector hybrid search ✅ code · real embedding model ✅ (fastembed bge-small; title-boost rerank, no cross-encoder yet) · Langfuse export
- Week 4: eval gate in CI, PostgresSaver checkpointer, demo video, LinkedIn teardown post

## Design rules
AI handles ambiguity. Rules handle business decisions. Workflows execute approved actions. Humans handle exceptions.


## Real app mode
```bash
pip install -r requirements.txt
export APP_API_KEY=... APP_ADMIN_KEY=...   # auth (unset = dev-open, do not deploy)
export GEMINI_API_KEY=...                  # optional: real LLM drafts
uvicorn app.main:app --port 8000
```
Open `index.html`, set API base URL + keys — UI calls `/ticket`, `/approve/{id}`
(admin key), `/tickets`; tickets persist in SQLite (`data/app.db`, `DB_PATH`).
`/health` reports embeddings provider, LLM provider, auth mode, stored count.
GitHub Pages serves only the static UI; the API must run on a host (Render/Railway/VPS)
with `CORS_ORIGINS` set to the Pages origin.

## Production integrations — verified vs not
Code exists for all of these; **none has been verified against a real
customer tenant**, because no such tenant/credentials were available.
Treat each as "adapter ready, live verification pending":

| Integration | Env to enable | Verified? |
|---|---|---|
| ITSM employee/asset/ticket (`app/mcp_tools.py`) | `ITSM_BASE_URL` + `ITSM_TOKEN` | No — without them, labelled sample data (`verified: false`) |
| Endpoint actions Intune/Jamf/generic (`app/endpoint.py`) | `ENDPOINT_PROVIDER` + `ENDPOINT_BASE_URL` + `ENDPOINT_TOKEN` | No — without them, labelled dry-run stub |
| Auth / RBAC (`app/enterprise.py`) | `ENTERPRISE_API_KEYS` or `APP_API_KEY`/`APP_ADMIN_KEY` | Locally tested (fail-closed, tenant isolation); OIDC/SSO not implemented |
| Postgres + pgvector (`app/pgvector_store.py`) | `DATABASE_URL` | Code + schema only; not load-tested (no Docker on dev box) |
| LLM drafting (`app/llm.py`) | `GEMINI_API_KEY` or `OPENAI_API_KEY` | Fallback template tested; live-model quality not benchmarked |
| n8n intake (`n8n/it-ticket-intake.json`) | your n8n + Gmail credential | Importable; not run against a live mailbox |

## Production checklist (IT dept deploy)
- Set `APP_API_KEY` + `APP_ADMIN_KEY` (or `ENTERPRISE_API_KEYS`). **Auth fails closed**: no keys = 503 `auth_not_configured`; `ALLOW_DEV_AUTH=1` is local-demo only. docker-compose refuses to start without the auth/token vars.
- Set `MCP_APPROVAL_TOKEN` (required: unset = MCP `create_ticket` refused, `approved=True` alone never suffices); MCP HTTP binds `127.0.0.1` unless `MCP_HOST` set — put it behind your gateway, never raw internet.
- Set `ITSM_BASE_URL` + `ITSM_TOKEN` for real employee/asset/ticket systems; without them MCP lookups are labelled sample data (`verified: false`).
- Confidence is calibrated from measured vector/BM25 relevance (hard cap 0.90, bare gate-pass stays <0.6 → human review), never from the RRF rank score.
- Set `CORS_ORIGINS` to your frontend origin only. Unset = no cross-origin access (fail-safe default, not `*`).
- Swap stubs before trusting output: directory/asset/network checks in `app/investigate.py` are labelled `verified: false`; wire AD/Intune/gateway APIs there.
- Scale path: PostgresSaver checkpointer + pgvector (`DATABASE_URL`), ticket store SQLite WAL is single-node only.
- Reliability: tool/LLM calls retry once with timeout; agent failure escalates to human queue with ticket intact, never drops it.

## Enterprise mode (multi-tenant · RBAC · tracing · analytics · remediation)
```bash
export ENTERPRISE_API_KEYS='{"<key>":{"tenant":"acme","user":"agent@acme.com","role":"agent"},
 "<key2>":{"tenant":"acme","user":"lead@acme.com","role":"approver"}}'
uvicorn app.main:app --port 8000
```
- Roles: `requester` (own tickets), `viewer` (read+analytics), `agent`
  (create/propose), `approver` (approve tickets/remediations), `admin`,
  `platform_admin` (only role that may cross tenants via `X-Tenant-Id`).
  A principal is bound to one tenant; the header can never widen access.
  Legacy `APP_API_KEY`/`APP_ADMIN_KEY` map to default-tenant agent/admin.
- Tenant isolation is enforced in the store layer (`tenant_id` on every
  row/query): cross-tenant ticket/trace/remediation reads return 404.
- Endpoints: `GET /me`, `GET /analytics` (status/category mix, HITL rate,
  citation rate, avg confidence, remediation outcomes, agent p95 — computed
  from that tenant's stored data only), `GET /traces/{id}` (tenant-scoped
  span tree), `GET /audit`, `POST/GET /remediations`,
  `POST /remediations/{id}/decide`.
- Approval-controlled remediation: agent proposes an allowlisted endpoint
  action → a *different* approver decides (separation of duties) → adapter
  executes → audit log. Idempotency keys make proposal replay safe; the
  decision is claimed atomically so double-approval cannot double-execute.
- Endpoint integration (`app/endpoint.py`): set `ENDPOINT_PROVIDER`
  (intune|jamf|generic), `ENDPOINT_BASE_URL`, `ENDPOINT_TOKEN` to execute
  live via your integration gateway. **Without them it is a labelled
  dry-run stub** (`verified: false`) — it never claims a device action
  happened. No real Intune/Jamf tenant was available to test against.
- Regression gates: `python eval/run_eval.py` (16 golden cases) and
  `python eval/run_enterprise_eval.py` (8 isolation/RBAC/SoD checks),
  both exit-1 on failure for CI.
- Honest limits: API-key auth (swap OIDC/SSO at `app/enterprise.py`
  resolve_principal), SQLite single-node (Postgres scale path), tracing is
  local JSONL with tenant tags (Langfuse/OTel export is a swap point).
