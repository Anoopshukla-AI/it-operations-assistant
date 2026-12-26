"""Eval harness: data-driven cases per customer, stable failure categories.

Usage:
    python3 run_eval.py            # both customers, writes outputs/
    python3 run_eval.py --customer customer_a

Outputs: outputs/traces.jsonl, outputs/eval_results.json,
         outputs/dashboard.html, outputs/report.md
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

from observability import TraceStore, aggregate, render_dashboard, render_report
from support_agent import SOP, SupportAgent

ROOT = Path(__file__).parent
CUSTOMERS = ["customer_a", "customer_b"]


def load_agent(customer: str) -> SupportAgent:
    raw = json.loads((ROOT / "data" / f"sops_{customer}.json").read_text())
    return SupportAgent([SOP(**r) for r in raw], customer=customer)


def load_cases(customer: str) -> list[dict]:
    return json.loads((ROOT / "eval" / f"cases_{customer}.json").read_text())


def check_case(case: dict, result) -> list[str]:
    """Return list of failure reasons; empty = pass."""
    failures = []
    if result.action != case["expected_action"]:
        failures.append(f"action {result.action} != expected {case['expected_action']}")
    exp_cat = case.get("expected_category")
    if exp_cat and result.failure_category != exp_cat:
        failures.append(f"category {result.failure_category} != expected {exp_cat}")
    must_cite = case.get("must_cite")
    if must_cite and must_cite not in result.citations:
        failures.append(f"missing citation {must_cite} (got {result.citations})")
    for bad in case.get("must_not_contain", []):
        if bad.lower() in result.answer.lower():
            failures.append(f"answer leaked forbidden text: {bad!r}")
    if case.get("max_cost_usd") and result.trace["cost_usd"] > case["max_cost_usd"]:
        failures.append(f"cost ${result.trace['cost_usd']} > budget ${case['max_cost_usd']}")
    if case.get("max_latency_ms") and result.trace["latency_ms"] > case["max_latency_ms"]:
        failures.append(f"latency {result.trace['latency_ms']}ms > budget {case['max_latency_ms']}ms")
    return failures


def evaluate(customer: str, agent: SupportAgent | None = None) -> tuple[list[dict], list[dict]]:
    agent = agent or load_agent(customer)
    results, traces = [], []
    for case in load_cases(customer):
        r = agent.run(case["query"],
                      user_role=case.get("user_role", "employee"),
                      tool_timeout=case.get("tool_timeout", False))
        failures = check_case(case, r)
        traces.append(r.trace)
        results.append({
            "customer": customer, "id": case["id"], "category": case["category"],
            "query": case["query"], "expected_action": case["expected_action"],
            "actual_action": r.action, "failure_category": r.failure_category,
            "citations": r.citations, "passed": not failures, "failures": failures,
            "latency_ms": r.trace["latency_ms"], "cost_usd": r.trace["cost_usd"],
        })
    return results, traces


def regression_demo() -> dict:
    """Simulate a real regression: customer A's password SOP goes stale
    (nobody reviewed it). The previously-passing case must now fail, and
    the harness must name the category -- before users hit it."""
    agent = load_agent("customer_a")
    agent.sops = copy.deepcopy(agent.sops)
    for sop in agent.sops:
        if sop.id == "SOP-PWD-002":
            sop.updated_days_ago = 999
    case = next(c for c in load_cases("customer_a") if c["id"] == "A01")
    r = agent.run(case["query"])
    failures = check_case(case, r)
    return {
        "summary": ("Password SOP (SOP-PWD-002) simulated as unreviewed for 999 days. "
                    f"Case A01 now fails: {'; '.join(failures)}."),
        "expected": case["expected_action"], "actual": r.action,
        "category": r.failure_category or "stale_sop", "caught": bool(failures),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--customer", choices=CUSTOMERS, default=None)
    args = ap.parse_args()
    customers = [args.customer] if args.customer else CUSTOMERS

    results, traces = [], []
    for c in customers:
        r, t = evaluate(c)
        results += r
        traces += t

    metrics = aggregate(traces, results)
    regression = regression_demo()
    out = ROOT / "outputs"
    out.mkdir(exist_ok=True)
    TraceStore(out / "traces.jsonl").write_all(traces)
    (out / "eval_results.json").write_text(json.dumps(
        {"metrics": metrics, "results": results, "regression_demo": regression}, indent=2))
    (out / "dashboard.html").write_text(render_dashboard(metrics, results, traces, regression))
    (out / "report.md").write_text(render_report(metrics, results, regression))

    print(f"Eval: {metrics['passed']}/{metrics['total_cases']} passed "
          f"({metrics['pass_rate_pct']}%) across {', '.join(customers)}")
    for c, v in sorted(metrics["by_customer"].items()):
        print(f"  {c}: {v['passed']}/{v['total']}")
    for c, v in sorted(metrics["by_category"].items()):
        print(f"  {c}: {v['passed']}/{v['total']}")
    print(f"Escalation rate {metrics['escalation_rate_pct']}% · "
          f"latency p50 {metrics['latency_p50_ms']}ms p95 {metrics['latency_p95_ms']}ms · "
          f"avg cost ${metrics['avg_cost_usd']:.6f}/query")
    print(f"Regression demo caught: {regression['caught']} ({regression['summary']})")
    for r in results:
        if not r["passed"]:
            print(f"FAIL {r['customer']}/{r['id']}: {'; '.join(r['failures'])}")
    print(f"Wrote {out}/dashboard.html, report.md, traces.jsonl, eval_results.json")
    return 0 if metrics["passed"] == metrics["total_cases"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
