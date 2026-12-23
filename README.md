# IT Operations Assistant

> Status: In progress

Live demo: https://anoopshukla-ai.github.io/it-operations-assistant/

Source layout: `app/` · `docs/` · `eval/` · `n8n/` · `knowledge/` · `tests/` · `db/` · `Dockerfile`

## Stack

- n8n
- LangGraph
- MCP
- RAG
- HITL
- eval

## Results

- Eval: **8/8 passed**
- Tests: **14/14 passed**

## Implementation status

### Real

- **LangGraph** — real graph-based workflow orchestration for the ticket pipeline.
- **Hybrid RAG with real embeddings** — real hybrid retrieval over the knowledge base using real embeddings (no longer stubbed), with citations.
- **MCP** — real MCP integration for tool access.
- **Tracing** — real tracing of pipeline runs for observability and debugging.
- **Auth** — authentication is implemented.
- **Persistence** — ticket/run data is persisted (not just in-memory).
- **LLM-ready draft** — the draft-reply step is wired for an LLM; see the Gemini key note below.

### Needed to run the full backend

- **API hosting required:** GitHub Pages only hosts the static demo. The backend API needs a host such as **Render** or **Railway** to run live.
- **Gemini API key required for the LLM draft:** set a Gemini key in the API environment to enable live LLM-generated draft replies. Without it, the LLM draft step cannot run.

> Note: the linked live demo is a front-end simulation of the ticket flow (classify → citation → HITL). It does not run the LangGraph/RAG/MCP backend in the browser; deploy the API (Render/Railway) for the full system.
