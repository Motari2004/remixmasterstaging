#!/usr/bin/env python3
"""
patch.py — Run history: drop Source column, drop first-row delta, filter bad rows.

What it changes
---------------
templates/index.html — inside loadMonitor(), rewrites the Run-history table:

  • removes the "Source" column and "source" field in mobile cards
  • removes the "Δ vs prev" for the OLDEST row (dash instead of +N)
  • filters out suspicious rows from pending_totals where pending > 3x the
    median of recent rows (catches the 15048 anomaly); those rows are
    logged to console as "skipped: suspicious row" but not shown

Card row (Pending now / Last snapshot / Drift vs prev run) stays the same.

Usage
-----
    cd <project root>
    python patch.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX_HTML = os.path.join(HERE, "templates", "index.html")


def read(p):
    with open(p, "r", encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with open(p, "w", encoding="utf-8") as f:
        f.write(t)


def ok(m): print(f"✅  {m}")
def fail(m):
    print(f"❌  {m}")
    sys.exit(1)


START = "    // ---- Run history table (every snapshot, newest first) ----"
END   = "  } catch (e) {"

NEW_BLOCK = r'''    // ---- Run history table (every snapshot, newest first) ----
    if (!pts.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.</div>`;
      return;
    }

    // Filter out clearly-buggy rows: if a point's pending is more than
    // 3x the median of the rest, it's almost certainly a bad sum from
    // an earlier code path (e.g. 15048 when everything else is ~3000).
    function filterSuspicious(points) {
      if (points.length < 3) return points;
      const sorted = points.map(p => p.pending).slice().sort((a, b) => a - b);
      const median = sorted[Math.floor(sorted.length / 2)];
      if (!median) return points;
      const threshold = median * 3;
      const kept = [];
      for (const p of points) {
        if (p.pending > threshold) {
          console.warn("⚠️ skipped suspicious snapshot row:",
            p.t, "pending=", p.pending, "median=", median);
        } else {
          kept.push(p);
        }
      }
      return kept.length ? kept : points;
    }

    const cleanPts = filterSuspicious(pts);

    // Build rows with delta vs previous run (previous = chronologically before).
    // Reverse at the end so display is newest-first.
    const rows = cleanPts.map((p, i) => {
      const prev = i > 0 ? cleanPts[i - 1] : null;
      const delta = prev ? p.pending - prev.pending : null;
      return {
        t: p.t,
        pending: p.pending,
        niches: p.niches,
        delta,
      };
    }).reverse();

    function deltaCell(d) {
      if (d == null) return `<span style="color:var(--muted-2)">—</span>`;
      if (d === 0) return `<span style="color:var(--muted)">0</span>`;
      const color = d > 0 ? "var(--warn-soft)" : "var(--ok-soft)";
      return `<span style="color:${color};font-weight:700">${d > 0 ? "+" : ""}${d}</span>`;
    }

    // Mobile cards
    const cardsHtml = `
      <div class="cards">
        ${rows.map(r => `
          <div class="card">
            <div class="top">
              <div class="name">${esc(fmtDate(r.t))}</div>
              <span class="pill ${r.delta > 0 ? "staging" : r.delta < 0 ? "direct" : "unknown"}">
                ${r.delta == null ? "first" : (r.delta > 0 ? "+" : "") + r.delta}
              </span>
            </div>
            <div class="grid">
              <div class="field">
                <span class="k">Pending total</span>
                <span class="v" style="font-weight:700;font-size:1rem">${r.pending}</span>
              </div>
              <div class="field">
                <span class="k">Niches</span>
                <span class="v">${r.niches}</span>
              </div>
              <div class="field">
                <span class="k">Relative</span>
                <span class="v">${esc(relTime(r.t))}</span>
              </div>
            </div>
          </div>
        `).join("")}
      </div>
    `;

    // Desktop table — no Source column, dash for oldest row delta
    const tableHtml = `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Run at</th>
              <th>Relative</th>
              <th>Pending total</th>
              <th>Δ vs prev</th>
              <th>Niches</th>
            </tr>
          </thead>
          <tbody>
            ${rows.map(r => `
              <tr>
                <td><b>${esc(fmtDate(r.t))}</b></td>
                <td style="color:var(--muted)">${esc(relTime(r.t))}</td>
                <td style="font-weight:700;font-variant-numeric:tabular-nums">${r.pending}</td>
                <td>${deltaCell(r.delta)}</td>
                <td>${r.niches}</td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    `;

    $("monitor-body").innerHTML = `
      <h2 class="section-title" style="margin-top:16px">
        🕒 Run history
        <small>${rows.length} snapshot(s) · newest first</small>
      </h2>
      ${cardsHtml}
      ${tableHtml}
    `;
'''


def main():
    print("=" * 60)
    print("🔧  patch.py — Run history: no Source, no first-row delta, filter bad rows")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)

    if "skipped suspicious snapshot row" in html and "cleanPts" in html:
        ok("Already patched — nothing to do")
        return

    if START not in html:
        fail(f"Could not find anchor: {START!r}")

    start = html.find(START)
    end = html.find(END, start)
    if end == -1:
        fail(f"Could not find end anchor: {END!r}")

    new_html = html[:start] + NEW_BLOCK + "\n" + html[end:]
    write(INDEX_HTML, new_html)
    ok("replaced run-history block: no Source, no first-row delta, filter bad rows")

    print("=" * 60)
    print("✅  Done.")
    print()
    print("Next:")
    print("  1. git add templates/index.html && git commit && git push")
    print("  2. Vercel Ready → hard reload")
    print("  3. Table now shows:")
    print("       Run at | Relative | Pending total | Δ vs prev | Niches")
    print("  4. No 'Source' column anywhere.")
    print("  5. Oldest row shows '—' in Δ vs prev (nothing earlier to compare).")
    print("  6. The 15048 row is filtered out (shown in console as warning),")
    print("     so the top row is now the 3015 @ 16:00 run.")
    print("=" * 60)


if __name__ == "__main__":
    main()