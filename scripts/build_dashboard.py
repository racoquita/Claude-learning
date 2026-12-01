#!/usr/bin/env python3
"""Render docs/index.html from the cached FRED data in data/.

Pure stdlib (no Jinja) — small enough to keep as one template string.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import string

ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"
DOCS_DIR = ROOT / "docs"


def load_json(path: pathlib.Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text())


def history(series_id: str) -> list[dict]:
    return load_json(HISTORY_DIR / f"{series_id}.json", [])


def _month_index(d: str) -> int:
    date = dt.date.fromisoformat(d)
    return date.year * 12 + date.month - 1


def _lagged_pairs(series: list[dict], months: int):
    """Yield (prev, cur) where prev is exactly `months` calendar months before cur.

    Matches by date, not list position: FRED drops missing observations (e.g.
    October 2025, never collected during the funding lapse), so a positional
    lag would silently compare against the wrong month.
    """
    by_month = {_month_index(p["date"]): p for p in series}
    for cur in series:
        prev = by_month.get(_month_index(cur["date"]) - months)
        if prev is not None:
            yield prev, cur


def pct_change(series: list[dict], months: int) -> list[dict]:
    out = []
    for prev, cur in _lagged_pairs(series, months):
        if prev["value"] == 0:
            continue
        out.append({"date": cur["date"], "value": (cur["value"] / prev["value"] - 1) * 100})
    return out


def annualized_pct_change(series: list[dict], months: int) -> list[dict]:
    out = []
    for prev, cur in _lagged_pairs(series, months):
        if prev["value"] <= 0:
            continue
        rate = (cur["value"] / prev["value"]) ** (12 / months) - 1
        out.append({"date": cur["date"], "value": rate * 100})
    return out


def diff(series: list[dict], months: int = 1) -> list[dict]:
    return [{"date": cur["date"], "value": cur["value"] - prev["value"]}
            for prev, cur in _lagged_pairs(series, months)]


def prior(series: list[dict], months: int) -> dict | None:
    """The observation exactly `months` before the latest one, or None if missing."""
    target = _month_index(series[-1]["date"]) - months
    return next((p for p in reversed(series) if _month_index(p["date"]) == target), None)


def with_gaps(series: list[dict], step_months: int = 1) -> list[dict]:
    """Insert None values for missing periods so charts show a break, not a bridge."""
    out = []
    for p in series:
        if out:
            m = _month_index(out[-1]["date"]) + step_months
            while m < _month_index(p["date"]):
                out.append({"date": dt.date(m // 12, m % 12 + 1, 1).isoformat(), "value": None})
                m += step_months
        out.append(p)
    return out


def sparkline(series: list[dict], n: int = 12) -> list[float]:
    return [round(p["value"], 3) for p in series[-n:] if p["value"] is not None]


def fmt_date(d: str) -> str:
    return dt.date.fromisoformat(d).strftime("%b %Y")


def compact(n: float, decimals: int = 1) -> str:
    return f"{n:,.{decimals}f}"


def build_table_rows(series: list[dict], n: int = 24, unit: str = "") -> str:
    rows = []
    for p in series[-n:][::-1]:
        if p["value"] is None:
            rows.append(f"<tr><td>{fmt_date(p['date'])}</td><td>not published</td></tr>")
            continue
        rows.append(f"<tr><td>{fmt_date(p['date'])}</td><td>{compact(p['value'], 2)}{unit}</td></tr>")
    return "\n".join(rows)


def stat_tile(label: str, value: str, delta: str | None, delta_class: str, as_of: str, spark: list[float], spark_color: str,
              note: str | None = None) -> str:
    delta_html = f'<div class="tile-delta {delta_class}">{delta}</div>' if delta else ""
    points = spark or [0]
    lo, hi = min(points), max(points)
    span = (hi - lo) or 1
    w, h, pad = 96, 28, 3
    step = (w - 2 * pad) / max(len(points) - 1, 1)
    coords = []
    for i, v in enumerate(points):
        x = pad + i * step
        y = pad + (h - 2 * pad) * (1 - (v - lo) / span)
        coords.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(coords)
    last = coords[-1].split(",")
    spark_svg = (
        f'<svg class="sparkline" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true">'
        f'<polyline points="{polyline}" fill="none" stroke="{spark_color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<circle cx="{last[0]}" cy="{last[1]}" r="2.5" fill="{spark_color}"/>'
        f"</svg>"
    )
    return f"""
    <div class="tile">
      <div class="tile-label">{label}</div>
      <div class="tile-value">{value}</div>
      {delta_html}
      {spark_svg}
      <div class="tile-asof">as of {as_of}</div>
      {f'<div class="tile-note">{note}</div>' if note else ""}
    </div>"""


def multi_chart_card(chart_id: str, title: str, subtitle: str, lines: list[tuple[str, list[dict], str]],
                     unit: str, scale: float = 1.0, decimals: int = 2) -> tuple[str, dict]:
    """Line chart with several series on shared monthly dates (gaps where a month is missing).

    lines: (label, series, css color var). Values are multiplied by `scale`.
    """
    dates = sorted({p["date"] for _, ser, _ in lines for p in ser})
    axis = with_gaps([{"date": d, "value": 0} for d in dates])
    labels = [fmt_date(p["date"]) for p in axis]
    lookups = [{p["date"]: p["value"] for p in ser} for _, ser, _ in lines]
    datasets = [
        {"label": label, "colorVar": color,
         "values": [None if lk.get(p["date"]) is None else round(lk[p["date"]] * scale, decimals) for p in axis]}
        for (label, _, color), lk in zip(lines, lookups)
    ]
    head = "".join(f"<th>{label}</th>" for label, _, _ in lines)
    rows = []
    for i in range(len(axis) - 1, max(len(axis) - 25, -1), -1):
        cells = "".join(
            "<td>not published</td>" if ds["values"][i] is None
            else f"<td>{ds['values'][i]:,.{decimals}f}{unit}</td>" for ds in datasets)
        rows.append(f"<tr><td>{labels[i]}</td>{cells}</tr>")
    chart_config = {"id": chart_id, "kind": "multi", "labels": labels, "datasets": datasets, "unit": unit}
    html = f"""
    <figure class="chart-card">
      <figcaption>
        <h3>{title}</h3>
        <p class="chart-subtitle">{subtitle}</p>
      </figcaption>
      <div class="chart-wrap"><canvas id="{chart_id}"></canvas></div>
      <details class="table-toggle">
        <summary>View as table</summary>
        <div class="table-scroll">
          <table>
            <thead><tr><th>Period</th>{head}</tr></thead>
            <tbody>{"".join(rows)}</tbody>
          </table>
        </div>
      </details>
    </figure>"""
    return html, chart_config


def chart_card(chart_id: str, title: str, subtitle: str, series: list[dict], color_var: str,
               kind: str, unit: str, table_unit: str, diverging: bool = False) -> tuple[str, dict]:
    labels = [fmt_date(p["date"]) for p in series]
    values = [None if p["value"] is None else round(p["value"], 3) for p in series]
    table_rows = build_table_rows(series, unit=table_unit)
    chart_config = {
        "id": chart_id,
        "kind": kind,
        "labels": labels,
        "values": values,
        "colorVar": color_var,
        "diverging": diverging,
        "unit": unit,
    }
    html = f"""
    <figure class="chart-card">
      <figcaption>
        <h3>{title}</h3>
        <p class="chart-subtitle">{subtitle}</p>
      </figcaption>
      <div class="chart-wrap"><canvas id="{chart_id}"></canvas></div>
      <details class="table-toggle">
        <summary>View as table</summary>
        <div class="table-scroll">
          <table>
            <thead><tr><th>Period</th><th>Value</th></tr></thead>
            <tbody>{table_rows}</tbody>
          </table>
        </div>
      </details>
    </figure>"""
    return html, chart_config


BASE_CSS = r""":root {
  color-scheme: light;
  --surface-1: #fcfcfb;
  --page: #f9f9f7;
  --text-primary: #0b0b0b;
  --text-secondary: #52514e;
  --text-muted: #898781;
  --grid: #e1e0d9;
  --axis: #c3c2b7;
  --border: rgba(11,11,11,0.10);
  --delta-good: #006300;
  --warn: #a35a00;
  --delta-bad: #d03b3b;
  --series-cpi: #2a78d6;
  --series-core-cpi: #c2477d;
  --series-unemployment: #eb6834;
  --series-gdp: #1baf7a;
  --series-fedfunds: #4a3aa7;
  --series-openings: #0f8b8d;
  --series-hires: #c27c0e;
  --series-separations: #9b4dca;
  --series-jobs-pos: #2a78d6;
  --series-jobs-neg: #e34948;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --surface-1: #1a1a19;
    --page: #0d0d0d;
    --text-primary: #ffffff;
    --text-secondary: #c3c2b7;
    --text-muted: #898781;
    --grid: #2c2c2a;
    --axis: #383835;
    --border: rgba(255,255,255,0.10);
    --delta-good: #0ca30c;
    --warn: #e8a33d;
    --delta-bad: #d03b3b;
    --series-cpi: #3987e5;
    --series-core-cpi: #e0679c;
    --series-unemployment: #d95926;
    --series-gdp: #199e70;
    --series-fedfunds: #9085e9;
    --series-openings: #2fb5b7;
    --series-hires: #e3a33b;
    --series-separations: #b77ee6;
    --series-jobs-pos: #3987e5;
    --series-jobs-neg: #e66767;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --surface-1: #1a1a19;
  --page: #0d0d0d;
  --text-primary: #ffffff;
  --text-secondary: #c3c2b7;
  --text-muted: #898781;
  --grid: #2c2c2a;
  --axis: #383835;
  --border: rgba(255,255,255,0.10);
  --delta-good: #0ca30c;
  --warn: #e8a33d;
  --delta-bad: #d03b3b;
  --series-cpi: #3987e5;
  --series-core-cpi: #e0679c;
  --series-unemployment: #d95926;
  --series-gdp: #199e70;
  --series-fedfunds: #9085e9;
  --series-openings: #2fb5b7;
  --series-hires: #e3a33b;
  --series-separations: #b77ee6;
  --series-jobs-pos: #3987e5;
  --series-jobs-neg: #e66767;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--page);
  color: var(--text-primary);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
}
.wrap { max-width: 1120px; margin: 0 auto; padding: 24px 20px 64px; }
header.page-header {
  display: flex; justify-content: space-between; align-items: flex-start;
  gap: 16px; flex-wrap: wrap; margin-bottom: 16px;
}
header.page-header > div:first-child { flex: 1 1 320px; min-width: 0; }
h1 { font-size: 1.5rem; margin: 0 0 4px; }
.subtitle { color: var(--text-secondary); margin: 0; font-size: 0.95rem; }
.meta { color: var(--text-muted); font-size: 0.82rem; margin-top: 6px; }
.freshness {
  display: inline-flex; align-items: center; gap: 12px; flex-wrap: wrap;
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 10px 16px; margin: 0 0 20px;
}
.freshness-dot { width: 10px; height: 10px; border-radius: 50%; background: var(--delta-good); flex: none; }
.freshness.stale .freshness-dot { background: var(--warn); }
.freshness-label { font-size: 0.8rem; color: var(--text-secondary); }
.freshness-time { font-size: 1.15rem; font-weight: 600; font-variant-numeric: tabular-nums; }
.freshness-ago { font-size: 0.9rem; color: var(--text-secondary); }
.freshness.stale .freshness-ago { color: var(--warn); font-weight: 600; }
.releases { margin: 0 0 24px; }
.releases-head { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; margin: 0 0 8px; }
.releases h2 { font-size: 0.85rem; font-weight: 600; color: var(--text-secondary); margin: 0; text-transform: uppercase; letter-spacing: 0.04em; }
.text-link { font-size: 0.85rem; color: var(--series-cpi); text-decoration: none; font-weight: 500; }
.text-link:hover { text-decoration: underline; }
.cal-month { margin: 0 0 24px; }
.cal-month h2 { font-size: 1rem; margin: 0 0 8px; }
.cal-list { list-style: none; margin: 0; padding: 0; background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; }
.cal-row { display: grid; grid-template-columns: 9.5rem 1fr auto; gap: 4px 16px; align-items: baseline; padding: 12px 16px; border-top: 1px solid var(--grid); }
.cal-row:first-child { border-top: none; }
.cal-date { font-weight: 600; font-variant-numeric: tabular-nums; }
.cal-event { font-weight: 500; }
.cal-desc { grid-column: 2; font-size: 0.82rem; color: var(--text-secondary); }
.cal-when { font-size: 0.82rem; color: var(--text-muted); text-align: right; white-space: nowrap; }
.cal-row.soon .cal-when { color: var(--text-primary); font-weight: 600; }
@media (max-width: 560px) {
  .cal-row { grid-template-columns: 1fr auto; }
  .cal-desc { grid-column: 1 / -1; }
  .cal-event { grid-column: 1 / -1; grid-row: 2; }
}
.release-list {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
  gap: 12px; list-style: none; margin: 0; padding: 0;
}
.release {
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px;
}
.release-label { font-size: 0.8rem; color: var(--text-secondary); }
.release-date { font-size: 1.1rem; font-weight: 600; margin-top: 2px; }
.release-when { font-size: 0.8rem; color: var(--text-muted); margin-top: 2px; }
.release.soon .release-when { color: var(--text-primary); font-weight: 600; }
.tiles {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr));
  gap: 12px; margin-bottom: 28px;
}
.tile {
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 14px 16px;
}
.tile-label { font-size: 0.8rem; color: var(--text-secondary); margin-bottom: 6px; }
.tile-value { font-size: 1.6rem; font-weight: 600; }
.tile-delta { font-size: 0.82rem; margin-top: 2px; }
.tile-delta.good { color: var(--delta-good); }
.tile-delta.bad { color: var(--delta-bad); }
.tile-delta.neutral { color: var(--text-secondary); }
.sparkline { width: 100%; max-width: 160px; height: 28px; margin-top: 8px; display: block; }
.tile-asof { font-size: 0.72rem; color: var(--text-muted); margin-top: 6px; }
.tile-note { font-size: 0.72rem; color: var(--text-secondary); margin-top: 4px; line-height: 1.4; }
.charts {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(420px, 100%), 1fr)); gap: 16px;
}
.chart-card {
  background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px;
  padding: 16px; margin: 0;
}
.chart-card h3 { margin: 0 0 2px; font-size: 1rem; }
.chart-subtitle { margin: 0 0 12px; color: var(--text-secondary); font-size: 0.82rem; }
.chart-wrap { height: 220px; }
.table-toggle { margin-top: 10px; }
.table-toggle summary { cursor: pointer; font-size: 0.8rem; color: var(--text-secondary); }
.table-scroll { overflow-x: auto; margin-top: 8px; max-height: 220px; overflow-y: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.82rem; }
th, td { text-align: left; padding: 4px 8px; border-bottom: 1px solid var(--grid); font-variant-numeric: tabular-nums; }
th { color: var(--text-secondary); font-weight: 500; }
footer { margin-top: 32px; color: var(--text-muted); font-size: 0.78rem; line-height: 1.6; }
footer a, .meta a { color: inherit; }
.errors { background: var(--surface-1); border: 1px solid var(--delta-bad); border-radius: 12px; padding: 12px 16px; margin-bottom: 20px; font-size: 0.85rem; color: var(--delta-bad); }
"""


TEMPLATE = string.Template(r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FOMC Economic Dashboard</title>
<meta name="description" content="Auto-updating dashboard of the indicators the FOMC watches most: CPI, core CPI, unemployment, jobs added, JOLTS job openings, hires and separations, GDP growth, and the Fed funds target rate.">
<script src="vendor/chart.umd.js"></script>
<style>
$BASE_CSS</style>
</head>
<body>
<div class="wrap">
  <header class="page-header">
    <div>
      <h1>FOMC Economic Dashboard</h1>
      <p class="subtitle">The indicators behind every Fed decision: inflation, employment, growth, and the policy rate.</p>
      <p class="meta">Data from FRED (Federal Reserve Bank of St. Louis), sourced from BLS, BEA, and the Federal Reserve. Checks for new releases each weekday at <time class="check-time" data-utc="14:07">14:07</time>,
      <time class="check-time" data-utc="19:37">19:37</time> and <time class="check-time" data-utc="23:07" data-tz>23:07 UTC</time>:
      after the 8:30&nbsp;AM&nbsp;ET data releases, after the 2&nbsp;PM&nbsp;ET Fed announcement, and a late catch-up.</p>
    </div>
  </header>

  <div class="freshness" id="freshness" data-ts="$LAST_REFRESHED_ISO" role="status">
    <span class="freshness-dot" aria-hidden="true"></span>
    <span class="freshness-label">Last refreshed</span>
    <time class="freshness-time" id="freshness-time" datetime="$LAST_REFRESHED_ISO">$LAST_REFRESHED</time>
    <span class="freshness-ago" id="freshness-ago"></span>
  </div>

  <section class="releases" aria-labelledby="releases-heading">
    <div class="releases-head">
      <h2 id="releases-heading">Next releases</h2>
      <a class="text-link" href="calendar.html">Full release calendar &rarr;</a>
    </div>
    <ul class="release-list" id="release-list">
      $RELEASES
    </ul>
  </section>

  $ERROR_BANNER

  <section class="tiles">
    $TILES
  </section>

  <section class="charts">
    $CHARTS
  </section>

  <footer>
    <p>Series: CPI (CPIAUCSL, YoY %), Core CPI excl. food &amp; energy (CPILFESL, YoY %), Unemployment Rate (UNRATE), Nonfarm Payrolls change (PAYEMS, jobs added/month),
    Real GDP (GDPC1, QoQ annualized %), Fed Funds Target Rate upper bound (DFEDTARU), JOLTS job openings, hires and total separations (JTSJOL, JTSHIL, JTSTSL). All via the
    <a href="https://fred.stlouisfed.org/" target="_blank" rel="noopener">FRED API</a>.</p>
    <p>This page is rebuilt automatically by a scheduled GitHub Actions workflow. See the repo README for setup and how to wire up push/email notifications.</p>
  </footer>
</div>

<script>
const CHARTS = $CHARTS_JSON;
const RELEASES = $RELEASES_JSON;

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function hexToRgba(hex, alpha) {
  const h = hex.replace('#', '');
  const bigint = parseInt(h.length === 3 ? h.split('').map(c => c + c).join('') : h, 16);
  const r = (bigint >> 16) & 255, g = (bigint >> 8) & 255, b = bigint & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

const instances = [];

function renderCharts() {
  const gridColor = cssVar('--grid');
  const axisColor = cssVar('--axis');
  const tickColor = cssVar('--text-muted');
  const surface = cssVar('--surface-1');
  const textPrimary = cssVar('--text-primary');

  instances.forEach(c => c.destroy());
  instances.length = 0;

  CHARTS.forEach(cfg => {
    const ctx = document.getElementById(cfg.id).getContext('2d');
    const color = cssVar(cfg.colorVar);
    const common = {
      scales: {
        x: { grid: { display: false }, ticks: { color: tickColor, maxRotation: 0, autoSkip: true, maxTicksLimit: 7 }, border: { color: axisColor } },
        y: { grid: { color: gridColor }, ticks: { color: tickColor }, border: { display: false } },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: surface, titleColor: textPrimary, bodyColor: textPrimary,
          borderColor: axisColor, borderWidth: 1, padding: 10, displayColors: false,
          callbacks: { label: (item) => `${item.formattedValue}${cfg.unit}` },
        },
      },
      responsive: true, maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
    };

    if (cfg.kind === 'multi') {
      instances.push(new Chart(ctx, {
        type: 'line',
        data: {
          labels: cfg.labels,
          datasets: cfg.datasets.map(ds => {
            const c = cssVar(ds.colorVar);
            return {
              label: ds.label, data: ds.values, borderColor: c, backgroundColor: c,
              fill: false, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4,
              pointHoverBorderColor: surface, pointHoverBorderWidth: 2, tension: 0.15,
            };
          }),
        },
        options: {
          ...common,
          plugins: {
            ...common.plugins,
            legend: {
              display: true, position: 'top', align: 'start',
              labels: { color: tickColor, boxWidth: 12, boxHeight: 2, padding: 12 },
            },
            tooltip: {
              ...common.plugins.tooltip, displayColors: true, boxWidth: 8, boxHeight: 8,
              callbacks: { label: (item) => ` ${item.dataset.label}: ${item.formattedValue}${cfg.unit}` },
            },
          },
        },
      }));
    } else if (cfg.kind === 'bar') {
      const posColor = cssVar('--series-jobs-pos');
      const negColor = cssVar('--series-jobs-neg');
      instances.push(new Chart(ctx, {
        type: 'bar',
        data: {
          labels: cfg.labels,
          datasets: [{
            data: cfg.values,
            backgroundColor: cfg.values.map(v => v >= 0 ? posColor : negColor),
            borderRadius: 4, borderSkipped: false, maxBarThickness: 18,
          }],
        },
        options: common,
      }));
    } else {
      const stepped = cfg.kind === 'step';
      instances.push(new Chart(ctx, {
        type: 'line',
        data: {
          labels: cfg.labels,
          datasets: [{
            data: cfg.values,
            borderColor: color,
            backgroundColor: hexToRgba(color.startsWith('#') ? color : '#2a78d6', 0.10),
            fill: true, borderWidth: 2, pointRadius: 0,
            pointHoverRadius: 4, pointHoverBackgroundColor: color,
            pointHoverBorderColor: surface, pointHoverBorderWidth: 2,
            tension: stepped ? 0 : 0.15, stepped: stepped,
          }],
        },
        options: common,
      }));
    }
  });
}

renderCharts();

// Show the scheduled check times (UTC in the workflow) in the viewer's time zone.
document.querySelectorAll('.check-time').forEach(el => {
  const [h, m] = el.dataset.utc.split(':').map(Number);
  const d = new Date();
  d.setUTCHours(h, m, 0, 0);
  el.textContent = d.toLocaleTimeString(undefined, {
    hour: 'numeric', minute: '2-digit', ...('tz' in el.dataset ? { timeZoneName: 'short' } : {}),
  });
});

// Next releases: pick each one's next date from the viewer's clock (in ET, where
// the agencies publish), so the panel stays right even if the page is days old.
(function () {
  const list = document.getElementById('release-list');
  if (!RELEASES.length) return;
  const todayEt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' }).format(new Date());
  const dayMs = 86400000;
  const items = RELEASES.map(r => ({ ...r, next: r.dates.find(d => d >= todayEt) || null }))
    .filter(r => r.next)
    .sort((a, b) => a.next < b.next ? -1 : 1)
    .slice(0, 4);
  list.innerHTML = '';
  items.forEach(r => {
    const li = document.createElement('li');
    li.className = 'release';
    const label = document.createElement('div');
    label.className = 'release-label';
    label.textContent = r.label;
    const date = document.createElement('div');
    date.className = 'release-date';
    const when = document.createElement('div');
    when.className = 'release-when';
    if (r.next) {
      date.textContent = new Date(r.next + 'T12:00:00Z').toLocaleDateString(undefined,
        { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' });
      const days = Math.round((Date.parse(r.next) - Date.parse(todayEt)) / dayMs);
      const rel = days === 0 ? 'today' : days === 1 ? 'tomorrow' : `in ${days} days`;
      when.textContent = `${r.time_et} ET · ${rel}`;
      if (days <= 1) li.classList.add('soon');
    } else {
      date.textContent = 'Not yet scheduled';
    }
    li.append(label, date, when);
    list.appendChild(li);
  });
})();

// Show the refresh time in the viewer's own time zone, with its age.
(function () {
  const box = document.getElementById('freshness');
  const ts = Date.parse(box.dataset.ts);
  if (isNaN(ts)) return;
  document.getElementById('freshness-time').textContent = new Date(ts).toLocaleString(undefined, {
    month: 'short', day: 'numeric', year: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short',
  });
  const ago = document.getElementById('freshness-ago');
  function update() {
    const mins = Math.max(0, Math.round((Date.now() - ts) / 60000));
    const text = mins < 60 ? `${mins} min ago`
      : mins < 48 * 60 ? `${Math.round(mins / 60)} hours ago`
      : `${Math.round(mins / 1440)} days ago`;
    const stale = mins > 3 * 1440;  // longer than a weekend: the refresh job is likely stuck
    box.classList.toggle('stale', stale);
    ago.textContent = stale ? `${text} · may be out of date` : text;
  }
  update();
  setInterval(update, 60000);
})();

// Colors follow the device's light/dark setting; redraw charts if it changes.
window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', renderCharts);
</script>
</body>
</html>
""")


