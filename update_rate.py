#!/usr/bin/env python3
"""
Fetch BPI's USD/PHP selling rate, add our markup, keep a history, and rebuild
the web page that shows our daily rate.

  Our daily rate = BPI selling rate + MARKUP

The rate is a snapshot: the first run on each business day takes it. Later runs
that day keep it, unless BPI has posted a newer rate in the meantime.

Writes (served by GitHub Pages from the /docs folder):
  docs/rates.json   history, one row per day
  docs/index.html   the page people open

Usage:
  python update_rate.py                  take today's snapshot if not taken yet
  python update_rate.py --force          replace today's snapshot with a new one
  python update_rate.py --html-file F    read BPI's HTML from a local file (testing)
"""

import argparse
import html
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# Amount added to BPI's selling rate. Change it here if the markup changes;
# rows already saved in the history keep the markup they were recorded with.
MARKUP = 0.50

# Used by the page's "Scan BPI" button to start the workflow. GitHub fills in
# GITHUB_REPOSITORY automatically when this runs in Actions.
REPO = os.environ.get("GITHUB_REPOSITORY", "bernsediphi/BPI-Daily-Dollar-Rate")
WORKFLOW_FILE = "bpi-rate.yml"
BRANCH = "main"

BPI_URL = "https://www.bpi.com.ph/personal/bank/forex/rates"
TZ = ZoneInfo("Asia/Manila")
DOCS = Path(__file__).resolve().parent / "docs"
HISTORY_FILE = DOCS / "rates.json"
PAGE_FILE = DOCS / "index.html"
MAX_ROWS = 365
TABLE_ROWS = 30
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-PH,en;q=0.9",
}


# ---------------------------------------------------------------- fetching
def fetch_html(retries=3):
    import requests  # imported here so --html-file works without it

    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.get(BPI_URL, headers=HEADERS, timeout=30)
            resp.raise_for_status()
            return resp.text
        except Exception as exc:
            last_err = exc
            print(f"Attempt {attempt}/{retries} failed: {exc}", file=sys.stderr)
            if attempt < retries:
                time.sleep(10 * attempt)
    raise RuntimeError(f"Could not get BPI page: {last_err}")


def parse_usd(page_html):
    """Return (as_of_time_text, rate_date 'YYYY-MM-DD', buying, selling)."""
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page_html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)

    row = re.search(
        r"\(USD\)\s*US Dollar\s*\|?\s*([\d,]+\.\d+)\s*\|?\s*([\d,]+\.\d+)", text
    )
    if not row:
        raise RuntimeError(
            "USD row not found. BPI may have changed the page or blocked the request."
        )
    buying = float(row.group(1).replace(",", ""))
    selling = float(row.group(2).replace(",", ""))

    as_of_text = None
    rate_date = datetime.now(TZ).strftime("%Y-%m-%d")
    m = re.search(
        r"As of\s+(\d{1,2}:\d{2})\s*([AP]M),\s*([A-Za-z]+)\s+(\d{1,2}),\s*(\d{4})", text
    )
    if m:
        hm, ampm, month, day, year = m.groups()
        as_of_text = f"{hm} {ampm}, {month} {day}, {year}"
        for fmt in ("%I:%M %p %B %d %Y", "%I:%M %p %b %d %Y"):
            try:
                parsed = datetime.strptime(f"{hm} {ampm} {month} {day} {year}", fmt)
                rate_date = parsed.strftime("%Y-%m-%d")
                break
            except ValueError:
                continue
    return as_of_text, rate_date, buying, selling


# ----------------------------------------------------------------- history
def load_history():
    if HISTORY_FILE.exists():
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    return []


def update_history(history, entry):
    history = [h for h in history if h["date"] != entry["date"]]
    history.append(entry)
    history.sort(key=lambda h: h["date"])
    return history[-MAX_ROWS:]


def our_rate(row):
    """Our rate for a history row (older rows without it use the current markup)."""
    return row.get("our_rate", round(row["selling"] + MARKUP, 2))


