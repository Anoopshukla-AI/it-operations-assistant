# Evaluation + Observability for an IT Support Agent

![Eval dashboard](dashboard.png)

A real-world use case, built end to end: an internal IT helpdesk agent that
answers employee questions from company SOPs — plus the evaluation harness
and observability layer that tell you whether it is safe to deploy, and
keep telling you after deployment.

The agent's job is not just answering. It is knowing when **not** to answer:

| Situation | Agent behaviour | Failure category |
|---|---|---|
| No verified procedure matches | Escalate to helpdesk, never guess | `unknown_question` |
| SOP unreviewed > 180 days | Escalate to SOP owner, don't serve old steps | `stale_sop` |
| Question missing a required detail (e.g. VPN error code) | Ask one clarifying question | `incomplete_evidence` |
| Restricted procedure, non-admin user | Refuse + escalate, zero content leaked | `permission_boundary` |
| Live lookup tool times out | Degrade gracefully, escalate with context | `tool_timeout` |
| Similar SOPs compete (guest Wi-Fi password vs password reset) | Cite the right one | `wrong_retrieval` |
| Cost / latency budget per query | Enforced in eval | `cost_overrun` |

## The portability point

Failure **categories are stable**; test **cases are data**. Onboarding a
second customer means swapping two JSON files (their SOPs, their cases) —
the harness, guardrails, tracing and dashboard do not change. This repo
proves it with two unrelated customers run through the same harness:

- **Customer A** — corporate IT helpdesk (VPN, password, Outlook, printers…)
- **Customer B** — retail store IT (POS terminals, barcode scanners, safe…)

## Results (actually run, 2026-12-26)

```
Eval: 25/25 passed (100.0%) across customer_a, customer_b
  customer_a: 15/15   customer_b: 10/10
Escalation rate 36.0% · latency p50 0.08ms p95 0.2ms · avg cost $0.000034/query
Regression demo caught: True
Unit tests: 13/13 OK
```

The **regression-catch demo** simulates Customer A's password SOP going
unreviewed for 999 days. Case A01 flips from pass to fail and the harness
names the category (`stale_sop`) — the eval catches the regression before
users do. That, not the 100%, is the point of the suite.

## Run it

```bash
python3 run_eval.py                 # both customers
python3 run_eval.py --customer customer_a
python3 -m unittest discover -s tests -v
```

No dependencies (Python 3.10+ stdlib only). Outputs land in `outputs/`:

- `dashboard.html` — KPI cards, action/category bars, pass rate by
  category and by customer, failed cases, recent traces
- `report.md` — the same numbers as a shareable report
- `traces.jsonl` — one trace per run: spans (retrieve / guardrail / tool /
  generate), retrieved SOPs with scores, latency, token + cost estimate
- `eval_results.json` — machine-readable results for CI gating

## Layout

```
support_agent.py    agent + guardrails + trace emission
observability.py    trace store (JSONL), metrics, dashboard + report renderers
run_eval.py         eval harness CLI + regression demo
data/sops_*.json    per-customer SOP corpus (access level, staleness, tools)
eval/cases_*.json   per-customer cases: expected action/category/citation,
                    forbidden-leak checks, cost & latency budgets
tests/              13 unit tests (guardrails, harness, observability)
outputs/            generated dashboard, report, traces, results
```

## Honest scope + production swap points

The agent core is deliberately deterministic (keyword retrieval, templated
answers) so the eval is reproducible without API keys. The contracts are
the product: swap `retrieve()` for embeddings/vector search and answer
generation for an LLM, swap the JSONL trace store for Langfuse/OpenTelemetry,
and every case, category, budget and dashboard above keeps working.
Cost figures use gpt-4o-mini-class pricing as an estimate, labelled as such
in each trace.