# What each release is, shown on the calendar page.
RELEASE_DESCRIPTIONS = {
    "CPI": "Consumer prices: headline and core inflation (BLS)",
    "Jobs report": "Nonfarm payrolls and the unemployment rate (BLS)",
    "GDP": "Real GDP growth, advance or revised estimate (BEA)",
    "Fed rate decision": "FOMC statement and target range; press conference at 2:30 PM ET",
    "JOLTS": "Job openings, hires and separations (BLS)",
}

CALENDAR_TEMPLATE = string.Template(r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Release Calendar</title>
<meta name="description" content="Upcoming CPI, jobs report, GDP and Fed rate decision dates.">
<style>
$BASE_CSS
</style>
</head>
<body>
<div class="wrap">
  <header class="page-header">
    <div>
      <p style="margin:0 0 8px"><a class="text-link" href="./">&larr; Dashboard</a></p>
      <h1>Release Calendar</h1>
      <p class="subtitle">Upcoming releases for the indicators on the dashboard.</p>
      <p class="meta">Data release dates from the FRED release calendar (BLS and BEA schedules); FRED
      usually lists only the next few weeks. Fed meeting dates from
      <a href="https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm" target="_blank" rel="noopener">federalreserve.gov</a>.
      Times are Eastern.</p>
    </div>
  </header>

  <div id="calendar">
    $CALENDAR_ROWS
  </div>

  <footer>
    <p>Rebuilt automatically with the dashboard. Past releases drop off as their dates pass.</p>
  </footer>
</div>

<script>
const EVENTS = $EVENTS_JSON;

// Re-render from the viewer's clock (in ET, where the agencies publish) so past
// dates drop off even if this page hasn't been rebuilt since.
(function () {
  const todayEt = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' }).format(new Date());
  const upcoming = EVENTS.filter(e => e.date >= todayEt);
  const root = document.getElementById('calendar');
  root.innerHTML = '';
  if (!upcoming.length) {
    root.textContent = 'No upcoming releases are scheduled yet.';
    return;
  }
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  let section, list, month;
  upcoming.forEach(e => {
    const d = new Date(e.date + 'T12:00:00Z');
    const m = d.toLocaleDateString(undefined, { month: 'long', year: 'numeric', timeZone: 'UTC' });
    if (m !== month) {
      month = m;
      section = el('section', 'cal-month');
      section.append(el('h2', null, m));
      list = el('ul', 'cal-list');
      section.append(list);
      root.append(section);
    }
    const days = Math.round((Date.parse(e.date) - Date.parse(todayEt)) / 86400000);
    const rel = days === 0 ? 'today' : days === 1 ? 'tomorrow' : `in ${days} days`;
    const row = el('li', 'cal-row' + (days <= 1 ? ' soon' : ''));
    row.append(
      el('div', 'cal-date', d.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', timeZone: 'UTC' })),
      el('div', 'cal-event', e.label),
      el('div', 'cal-when', `${e.time_et} ET · ${rel}`),
      el('div', 'cal-desc', e.desc),
    );
    list.append(row);
  });
})();
</script>
</body>
</html>
""")


def build_calendar_page(releases: list[dict]) -> str:
    today = dt.date.today().isoformat()
    events = sorted(
        ({"date": d, "label": r["label"], "time_et": r["time_et"],
          "desc": RELEASE_DESCRIPTIONS.get(r["label"], "")}
         for r in releases for d in r["dates"] if d >= today),
        key=lambda e: (e["date"], e["time_et"]),
    )
    # No-JS fallback, grouped by month; the page script re-renders it live.
    parts, month = [], None
    for e in events:
        d = dt.date.fromisoformat(e["date"])
        if d.strftime("%B %Y") != month:
            if month:
                parts.append("</ul></section>")
            month = d.strftime("%B %Y")
            parts.append(f'<section class="cal-month"><h2>{month}</h2><ul class="cal-list">')
        parts.append(
            f'<li class="cal-row"><div class="cal-date">{d.strftime("%a, %b %-d")}</div>'
            f'<div class="cal-event">{e["label"]}</div><div class="cal-when">{e["time_et"]} ET</div>'
            f'<div class="cal-desc">{e["desc"]}</div></li>')
    if month:
        parts.append("</ul></section>")
    return CALENDAR_TEMPLATE.safe_substitute(
        BASE_CSS=BASE_CSS,
        CALENDAR_ROWS="\n    ".join(parts) or "<p>No upcoming releases are scheduled yet.</p>",
        EVENTS_JSON=json.dumps(events),
    )


def main() -> int:
    DOCS_DIR.mkdir(parents=True, exist_ok=True)

    latest = load_json(DATA_DIR / "latest.json", {})
    errors = load_json(DATA_DIR / "errors.json", [])

    cpi_hist = history("CPIAUCSL")
    core_cpi_hist = history("CPILFESL")
    unrate_hist = history("UNRATE")
    payems_hist = history("PAYEMS")
    gdp_hist = history("GDPC1")
    fedfunds_hist = history("DFEDTARU")

    cpi_yoy = pct_change(cpi_hist, 12)
    core_cpi_yoy = pct_change(core_cpi_hist, 12)
    jobs_added = diff(payems_hist, 1)
    gdp_growth = annualized_pct_change(gdp_hist, 3)

    if not (cpi_yoy and unrate_hist and jobs_added and gdp_growth and fedfunds_hist):
        missing = [n for n, s in [("CPI", cpi_yoy), ("unemployment", unrate_hist),
                                   ("jobs", jobs_added), ("GDP", gdp_growth),
                                   ("fed funds", fedfunds_hist)] if not s]
        print(f"Not enough cached data to build dashboard yet (missing: {', '.join(missing)}). "
              f"Run scripts/fetch_data.py with FRED_API_KEY set first.")
        return 1

    def delta_class(cur, prev, higher_is_good):
        if round(cur, 1) == round(prev, 1):
            return "neutral"
        if higher_is_good:
            return "good" if cur > prev else "bad"
        return "good" if cur < prev else "bad"

    def rate_tile(label, series, months, period, higher_is_good, color, raw_hist=None):
        cur = series[-1]["value"]
        prev = prior(series, months)
        delta, cls = None, "neutral"
        if prev is not None:
            delta = f"{cur - prev['value']:+.1f} pts vs {period}"
            cls = delta_class(cur, prev["value"], higher_is_good)
        note = None
        # A newer raw observation exists but its YoY base month was never published.
        if raw_hist and raw_hist[-1]["date"] > series[-1]["date"]:
            newest = raw_hist[-1]["date"]
            base = dt.date.fromisoformat(newest).replace(year=int(newest[:4]) - 1).isoformat()
            note = (f"{fmt_date(newest)} 12-month change not published: "
                    f"no {fmt_date(base)} data (2025 funding lapse).")
        return stat_tile(label, f"{cur:.1f}%", delta, cls, fmt_date(series[-1]["date"]),
                         sparkline(series), color, note)

    tiles = [rate_tile("CPI (YoY)", cpi_yoy, 1, "last month", False, "#2a78d6", cpi_hist)]

    # Core CPI is optional so the page still builds before its first fetch.
    if core_cpi_yoy:
        tiles.append(rate_tile("Core CPI (YoY)", core_cpi_yoy, 1, "last month", False, "#c2477d", core_cpi_hist))

    tiles.append(rate_tile("Unemployment Rate", unrate_hist, 1, "last month", False, "#eb6834"))

    jobs_cur = jobs_added[-1]["value"]
    tiles.append(stat_tile(
        "Jobs Added (monthly)", f"{jobs_cur:+,.0f}K",
        None, "neutral",
        fmt_date(jobs_added[-1]["date"]), sparkline(jobs_added), "#2a78d6"))

    tiles.append(rate_tile("GDP Growth (QoQ ann.)", gdp_growth, 3, "prior quarter", True, "#1baf7a"))

    ff_upper = fedfunds_hist[-1]["value"]
    ff_lower_hist = history("DFEDTARL")
    ff_lower = ff_lower_hist[-1]["value"] if ff_lower_hist else None
    ff_label = f"{ff_lower:.2f}–{ff_upper:.2f}%" if ff_lower is not None else f"{ff_upper:.2f}%"
    tiles.append(stat_tile(
        "Fed Funds Target Range", ff_label,
        None, "neutral",
        fmt_date(fedfunds_hist[-1]["date"]), sparkline(fedfunds_hist), "#4a3aa7"))

    # JOLTS (optional until the first fetch brings it in). Levels are in thousands.
    jolts = [("Job Openings", history("JTSJOL"), "#0f8b8d"),
             ("Hires", history("JTSHIL"), "#c27c0e"),
             ("Separations", history("JTSTSL"), "#9b4dca")]
    for label, ser, color in jolts:
        if not ser:
            continue
        cur = ser[-1]["value"]
        prev = prior(ser, 1)
        delta = f"{cur - prev['value']:+,.0f}K vs last month" if prev else None
        tiles.append(stat_tile(label, f"{cur / 1000:.2f}M", delta, "neutral",
                               fmt_date(ser[-1]["date"]), sparkline(ser), color))

    chart_htmls = []
    chart_configs = []

    cards = [
        chart_card("chart-cpi", "CPI, Year-over-Year", "Headline inflation rate, monthly", with_gaps(cpi_yoy),
                   "--series-cpi", "line", "%", "%"),
    ]
    if core_cpi_yoy:
        cards.append(chart_card("chart-core-cpi", "Core CPI, Year-over-Year",
                                "Inflation excluding food and energy, monthly", with_gaps(core_cpi_yoy),
                                "--series-core-cpi", "line", "%", "%"))
    cards += [
        chart_card("chart-unrate", "Unemployment Rate", "Share of labor force unemployed, monthly", with_gaps(unrate_hist),
                   "--series-unemployment", "line", "%", "%"),
        chart_card("chart-jobs", "Jobs Added / Lost", "Change in nonfarm payrolls, thousands, monthly", with_gaps(jobs_added),
                   "--series-jobs-pos", "bar", "K", "K", diverging=True),
    ]
    if any(ser for _, ser, _ in jolts):
        cards.append(multi_chart_card(
            "chart-jolts", "Job Openings, Hires and Separations",
            "JOLTS, total nonfarm, millions, monthly",
            [(label, ser, var) for (label, ser, _), var in
             zip(jolts, ["--series-openings", "--series-hires", "--series-separations"]) if ser],
            "M", scale=0.001))
    cards += [
        chart_card("chart-gdp", "GDP Growth", "Real GDP, quarter-over-quarter annualized, quarterly", with_gaps(gdp_growth, 3),
                   "--series-gdp", "line", "%", "%"),
        chart_card("chart-fedfunds", "Fed Funds Target Rate", "Upper bound of the FOMC's target range, daily",
                   fedfunds_hist, "--series-fedfunds", "step", "%", "%"),
    ]

    for html, cfg in cards:
        chart_htmls.append(html)
        chart_configs.append(cfg)

    # Next releases: FRED calendar (data/calendar.json) plus hand-kept FOMC dates.
    releases = [{"label": c["label"], "time_et": c["time_et"], "dates": c.get("dates", [])}
                for c in load_json(DATA_DIR / "calendar.json", {}).values()]
    fomc = load_json(DATA_DIR / "fomc_dates.json", {}).get("decision_dates", [])
    if fomc:
        releases.append({"label": "Fed rate decision", "time_et": "2:00 PM", "dates": fomc})
    today = dt.date.today().isoformat()
    release_items = []  # no-JS fallback; the page script re-derives these live
    for r in sorted((r for r in releases if any(d >= today for d in r["dates"])),
                    key=lambda r: next(d for d in r["dates"] if d >= today))[:4]:
        nxt = next((d for d in r["dates"] if d >= today), None)
        date_txt = dt.date.fromisoformat(nxt).strftime("%a, %b %-d") if nxt else "Not yet scheduled"
        when_txt = f'{r["time_et"]} ET' if nxt else ""
        release_items.append(
            f'<li class="release"><div class="release-label">{r["label"]}</div>'
            f'<div class="release-date">{date_txt}</div><div class="release-when">{when_txt}</div></li>')

    error_banner = ""
    if errors:
        names = ", ".join(e["series_id"] for e in errors)
        error_banner = f'<div class="errors">Some series failed to refresh this run and may show stale data: {names}.</div>'

    last_refreshed, last_refreshed_iso = "never", ""
    if latest:
        any_fetch = next(iter(latest.values())).get("fetched_at")
        if any_fetch:
            fetched = dt.datetime.fromisoformat(any_fetch)
            last_refreshed = fetched.strftime("%b %-d, %Y, %H:%M UTC")  # no-JS fallback
            last_refreshed_iso = fetched.isoformat()

    html = TEMPLATE.safe_substitute(
        BASE_CSS=BASE_CSS,
        LAST_REFRESHED=last_refreshed,
        LAST_REFRESHED_ISO=last_refreshed_iso,
        ERROR_BANNER=error_banner,
        TILES="\n".join(tiles),
        CHARTS="\n".join(chart_htmls),
        CHARTS_JSON=json.dumps(chart_configs),
        RELEASES="\n      ".join(release_items),
        RELEASES_JSON=json.dumps(releases),
    )

    (DOCS_DIR / "index.html").write_text(html)
    (DOCS_DIR / "calendar.html").write_text(build_calendar_page(releases))
    (DOCS_DIR / ".nojekyll").write_text("")
    print(f"Wrote {DOCS_DIR / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