def markup_of(row):
    return row.get("markup", MARKUP)


# --------------------------------------------------------------- rendering
def nice_date(iso):
    return datetime.strptime(iso, "%Y-%m-%d").strftime("%a, %b %d, %Y")


def change_html(latest, prev, getter):
    if not prev:
        return '<span class="muted">first day recorded</span>'
    diff = round(getter(latest) - getter(prev), 2)
    if diff == 0:
        return f'<span class="muted">no change vs {nice_date(prev["date"])}</span>'
    arrow, cls = ("&#9650;", "up") if diff > 0 else ("&#9660;", "down")
    return (
        f'<span class="{cls}">{arrow} {abs(diff):.2f}</span> '
        f'<span class="muted">vs {nice_date(prev["date"])}</span>'
    )


def chart_svg(rows):
    rows = rows[-TABLE_ROWS:]
    if len(rows) < 2:
        return '<p class="muted">The chart appears once there are two or more days of data.</p>'
    W, H, PL, PR, PT, PB = 640, 210, 52, 14, 14, 30
    vals = [our_rate(r) for r in rows]
    lo, hi = min(vals), max(vals)
    if hi - lo < 0.5:
        mid = (hi + lo) / 2
        lo, hi = mid - 0.25, mid + 0.25
    pad = (hi - lo) * 0.1
    lo, hi = lo - pad, hi + pad
    n = len(rows)

    def x(i):
        return PL + (W - PL - PR) * i / (n - 1)

    def y(v):
        return PT + (H - PT - PB) * (hi - v) / (hi - lo)

    pts = " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals))

    return f"""<svg viewBox="0 0 {W} {H}" role="img"
  aria-label="Line chart of the student rate, last {n} days">
  <line class="grid" x1="{PL}" y1="{y(hi):.1f}" x2="{W-PR}" y2="{y(hi):.1f}"/>
  <line class="grid" x1="{PL}" y1="{y(lo):.1f}" x2="{W-PR}" y2="{y(lo):.1f}"/>
  <text class="axis" x="{PL-6}" y="{y(hi)+4:.1f}" text-anchor="end">{hi:.2f}</text>
  <text class="axis" x="{PL-6}" y="{y(lo)+4:.1f}" text-anchor="end">{lo:.2f}</text>
  <text class="axis" x="{PL}" y="{H-8}" text-anchor="start">{rows[0]["date"]}</text>
  <text class="axis" x="{W-PR}" y="{H-8}" text-anchor="end">{rows[-1]["date"]}</text>
  <polyline class="line" points="{pts}"/>
</svg>"""


