# IT Operations Assistant

> Status: In progress

Live demo: https://anoopshukla-ai.github.io/it-operations-assistant/

## Stack

- n8n
- LangGraph
- MCP
- RAG
- HITL
- eval

## Results

- Eval: **8/8 passed**
- Tests: **11/11 passed**

## Implementation status

### Real

- **LangGraph** — real graph-based workflow orchestration for the ticket pipeline.
- **Hybrid RAG** — real hybrid retrieval over the knowledge base, with citations.
- **MCP** — real MCP integration for tool access.
- **Tracing** — real tracing of pipeline runs for observability and debugging.

### Stubbed (honest limitations)

- **Embeddings are stubbed** — a placeholder embedding implementation is used for now, not a production embedding model. Retrieval quality numbers should be read with that in mind.
- **Draft replies are stubbed** — the draft response is a stub/template, not a live LLM-generated draft yet. Human (HITL) review is required before anything is sent.

> Note: the linked live demo is a front-end simulation of the ticket flow (classify → citation → HITL). It does not run the LangGraph/RAG/MCP backend in the browser.
