"""Renders the dashboard as a single self-contained HTML file. <details>/
<summary> for the expandable per-project sections (no JS needed for that);
Chart.js (from a CDN) for the one real chart — aggregated spend by service.
"""

import json
from datetime import datetime, timezone
from html import escape

# Change both together: the hash is the file's at that exact URL (cdnjs publishes it,
# api.cdnjs.com/libraries/Chart.js/<version>?fields=sri), and a mismatch blocks the chart.
CHART_JS_CDN = "https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.5.1/chart.umd.min.js"
CHART_JS_SRI = "sha512-WoViKhKD4qI2WruSZqv9+kvM4WfFhUMQCLN4QlDTt5aU56fLQy2gYoxWIqlEnXqJy/+Ac5q/hk1oWfqnMDhwMA=="


def _h(value) -> str:
    """Every string from AWS (service names, ARNs, tags, project names) goes through
    here: a tag is free text, and this page carries its access key in the URL."""
    return escape(str(value), quote=True)


def _js(value) -> str:
    """Data for the inline script: JSON with <, > and & as \\u escapes, so no string
    can close the script tag or open a comment that changes how it is parsed."""
    return (json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))


def _money(amount: float) -> str:
    return f"${amount:,.2f}"


def _aggregate_services(per_project: list[dict], top_n: int = 8) -> list[dict]:
    totals: dict[str, float] = {}
    for project in per_project:
        for s in project["services"]:
            totals[s["service"]] = totals.get(s["service"], 0.0) + s["amount"]
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    return [{"service": name, "amount": amount} for name, amount in ranked[:top_n]]


def _project_section(project: dict, resources_by_project: dict[str, list[dict]]) -> str:
    name = project["project"]
    resources = resources_by_project.get(name, [])
    services_rows = "".join(
        f"<tr><td>{_h(s['service'])}</td><td class='amount'>{_money(s['amount'])}</td></tr>" for s in project["services"]
    ) or "<tr><td colspan='2' class='muted'>No cost this month</td></tr>"

    resource_rows = "".join(
        f"<tr><td>{_h(r['type'])}</td><td class='mono'>{_h(r['arn'])}</td>"
        f"<td>{_h(r['tags'].get('Environment', ''))}</td></tr>"
        for r in resources
    ) or "<tr><td colspan='3' class='muted'>No tagged resource found</td></tr>"

    return f"""
    <details class="project">
      <summary>
        <span class="chev">&#9656;</span>
        <span class="project-name">{_h(name)}</span>
        <span class="project-meta">{len(resources)} resources</span>
        <span class="project-cost">{_money(project['mtd_total'])}</span>
      </summary>
      <div class="project-body">
        <h4>Cost by service (current month)</h4>
        <table>{services_rows}</table>
        <h4>Resources ({len(resources)})</h4>
        <table>{resource_rows}</table>
      </div>
    </details>
    """