CSS = """
:root{--bg:#f7f7f5;--card:#fff;--text:#1c1c1a;--muted:#6b6b66;--line:#e3e3de;
--accent:#2563eb;--up:#0f9d6b;--down:#d1342f;--warn:#b7791f;--btn-text:#fff}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--card:#1f1f1d;--text:#ecece8;
--muted:#9a9a93;--line:#34342f;--accent:#6ea0ff;--up:#3ccf94;--down:#ff7a74;
--warn:#e5b567;--btn-text:#0b1020}}
[hidden]{display:none!important}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:720px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:1.5rem;margin:0 0 4px}
h2{font-size:1.05rem;margin:32px 0 10px}
.sub,.muted{color:var(--muted)}
.sub{margin:0 0 20px}
.tiles{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px}
.tile.main{border:2px solid var(--accent)}
.tile .label{color:var(--muted);font-size:.9rem}
.tile .value{font-size:1.9rem;font-weight:700;line-height:1.2;margin:4px 0;
font-variant-numeric:tabular-nums}
.tile .chg{font-size:.85rem}
.tile .hint{font-size:.85rem;color:var(--muted);margin-top:10px}
.up{color:var(--up)}.down{color:var(--down)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
svg{width:100%;height:auto;display:block}
.grid{stroke:var(--line);stroke-width:1}
.axis{fill:var(--muted);font-size:11px}
.line{fill:none;stroke:var(--accent);stroke-width:2.4;stroke-linejoin:round;stroke-linecap:round}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:8px 6px;border-bottom:1px solid var(--line)}
th:first-child,td:first-child{text-align:left}
th{font-size:.8rem;color:var(--muted);font-weight:600}
td.rate{font-weight:650}
tr:last-child td{border-bottom:0}
footer{margin-top:28px;font-size:.8rem;color:var(--muted)}
a{color:var(--accent)}
@media (max-width:420px){.tile .value{font-size:1.5rem}.tiles{gap:8px}}
.scan{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px 16px;margin:0 0 20px}
.scan-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px}
button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:10px 16px;
cursor:pointer;background:var(--accent);color:var(--btn-text)}
button:disabled{opacity:.55;cursor:progress}
button.secondary{background:transparent;color:var(--accent);border:1px solid var(--accent)}
button:focus-visible,summary:focus-visible,input:focus-visible,a:focus-visible{
outline:2px solid var(--accent);outline-offset:2px}
.status{margin-top:12px;padding:10px 12px;border-radius:10px;border:1px solid var(--line);
border-left-width:4px;font-size:.95rem}
.status div{margin-top:2px;color:var(--muted)}
.status a{display:inline-block;margin-top:4px}
.status.busy{border-left-color:var(--accent)}
.status.ok{border-left-color:var(--up)}
.status.none{border-left-color:var(--warn)}
.status.error{border-left-color:var(--down)}
.setup{margin-top:12px;font-size:.9rem}
.setup summary{cursor:pointer;color:var(--accent)}
.setup ol{margin:8px 0 10px;padding-left:20px}
.token-row{display:flex;gap:8px}
.token-row input{flex:1;min-width:0;font:inherit;padding:9px 10px;border:1px solid var(--line);
border-radius:10px;background:var(--bg);color:var(--text)}
#token-forget{display:inline-block;margin-top:10px;font-size:.85rem}
"""

