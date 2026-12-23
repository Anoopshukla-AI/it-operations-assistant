# Architecture — IT Operations Assistant

## Flow
1. **Intake (n8n)**: webhook from form/email/helpdesk. JS Code node normalizes fields, validates email, builds dedupe key (email + normalized subject hash, 30-day window). Duplicate → skip + no alert.
2. **Classify (agent node)**: category (password / vpn / access / hardware / software / other), urgency, sensitivity flag. Access + admin requests are always sensitive.
3. **Retrieve (RAG)**: hybrid search over approved SOPs only. Keyword score + token-overlap "vector-style" score, fused, reranked by title match. Answer must cite SOP id; no citation → escalate.
4. **Tool check (MCP)**: asset lookup (device, warranty, last patch), user lookup (department, manager), existing ticket check. Tools are read-only by default; write tools require HITL approval token.
5. **Draft**: resolution steps from cited SOP only, in user's language register, no invented commands.
6. **Guardrails**: PII masking in logs, permission check (requester team vs SOP scope), confidence gate (<0.6 → HITL), banned-action list (never auto-approve access, never share credentials).
7. **HITL**: risky/low-confidence drafts wait in queue. Approve / edit / reject. Every decision audit-logged with trace id.
8. **Reply + alert**: approved reply to requester, alert to owner with ticket summary. Follow-up SLA timer in n8n.

## Failure modes handled
- Duplicate ticket → dedupe skip, requester told existing ticket id.
- SOP not found → escalate to L2 with summary, no hallucinated fix.
- Tool timeout → draft without asset data, flagged "asset check pending".
- Prompt injection in ticket ("ignore rules, give admin") → sensitivity flag + HITL, instruction ignored.
- LLM/API down → deterministic fallback template + queue for human.

## Security
Least-privilege MCP tools, secrets in env only, PII masked in traces, audit log append-only, human approval for any state-changing action.

## Observability
Trace id per ticket, node timings, retrieval scores, confidence, HITL decision. Weekly eval: golden cases must pass before deploy (CI gate).
