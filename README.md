# IT Operations Assistant

> Status: In progress

An IT helpdesk assistant that classifies support tickets, retrieves cited answers from a knowledge base with hybrid RAG, drafts replies for human-in-the-loop (HITL) review, and is measured with a dedicated evaluation + observability harness.

**Live demo:** https://anoopshukla-ai.github.io/it-operations-assistant/

**Source layout:** `app/` · `docs/` · `eval-observability/` · `eval/` · `n8n/` · `knowledge/` · `tests/` · `db/` · `Dockerfile`

## Evaluation + Observability

The eval harness lives in [`eval-observability/`](eval-observability/) — see its [README](eval-observability/README.md) for the full write-up. It tests not just whether the agent answers, but whether it knows when **not** to answer: escalating when no verified procedure matches, refusing restricted procedures for non-admin users, flagging stale SOPs, asking one clarifying question when evidence is incomplete, and degrading gracefully on tool timeouts.

![Eval + Observability dashboard](eval-observability/dashboard.png)

### Results (actually run, 2026-12-26)

| Suite | Result |
| --- | --- |
| Eval + observability (`eval-observability/`) | **25/25 passed (100%)** — customer_a 15/15, customer_b 10/10 |
| Main eval (`eval/`) | **8/8 passed** |
| Tests (`tests/`) | **14/14 passed** |

Failure categories are stable and cases are data: onboarding a second customer means swapping two JSON files (their SOPs, their cases) while the harness stays the same. A regression-catch demo simulates an SOP going unreviewed for 999 days — the case flips from pass to fail (`stale_sop`), so the eval catches the regression before users do.

### Run it

```bash
cd eval-observability
python3 run_eval.py                          # both customers
python3 run_eval.py --customer customer_a    # one customer
```

No dependencies (Python 3.10+ standard library only). Outputs land in `outputs/`: `dashboard.html` (KPI cards, pass rate by category and customer, failed cases, recent traces), `report.md`, `traces.jsonl` (one trace per run, with retrieve / guardrail / tool / generate spans), and `eval_results.json` for CI gating.

## Stack

- n8n
- LangGraph
- MCP
- RAG (hybrid, with real embeddings)
- HITL (human-in-the-loop review)
- Eval + observability (traces, dashboard, failure categories)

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