# Runs in the visitor's browser. The page cannot read BPI's site itself (browsers
# block that), so the button asks GitHub to run the workflow, waits for it, and
# compares the saved rate before and after. It needs a GitHub token that the
# person pastes once; the token stays in that browser only.
SCAN_JS = """
(function () {
  var REPO = "__REPO__", WORKFLOW = "__WORKFLOW__", BRANCH = "__BRANCH__";
  var MARKUP = __MARKUP__;
  var API = "https://api.github.com/repos/" + REPO;
  var POLL = window.BPI_POLL_MS || 3000;
  var $ = function (id) { return document.getElementById(id); };
  var btn = $("scan-btn"), box = $("scan-status"), setup = $("token-setup"),
      input = $("token-input"), saveBtn = $("token-save"), forget = $("token-forget");
  var token = "";
  try { token = localStorage.getItem("bpi_token") || ""; } catch (e) {}
  forget.hidden = !token;

  function setToken(v) {
    token = v;
    try { if (v) localStorage.setItem("bpi_token", v); else localStorage.removeItem("bpi_token"); } catch (e) {}
    forget.hidden = !v;
  }
  function show(kind, title, detail, link) {
    box.hidden = false;
    box.className = "status " + kind;
    box.textContent = "";
    var t = document.createElement("strong");
    t.textContent = title;
    box.appendChild(t);
    if (detail) {
      var d = document.createElement("div");
      d.textContent = detail;
      box.appendChild(d);
    }
    if (link) {
      var a = document.createElement("a");
      a.href = link.href; a.textContent = link.text; a.target = "_blank"; a.rel = "noopener";
      box.appendChild(a);
    }
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function httpError(status) { var e = new Error("HTTP " + status); e.status = status; return e; }
  function gh(path, opts, raw) {
    opts = opts || {};
    var headers = {
      "Authorization": "Bearer " + token,
      "Accept": raw ? "application/vnd.github.raw+json" : "application/vnd.github+json"
    };
    if (opts.body) headers["Content-Type"] = "application/json";
    return fetch(API + path, { method: opts.method || "GET", headers: headers, body: opts.body, cache: "no-store" });
  }
  async function readFile(path) {
    var r = await gh("/contents/" + path + "?ref=" + BRANCH + "&_=" + Date.now(), {}, true);
    if (!r.ok) throw httpError(r.status);
    return r.text();
  }
  async function latestRow() {
    var rows = JSON.parse(await readFile("docs/rates.json"));
    return rows.length ? rows[rows.length - 1] : null;
  }
  async function listRuns() {
    var r = await gh("/actions/workflows/" + WORKFLOW + "/runs?event=workflow_dispatch&per_page=20");
    if (!r.ok) throw httpError(r.status);
    return (await r.json()).workflow_runs;
  }
  async function waitForNewRun(known) {
    for (var i = 0; i < 25; i++) {
      await sleep(POLL);
      var runs = await listRuns();
      for (var j = 0; j < runs.length; j++) if (known.indexOf(runs[j].id) < 0) return runs[j];
    }
    throw new Error("The scan did not start. Please try again in a minute.");
  }
  async function waitForFinish(id) {
    for (var i = 0; i < 80; i++) {
      var r = await gh("/actions/runs/" + id);
      if (r.ok) {
        var run = await r.json();
        if (run.status === "completed") return run;
      }
      await sleep(POLL);
    }
    throw new Error("The scan is taking longer than expected. Check again in a few minutes.");
  }
  function peso(n) { return "PHP " + Number(n).toFixed(2); }
  function student(row) {
    return row.our_rate != null ? row.our_rate : Math.round((row.selling + MARKUP) * 100) / 100;
  }
  async function refreshPage() {
    try {
      var doc = new DOMParser().parseFromString(await readFile("docs/index.html"), "text/html");
      var fresh = doc.getElementById("live"), cur = $("live");
      if (fresh && cur) cur.innerHTML = fresh.innerHTML;
    } catch (e) {}
  }

  async function scan() {
    if (!token) {
      setup.open = true;
      show("error", "Add your GitHub token first",
        "You only need to do this once on this device. Follow the steps below.");
      input.focus();
      return;
    }
    btn.disabled = true;
    try {
      show("busy", "Scanning BPI...", "GitHub is checking BPI's forex page. This takes about a minute.");
      var before = await latestRow();
      var known = (await listRuns()).map(function (r) { return r.id; });
      var d = await gh("/actions/workflows/" + WORKFLOW + "/dispatches", {
        method: "POST", body: JSON.stringify({ ref: BRANCH, inputs: { refresh: "false" } })
      });
      if (d.status !== 204) throw httpError(d.status);
      var run = await waitForFinish((await waitForNewRun(known)).id);
      if (run.conclusion !== "success") {
        show("error", "The scan failed",
          "GitHub could not finish checking BPI. BPI may be blocking the check, or its page changed.",
          { href: run.html_url, text: "Open the run log" });
        return;
      }
      var after = await latestRow();
      var time = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
      if (JSON.stringify(before) === JSON.stringify(after)) {
        show("none", "Nothing new from BPI",
          "BPI has not posted a newer rate. The page already shows its latest one (BPI as of " +
          (after.as_of || after.date) + "). Checked at " + time + ".");
        return;
      }
      await refreshPage();
      if (before && before.date !== after.date) {
        show("ok", "Today's rate is in",
          "Student Rate " + peso(student(after)) + " (BPI selling " + peso(after.selling) + "). Checked at " + time + ".");
      } else if (before && student(before) === student(after)) {
        show("none", "Nothing new from BPI",
          "BPI posted a new time stamp (" + (after.as_of || after.date) + ") but the rate is the same: Student Rate " +
          peso(student(after)) + ". Checked at " + time + ".");
      } else {
        show("ok", "New rate found",
          "Student Rate " + (before ? peso(student(before)) + " to " : "") + peso(student(after)) +
          " (BPI selling " + peso(after.selling) + "). Checked at " + time + ".");
      }
    } catch (e) {
      if (e.status === 401 || e.status === 403 || e.status === 404) {
        show("error", "GitHub did not accept your token",
          "Make sure it can access this repository with Actions: read and write. Paste a new token below.");
        setup.open = true;
      } else if (e.status === 422) {
        show("error", "The scan could not be started",
          "Check that .github/workflows/" + WORKFLOW + " has a workflow_dispatch trigger.");
      } else {
        show("error", "Something went wrong", e.message || String(e));
      }
    } finally {
      btn.disabled = false;
    }
  }

  btn.addEventListener("click", scan);
  async function saveToken() {
    var v = input.value.trim();
    if (!v) return;
    var old = token;
    token = v;
    saveBtn.disabled = true;
    try {
      var r = await gh("/actions/workflows/" + WORKFLOW);
      if (!r.ok) throw httpError(r.status);
      setToken(v);
      input.value = "";
      setup.open = false;
      show("ok", "Token saved", "Now click Scan BPI for a new rate.");
    } catch (e) {
      token = old;
      show("error", "That token did not work",
        "Check you copied all of it and that it has Actions: read and write for this repository.");
    } finally {
      saveBtn.disabled = false;
    }
  }
  saveBtn.addEventListener("click", saveToken);
  input.addEventListener("keydown", function (e) { if (e.key === "Enter") saveToken(); });
  forget.addEventListener("click", function (e) {
    e.preventDefault();
    setToken("");
    show("none", "Token removed", "This device will ask for a token again next time.");
  });
})();
"""


