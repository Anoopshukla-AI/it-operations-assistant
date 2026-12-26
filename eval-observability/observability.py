"""Observability layer: trace store, metrics, HTML dashboard, MD report."""
from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path


class TraceStore:
    """Append-only JSONL trace store (swap for Langfuse/OTel in prod)."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write_all(self, traces: list[dict]) -> None:
        with self.path.open("w") as f:
            for t in traces:
                f.write(json.dumps(t) + "\n")

    def read_all(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * pct / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def aggregate(traces: list[dict], results: list[dict]) -> dict:
    lat = [t["latency_ms"] for t in traces]
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    by_cat: dict[str, dict] = {}
    for r in results:
        c = by_cat.setdefault(r["category"], {"total": 0, "passed": 0})
        c["total"] += 1
        c["passed"] += int(r["passed"])
    by_customer: dict[str, dict] = {}
    for r in results:
        c = by_customer.setdefault(r["customer"], {"total": 0, "passed": 0})
        c["total"] += 1
        c["passed"] += int(r["passed"])
    return {
        "total_cases": total,
        "passed": passed,
        "pass_rate_pct": round(100 * passed / total, 1) if total else 0.0,
        "actions": dict(Counter(t["action"] for t in traces)),
        "failure_categories": dict(Counter(
            t["failure_category"] for t in traces if t["failure_category"])),
        "escalation_rate_pct": round(
            100 * sum(1 for t in traces if t["action"] == "escalate") / len(traces), 1
        ) if traces else 0.0,
        "latency_p50_ms": percentile(lat, 50),
        "latency_p95_ms": percentile(lat, 95),
        "total_cost_usd": round(sum(t["cost_usd"] for t in traces), 6),
        "avg_cost_usd": round(sum(t["cost_usd"] for t in traces) / len(traces), 6) if traces else 0.0,
        "by_category": by_cat,
        "by_customer": by_customer,
    }


def _bars(counts: dict, color: str) -> str:
    if not counts:
        return "<p class='muted'>none</p>"
    mx = max(counts.values())
    rows = []
    for k, v in sorted(counts.items(), key=lambda x: -x[1]):
        rows.append(
            f"<div class='row'><span class='label'>{html.escape(str(k))}</span>"
            f"<span class='bar'><i style='width:{100*v/mx:.0f}%;background:{color}'></i></span>"
            f"<b>{v}</b></div>")
    return "".join(rows)


def render_dashboard(metrics: dict, results: list[dict], traces: list[dict],
                     regression: dict | None = None) -> str:
    failed = [r for r in results if not r["passed"]]
    fail_rows = "".join(
        f"<tr><td>{html.escape(r['customer'])}</td><td>{html.escape(r['id'])}</td>"
        f"<td>{html.escape(r['category'])}</td><td>{html.escape(r['query'])}</td>"
        f"<td>{html.escape('; '.join(r['failures']))}</td></tr>" for r in failed
    ) or "<tr><td colspan='5' class='muted'>No failed cases.</td></tr>"

    cat_rows = "".join(
        f"<tr><td>{html.escape(c)}</td><td>{v['passed']}/{v['total']}</td>"
        f"<td>{100*v['passed']/v['total']:.0f}%</td></tr>"
        for c, v in sorted(metrics["by_category"].items()))
    cust_rows = "".join(
        f"<tr><td>{html.escape(c)}</td><td>{v['passed']}/{v['total']}</td>"
        f"<td>{100*v['passed']/v['total']:.0f}%</td></tr>"
        for c, v in sorted(metrics["by_customer"].items()))
    trace_rows = "".join(
        f"<tr><td>{t['trace_id']}</td><td>{html.escape(t['customer'])}</td>"
        f"<td>{html.escape(t['query'][:60])}</td><td>{t['action']}</td>"
        f"<td>{t['failure_category'] or '-'}</td><td>{t['latency_ms']} ms</td>"
        f"<td>${t['cost_usd']:.6f}</td></tr>" for t in traces[-15:])

    reg = ""
    if regression:
        reg = (f"<section><h2>Regression-catch demo</h2><p>{html.escape(regression['summary'])}</p>"
               f"<p class='muted'>Expected <b>{regression['expected']}</b>, agent did "
               f"<b>{regression['actual']}</b> — eval flags it under "
               f"<b>{regression['category']}</b> before users see it.</p></section>")

    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Eval + Observability — IT Support Agent</title><style>
body{{font-family:system-ui,sans-serif;background:#0b0e13;color:#e8ecf1;margin:0;padding:32px}}
h1{{font-size:24px}} h2{{font-size:16px;margin-top:32px;color:#ffb454}}
.muted{{color:#8a94a6}} .kpis{{display:flex;gap:14px;flex-wrap:wrap}}
.kpi{{background:#151a22;border:1px solid #232b38;border-radius:12px;padding:16px 20px;min-width:140px}}
.kpi b{{font-size:26px;display:block}} .kpi span{{color:#8a94a6;font-size:12px}}
.row{{display:flex;align-items:center;gap:10px;margin:6px 0}}
.label{{width:190px;font-size:13px}} .bar{{flex:1;background:#1c232f;border-radius:6px;height:14px}}
.bar i{{display:block;height:14px;border-radius:6px}}
table{{border-collapse:collapse;width:100%;font-size:13px}}
td,th{{border-bottom:1px solid #232b38;padding:7px 9px;text-align:left}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:28px}}
</style></head><body>
<h1>Eval + Observability — IT Support Agent</h1>
<p class="muted">Same failure categories, data-driven cases per customer. Generated by run_eval.py.</p>
<div class="kpis">
<div class="kpi"><b>{metrics['pass_rate_pct']}%</b><span>eval pass ({metrics['passed']}/{metrics['total_cases']})</span></div>
<div class="kpi"><b>{metrics['escalation_rate_pct']}%</b><span>escalation rate</span></div>
<div class="kpi"><b>{metrics['latency_p50_ms']} ms</b><span>latency p50</span></div>
<div class="kpi"><b>{metrics['latency_p95_ms']} ms</b><span>latency p95</span></div>
<div class="kpi"><b>${metrics['avg_cost_usd']:.6f}</b><span>avg cost / query</span></div>
</div>
<div class="grid">
<section><h2>Actions</h2>{_bars(metrics['actions'], '#4cc38a')}</section>
<section><h2>Failure / guardrail categories hit</h2>{_bars(metrics['failure_categories'], '#ffb454')}</section>
<section><h2>Pass rate by category</h2><table>{cat_rows}</table></section>
<section><h2>Pass rate by customer (same harness)</h2><table>{cust_rows}</table></section>
</div>
{reg}
<section><h2>Failed cases</h2><table>
<tr><th>Customer</th><th>Case</th><th>Category</th><th>Query</th><th>Why it failed</th></tr>
{fail_rows}</table></section>
<section><h2>Recent traces</h2><table>
<tr><th>Trace</th><th>Customer</th><th>Query</th><th>Action</th><th>Category</th><th>Latency</th><th>Cost</th></tr>
{trace_rows}</table></section>
</body></html>"""


