#!/usr/bin/env python3
"""
patch.py — Pending tab: relative-time "last snapshot" instead of fixed 1h/2h.

What it changes
---------------
templates/index.html — replaces the 3-card summary (now / 1h / 2h) with:

  • Pending now         — live from /api/summary
  • Last snapshot       — the total saved at the most recent /api/cron/snapshot
                          run, with a relative time ("run 20 min ago",
                          "run 1h 5m ago", "run 2d 3h ago")
  • Drift vs last run   — delta between latest snapshot and previous one

The monitor-last line gets folded into the "Last snapshot" card so
there's no duplicated timestamp.

No backend change.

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
# Anchors: replace from "// ---- Summary cards ----" to the start of
# "// ---- Drifts list" (or the chart block, whichever exists).
# ------------------------------------------------------------------
START = "    // ---- Summary cards ----"
END_CANDIDATES = [
    "    // ---- Drifts list (no chart header) ----",
    "    // ---- Aggregate trend chart ----",
    "    // ---- Drift chart ----",
    "    // ---- Loss events block ----",
]

NEW_BLOCK = r'''    // ---- Summary cards ----
    const totalPendingNow = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestPt = pts.length ? pts[pts.length - 1] : null;
    const prevPt   = pts.length >= 2 ? pts[pts.length - 2] : null;

    // Relative time helper: "just now", "5 min ago", "1h 5m ago", "2d 3h ago"
    function relTime(iso) {
      if (!iso) return "";
      const ms = Date.now() - new Date(iso).getTime();
      if (ms < 0) return "in the future";
      const s = Math.floor(ms / 1000);
      if (s < 60) return "just now";
      const m = Math.floor(s / 60);
      if (m < 60) return `${m} min ago`;
      const h = Math.floor(m / 60);
      const rm = m % 60;
      if (h < 24) return rm ? `${h}h ${rm}m ago` : `${h}h ago`;
      const d = Math.floor(h / 24);
      const rh = h % 24;
      return rh ? `${d}d ${rh}h ago` : `${d}d ago`;
    }

    // Delta between the last two snapshot runs
    let drift = null;
    if (latestPt && prevPt) {
      drift = latestPt.pending - prevPt.pending;
    }
    const driftColor = drift == null ? "var(--muted)"
                     : drift > 0 ? "var(--warn-soft)"
                     : drift < 0 ? "var(--ok-soft)"
                     : "var(--muted)";
    const driftText = drift == null ? "—"
                    : (drift > 0 ? "+" : "") + drift;

    // "Last snapshot" card values
    const lastVal = latestPt ? latestPt.pending : "—";
    const lastSub = latestPt
      ? `run ${relTime(latestPt.t)}<br><span style="color:var(--muted-2);font-size:0.66rem">${esc(fmtDate(latestPt.t))}</span>`
      : "no snapshot yet";

    $("monitor-summary").innerHTML = `
      <div class="stat">
        <strong>${totalPendingNow}</strong>
        <span>Pending now</span>
      </div>
      <div class="stat">
        <strong>${lastVal}</strong>
        <span>Last snapshot<br><small style="color:var(--accent2);font-weight:600;font-size:0.68rem">${lastSub}</small></span>
      </div>
      <div class="stat">
        <strong style="color:${driftColor}">${driftText}</strong>
        <span>Drift vs prev run</span>
      </div>
    `;

    // Update the "latest run" line to relative time
    $("monitor-last").innerHTML = latestPt
      ? `Latest snapshot <b style="color:var(--accent2)">${relTime(latestPt.t)}</b> ·
         ${esc(fmtDate(latestPt.t))} ·
         total <b>${latestPt.pending}</b> ·
         ${pts.length} point(s) in window`
      : `No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.`;

'''


def main():
    print("=" * 60)
    print("🔧  patch.py — relative-time 'last snapshot' card")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)

    # Idempotent sentinel
    if "function relTime(" in html and "run ${relTime(" in html:
        ok("Already patched — nothing to do")
        return

    if START not in html:
        fail(f"Could not find start anchor: {START!r}")

    start = html.find(START)

    # Find the earliest END anchor after start
    end = -1
    for cand in END_CANDIDATES:
        idx = html.find(cand, start)
        if idx != -1 and (end == -1 or idx < end):
            end = idx

    if end == -1:
        fail(
            "Could not find any end anchor after the summary block. "
            "Looked for:\n  " + "\n  ".join(END_CANDIDATES)
        )

    new_html = html[:start] + NEW_BLOCK + html[end:]
    write(INDEX_HTML, new_html)
    ok("replaced 3-card summary with relative-time 'last snapshot'")

    print("=" * 60)
    print("✅  Done.")
    print()
    print("Next:")
    print("  1. git add templates/index.html && git commit && git push")
    print("  2. Vercel Ready → hard reload")
    print("  3. Cards now show:")
    print("       Pending now | Last snapshot (run X min ago) | Drift vs prev run")
    print("  4. The 'Latest run' line shows the relative time too.")
    print("  5. As cron runs, relTime updates on each page load.")
    print("=" * 60)


if __name__ == "__main__":
    main()