def render_page(history):
    latest = history[-1]
    prev = history[-2] if len(history) > 1 else None
    checked = datetime.fromisoformat(latest["checked"]).strftime("%a, %b %d, %Y %I:%M %p")
    as_of = html.escape(latest.get("as_of") or latest["date"])

    body_rows = "\n".join(
        f'<tr><td>{nice_date(h["date"])}</td><td>{h["selling"]:.2f}</td>'
        f'<td class="rate">{our_rate(h):.2f}</td></tr>'
        for h in reversed(history[-TABLE_ROWS:])
    )

    scan_js = (SCAN_JS.replace("__REPO__", REPO)
               .replace("__WORKFLOW__", WORKFLOW_FILE)
               .replace("__BRANCH__", BRANCH)
               .replace("__MARKUP__", repr(MARKUP)))

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Daily USD Rate</title>
<style>{CSS}</style>
</head>
<body>
<main>
  <h1>Daily USD rate</h1>
  <p class="sub">Reference rate for student fees: BPI selling rate + PHP {markup_of(latest):.2f}</p>

  <section class="scan">
    <div class="scan-row">
      <button id="scan-btn" type="button">Scan BPI for a new rate</button>
      <span class="muted">Checks BPI's forex page now</span>
    </div>
    <div id="scan-status" class="status" role="status" aria-live="polite" hidden></div>
    <details id="token-setup" class="setup">
      <summary>One-time setup: GitHub token</summary>
      <ol>
        <li>Open <a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">GitHub's new token page</a>.</li>
        <li>Name it "BPI rate page" and choose the longest expiry offered.</li>
        <li>Under Repository access, choose Only select repositories, then pick {html.escape(REPO)}.</li>
        <li>Under Repository permissions, set Actions to Read and write, and Contents to Read-only.</li>
        <li>Click Generate token, copy it, and paste it below. It stays in this browser only.</li>
      </ol>
      <div class="token-row">
        <input id="token-input" type="password" autocomplete="off" placeholder="Paste token here" aria-label="GitHub token">
        <button id="token-save" type="button" class="secondary">Save token</button>
      </div>
    </details>
    <a href="#" id="token-forget" hidden>Forget the saved token on this device</a>
  </section>

  <div id="live">
  <div class="tiles">
    <div class="tile">
      <div class="label">Bank Selling</div>
      <div class="value">PHP {latest["selling"]:.2f}</div>
      <div class="chg">{change_html(latest, prev, lambda r: r["selling"])}</div>
      <div class="hint">What you pay BPI for USD</div>
    </div>
    <div class="tile main">
      <div class="label">Student Rate</div>
      <div class="value">PHP {our_rate(latest):.2f}</div>
      <div class="chg">{change_html(latest, prev, our_rate)}</div>
      <div class="hint">What to charge and announce to applicants</div>
    </div>
  </div>
  <p class="muted" style="margin:10px 2px 0">Snapshot taken {checked} (Manila time).
    BPI rate as of {as_of}.</p>

  <h2>Last {min(len(history), TABLE_ROWS)} days</h2>
  <div class="card">{chart_svg(history)}</div>

  <h2>History</h2>
  <div class="card">
    <table>
      <thead><tr><th>Date</th><th>Bank Selling</th><th>Student Rate</th></tr></thead>
      <tbody>
{body_rows}
      </tbody>
    </table>
  </div>

  <footer>
    BPI rates are indicative and may change without notice. Source:
    <a href="{BPI_URL}">BPI foreign exchange rates</a>.
  </footer>
  </div>