def render_dashboard(cost_summary: dict, resources_by_project: dict[str, list[dict]]) -> str:
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    projects_html = "".join(_project_section(p, resources_by_project) for p in cost_summary["per_project"])
    total_resources = sum(len(r) for r in resources_by_project.values())
    active_projects = sum(1 for p in cost_summary["per_project"] if p["mtd_total"] > 0)

    top_services = _aggregate_services(cost_summary["per_project"])
    chart_labels = [s["service"] for s in top_services]
    chart_values = [round(s["amount"], 4) for s in top_services]

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cost Ledger</title>
<script src="{CHART_JS_CDN}" integrity="{CHART_JS_SRI}" crossorigin="anonymous"></script>
<style>
  :root {{
    --bg: #0b0b16;
    --panel: #14142499;
    --panel-solid: #14142a;
    --border: #2a2a45;
    --accent: #8b7bff;
    --accent2: #5b8cff;
    --text: #e9e9f5;
    --muted: #9090ad;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: -apple-system, system-ui, sans-serif;
    max-width: 1000px; margin: 2rem auto; padding: 0 1rem;
    background: radial-gradient(1200px 600px at 20% -10%, #241a44 0%, var(--bg) 55%);
    color: var(--text);
  }}
  h1 {{ margin-bottom: 0.2rem; font-size: 2rem; background: linear-gradient(90deg, var(--accent), var(--accent2));
        -webkit-background-clip: text; background-clip: text; color: transparent; display: inline-block; }}
  .generated {{ color: var(--muted); font-size: 0.85rem; margin-bottom: 2rem; }}
  .cards {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 1rem; margin-bottom: 2rem; }}
  .card {{ border: 1px solid var(--border); border-radius: 14px; padding: 1.1rem 1.3rem;
           background: var(--panel-solid); }}
  .card .label {{ font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }}
  .card .value {{ font-size: 1.9rem; font-weight: 700; margin-top: 0.3rem; }}
  h2 {{ margin-top: 2.5rem; margin-bottom: 1rem; font-size: 1.2rem; }}
  .chart-wrap {{ border: 1px solid var(--border); border-radius: 14px; padding: 1.3rem;
                 background: var(--panel-solid); margin-bottom: 2.5rem; }}
  details.project {{ border: 1px solid var(--border); border-radius: 14px;
                      margin-bottom: 0.75rem; padding: 0.85rem 1.1rem; background: var(--panel-solid); }}
  details.project summary {{ display: flex; align-items: center; gap: 0.7rem;
                              cursor: pointer; font-weight: 600; list-style: none; }}
  details.project summary::-webkit-details-marker {{ display: none; }}
  .chev {{ color: var(--accent); transition: transform 0.15s; }}
  details[open] .chev {{ transform: rotate(90deg); }}
  .project-name {{ flex: 1; }}
  .project-meta {{ color: var(--muted); font-size: 0.8rem; }}
  .project-cost {{ font-weight: 700; color: var(--accent2); min-width: 5rem; text-align: right; }}
  .project-body {{ margin-top: 1rem; }}
  .project-body h4 {{ color: var(--muted); font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.04em;
                       margin-bottom: 0.4rem; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 1.2rem; font-size: 0.88rem; }}
  td {{ padding: 0.35rem 0.5rem; border-bottom: 1px solid var(--border); }}
  .amount {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .mono {{ font-family: ui-monospace, monospace; font-size: 0.78rem; word-break: break-all; color: var(--muted); }}
  .muted {{ color: var(--muted); font-style: italic; }}
</style>
</head>
<body>
  <h1>Cost Ledger</h1>
  <div class="generated">Updated {generated_at}</div>

  <div class="cards">
    <div class="card">
      <div class="label">Projects with costs</div>
      <div class="value">{active_projects}/{len(cost_summary['per_project'])}</div>
    </div>
    <div class="card">
      <div class="label">Tracked resources</div>
      <div class="value">{total_resources}</div>
    </div>
    <div class="card">
      <div class="label">Current month cost</div>
      <div class="value">{_money(cost_summary['mtd_total'])}</div>
    </div>
    <div class="card">
      <div class="label">Month-end forecast</div>
      <div class="value">{_money(cost_summary['forecast_total'])}</div>
    </div>
  </div>

  <h2>Spend by service (current month, all projects)</h2>
  <div class="chart-wrap">
    <canvas id="servicesChart" height="{max(110, 17 * max(len(chart_labels), 1))}"></canvas>
  </div>

  <h2>By project</h2>
  {projects_html}

  <script>
    new Chart(document.getElementById('servicesChart'), {{
      type: 'bar',
      data: {{
        labels: {_js(chart_labels)},
        datasets: [{{
          data: {_js(chart_values)},
          backgroundColor: '#8b7bff',
          borderRadius: 6,
        }}]
      }},
      options: {{
        indexAxis: 'y',
        responsive: true,
        plugins: {{ legend: {{ display: false }} }},
        scales: {{
          x: {{ ticks: {{ color: '#9090ad' }}, grid: {{ color: '#2a2a45' }} }},
          y: {{ ticks: {{ color: '#e9e9f5' }}, grid: {{ display: false }} }}
        }}
      }}
    }});
  </script>
</body>
</html>
"""