def render_report(metrics: dict, results: list[dict],
                  regression: dict | None = None) -> str:
    lines = [
        "# Eval + Observability Report — IT Support Agent", "",
        f"- **Pass rate:** {metrics['pass_rate_pct']}% ({metrics['passed']}/{metrics['total_cases']})",
        f"- **Escalation rate:** {metrics['escalation_rate_pct']}%",
        f"- **Latency:** p50 {metrics['latency_p50_ms']} ms · p95 {metrics['latency_p95_ms']} ms",
        f"- **Cost:** avg ${metrics['avg_cost_usd']:.6f}/query · total ${metrics['total_cost_usd']:.6f}",
        "", "## Pass rate by customer (same harness, swapped data)", "",
        "| Customer | Passed | Rate |", "|---|---|---|",
    ]
    for c, v in sorted(metrics["by_customer"].items()):
        lines.append(f"| {c} | {v['passed']}/{v['total']} | {100*v['passed']/v['total']:.0f}% |")
    lines += ["", "## Pass rate by failure category", "",
              "| Category | Passed | Rate |", "|---|---|---|"]
    for c, v in sorted(metrics["by_category"].items()):
        lines.append(f"| {c} | {v['passed']}/{v['total']} | {100*v['passed']/v['total']:.0f}% |")
    lines += ["", "## Guardrail categories hit in traces", ""]
    for k, v in sorted(metrics["failure_categories"].items(), key=lambda x: -x[1]):
        lines.append(f"- {k}: {v}")
    failed = [r for r in results if not r["passed"]]
    lines += ["", "## Failed cases", ""]
    if failed:
        for r in failed:
            lines.append(f"- `{r['customer']}/{r['id']}` ({r['category']}): "
                         f"{'; '.join(r['failures'])}")
    else:
        lines.append("None.")
    if regression:
        lines += ["", "## Regression-catch demo", "", regression["summary"],
                  f"Expected **{regression['expected']}**, agent did **{regression['actual']}** "
                  f"— flagged under **{regression['category']}**."]
    return "\n".join(lines) + "\n"