</main>
<script>{scan_js}</script>
</body>
</html>
"""


# -------------------------------------------------------------------- main
def take_snapshot(history, today, html_file=None):
    """Fetch BPI's rate and record it as the reference rate for `today`."""
    page_html = Path(html_file).read_text(encoding="utf-8") if html_file else fetch_html()
    as_of, _bpi_date, buying, selling = parse_usd(page_html)
    entry = {
        "date": today,  # the day this snapshot is the reference for
        "as_of": as_of,  # when BPI says its own rate was set
        "buying": buying,
        "selling": selling,
        "markup": MARKUP,
        "our_rate": round(selling + MARKUP, 2),
        "checked": datetime.now(TZ).isoformat(timespec="seconds"),  # snapshot time
    }
    print(
        f"{today}: BPI selling {selling:.2f} + {MARKUP:.2f} = student rate "
        f"{entry['our_rate']:.2f} (BPI as of {as_of or 'time not shown'})"
    )
    return update_history(history, entry)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--html-file", help="read BPI HTML from this file instead of fetching")
    parser.add_argument("--force", action="store_true",
                        help="take a new snapshot even if today's was already taken")
    args = parser.parse_args()

    now = datetime.now(TZ)
    today = now.strftime("%Y-%m-%d")
    history = load_history()
    have_today = any(h["date"] == today for h in history)
    weekend = now.weekday() >= 5

    # The first run of a business day takes the snapshot. Later runs that day
    # replace it only if BPI has posted a newer rate (its "as of" time changed).
    if args.force or not history or (not have_today and not weekend):
        history = take_snapshot(history, today, args.html_file)
    elif have_today:
        try:
            page_html = (Path(args.html_file).read_text(encoding="utf-8")
                         if args.html_file else fetch_html())
            new_as_of = parse_usd(page_html)[0]
            old_as_of = next(h for h in history if h["date"] == today).get("as_of")
            if new_as_of and new_as_of != old_as_of:
                print(f"BPI posted a newer rate ({old_as_of} -> {new_as_of}) - updating.")
                history = take_snapshot(history, today, args.html_file)
            else:
                print(f"Snapshot for {today} is current (BPI as of {old_as_of}) - keeping it.")
        except Exception as exc:
            print(f"Could not re-check BPI ({exc}) - keeping today's snapshot.", file=sys.stderr)
    else:
        print("Weekend - no new snapshot, keeping the last one.")

    DOCS.mkdir(exist_ok=True)
    HISTORY_FILE.write_text(json.dumps(history, indent=2) + "\n", encoding="utf-8")
    PAGE_FILE.write_text(render_page(history), encoding="utf-8")
    print(f"History rows: {len(history)}. Wrote {PAGE_FILE.name} and {HISTORY_FILE.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
