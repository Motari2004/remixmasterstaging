#!/usr/bin/env python3
"""
patch.py — Run history table (no Source, no first-row delta, filter bad rows)
           + fix unresolvedLosses ReferenceError in loss-events block.

Works against the current templates/index.html that has:
  "// ---- Drifts list (no chart header) ----"
  and references ${unresolvedLosses} without defining it.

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


# ------------------------------------------------------------------
# Part A — fix unresolvedLosses bug in the loss-events block
# ------------------------------------------------------------------
OLD_LOSS_HEADER = '''      $("monitor-losses").innerHTML = `
        <h2 class="section-title" style="margin-top:16px">
          ⚠️ Unexplained loss events
          <small>${lossRows.length} event(s), ${unresolvedLosses} unresolved</small>
        </h2>'''

NEW_LOSS_HEADER = '''      $("monitor-losses").innerHTML = `
        <h2 class="section-title" style="margin-top:16px">
          ⚠️ Unexplained loss events
          <small>${lossRows.length} event(s), ${lossRows.filter(l => !l.resolved).length} unresolved</small>
        </h2>'''


# ------------------------------------------------------------------
# Part B — replace the drifts-list block with the Run-history table
# ------------------------------------------------------------------
START = "    // ---- Drifts list (no chart header) ----"
END   = "  } catch (e) {\n    $(\"monitor-body\").innerHTML ="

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

    const rows = cleanPts.map((p, i) => {
      const prev = i > 0 ? cleanPts[i - 1] : null;
      const delta = prev ? p.pending - prev.pending : null;
      return {
        t: p.t,
        pending: p.pending,
        niches: p.niches,
        delta,
      };
    }).reverse();   // newest first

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
    print("🔧  patch.py — Run history table + loss-events bug fix")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)
    changes = 0

    # --- Part A: fix unresolvedLosses bug ---
    if OLD_LOSS_HEADER in html:
        html = html.replace(OLD_LOSS_HEADER, NEW_LOSS_HEADER, 1)
        ok("fixed unresolvedLosses ReferenceError in loss-events block")
        changes += 1
    elif "lossRows.filter(l => !l.resolved).length" in html:
        ok("loss-events block already fixed — skipping")
    else:
        # Not present (maybe already fixed, or loss block missing) — not fatal
        ok("loss-events block not matched — skipping fix (may already be OK)")

    # --- Part B: replace drifts-list with Run history table ---
    if "🕒 Run history" in html and "filterSuspicious" in html:
        ok("Run history already present — skipping")
    else:
        if START not in html:
            fail(
                "Could not find anchor:\n  " + START + "\n"
                "Please confirm templates/index.html contains the Drifts list block."
            )

        start = html.find(START)
        end = html.find(END, start)
        if end == -1:
            fail(
                "Could not find end anchor:\n  " + END + "\n"
                "Look for: `  } catch (e) {` followed by `$(\"monitor-body\").innerHTML =`"
            )

        html = html[:start] + NEW_BLOCK + html[end:]
        ok("replaced drifts-list with Run-history table")
        changes += 1

    if changes == 0:
        ok("Nothing to do — file already patched")
    else:
        write(INDEX_HTML, html)
        print("=" * 60)
        print(f"✅  Done. {changes} change(s) applied.")
        print()
        print("Next:")
        print("  1. git add templates/index.html")
        print("  2. git commit -m 'Run history table + fix loss events bug'")
        print("  3. git push origin main")
        print("  4. Vercel Ready → hard reload (Ctrl+Shift+R)")
        print("  5. Pending tab now shows:")
        print("       Cards: Pending now | Last snapshot (rel time) | Drift vs prev run")
        print("       Table: Run at | Relative | Pending total | Δ vs prev | Niches")
        print("     (no Source column, oldest row shows '—' delta, 15048 row filtered out)")
        print("=" * 60)


if __name__ == "__main__":
    main()