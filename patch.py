#!/usr/bin/env python3
"""
patch.py — remove the chart card header from the Pending tab.

What it changes
---------------
templates/index.html — in loadMonitor(), replaces the monitor-body
template so it no longer renders:

  • the "📈 Total pending — all niches" title row
  • the "9015 pending now" pill
  • the min/max/timestamp meta row under the chart
  • the SVG line chart

It keeps:

  • the 3 summary cards (Pending now / 1h ago / 2h ago)
  • the "Latest run: ..." line
  • the drifts list (before → after with exact times)
  • the loss events section above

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
# Anchors inside the loadMonitor() chart-render block.
#
# START = "    // ---- Aggregate trend chart ----"  (or the chart block)
# END   = "  } catch (e) {"   (the catch at the end of loadMonitor)
#
# We replace everything between START and END with a minimal block
# that only renders the drifts list (or "no points yet" message).
# ------------------------------------------------------------------
START_ANCHOR = "    // ---- Aggregate trend chart ----"
END_ANCHOR   = "  } catch (e) {"

# Fallback anchor if the chart block has been renamed
ALT_START = "    // ---- Drift chart ----"

REPLACEMENT = r'''    // ---- Drifts list (no chart header) ----
    if (!pts.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.</div>`;
      return;
    }

    // Compute drifts between consecutive snapshot runs
    const drifts = [];
    for (let i = 1; i < pts.length; i++) {
      const diff = pts[i].pending - pts[i - 1].pending;
      if (diff !== 0) {
        drifts.push({
          from: pts[i - 1].t,
          to: pts[i].t,
          before: pts[i - 1].pending,
          after: pts[i].pending,
          diff,
        });
      }
    }

    if (!drifts.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">${pts.length} snapshot(s) recorded · no drift between runs yet.</div>`;
      return;
    }

    $("monitor-body").innerHTML = `
      <div class="card" style="margin-bottom:16px">
        <div class="top">
          <div class="name">Drifts (${drifts.length})</div>
          <span class="pill ${drifts[drifts.length - 1].diff > 0 ? "staging" : "direct"}">
            ${drifts[drifts.length - 1].diff > 0 ? "+" : ""}${drifts[drifts.length - 1].diff}
          </span>
        </div>
        ${drifts.slice(-20).reverse().map(dr => {
          const color = dr.diff > 0 ? "var(--warn-soft)" : "var(--ok-soft)";
          return `
          <div style="display:flex;justify-content:space-between;gap:8px;
                      padding:6px 10px;background:var(--panel2);
                      border-radius:6px;margin-bottom:4px;font-size:0.78rem">
            <span style="color:${color};font-weight:700">
              ${dr.diff > 0 ? "+" : ""}${dr.diff}
            </span>
            <span style="color:var(--muted);font-size:0.72rem;text-align:right">
              ${esc(fmtDate(dr.from))}<br>→ ${esc(fmtDate(dr.to))}
            </span>
            <span style="color:var(--muted-2);font-size:0.72rem">
              ${dr.before} → ${dr.after}
            </span>
          </div>`;
        }).join("")}
      </div>
    `;
'''


def main():
    print("=" * 60)
    print("🔧  patch.py — remove chart header from Pending tab")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)

    # Idempotency sentinel
    if "Drifts list (no chart header)" in html:
        ok("Already patched — nothing to do")
        return

    start = html.find(START_ANCHOR)
    if start == -1:
        start = html.find(ALT_START)
    if start == -1:
        fail(
            f"Could not find chart block anchor. Looked for:\n"
            f"  {START_ANCHOR!r}\n  {ALT_START!r}"
        )

    end = html.find(END_ANCHOR, start)
    if end == -1:
        fail(f"Could not find end anchor: {END_ANCHOR!r}")

    new_html = html[:start] + REPLACEMENT + "\n" + html[end:]
    write(INDEX_HTML, new_html)
    ok("removed chart header + SVG, kept drifts list")

    print("=" * 60)
    print("✅  Done.")
    print()
    print("Next:")
    print("  1. git add templates/index.html && git commit && git push")
    print("  2. Vercel Ready → hard reload")
    print("  3. Pending tab now shows only:")
    print("       [Pending now] [Pending 1h ago] [Pending 2h ago]")
    print("       Latest run: ...")
    print("       Drifts (N) — before → after rows")
    print("=" * 60)


if __name__ == "__main__":
    main()