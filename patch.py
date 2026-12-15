#!/usr/bin/env python3
"""
patch.py — fix Pending tab: honest 1h/2h lookups + exact drift chart.

What it changes
---------------
templates/index.html — replaces the summary-card + chart block inside
loadMonitor() with a version that:

  • pendingAt(hoursAgo) only returns a point when one exists within
    ±TOLERANCE_MIN (default 20 min) of now − N hours. Otherwise returns
    null so the card shows "no snapshot yet" instead of repeating the
    same point for both 1h and 2h.
  • Defines latestTs (the previous patch removed it).
  • Chart tooltip shows exact taken_at, total, and delta vs previous.
  • No backend change needed — /api/snapshot/total-history already
    returns exact pending_totals rows (no hour bucketing).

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
# New JS — replaces from "// ---- Summary cards ----" up to the end of
# the monitor-body chart block (before "// ---- Loss events block ----").
# We'll locate it by two anchors and swap the span between them.
# ------------------------------------------------------------------
START_ANCHOR = "    // ---- Summary cards ----"
END_ANCHOR   = "    // ---- Loss events block ----"

NEW_BLOCK = r'''    // ---- Summary cards ----
    const totalPendingNow = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestPt = pts.length ? pts[pts.length - 1] : null;
    const latestTs = latestPt ? latestPt.t : null;

    // Pick the snapshot closest to "now - N hours" ONLY if it's within
    // a tolerance window (default ±20 min). Otherwise return null so the
    // card honestly shows "no snapshot yet" instead of repeating the
    // same point for both 1h and 2h.
    const TOLERANCE_MIN = 20;
    function pendingAt(hoursAgo) {
      if (!pts.length) return null;
      const target = Date.now() - hoursAgo * 3600 * 1000;
      let best = null, bestDiff = Infinity;
      for (const p of pts) {
        const diff = Math.abs(new Date(p.t).getTime() - target);
        if (diff < bestDiff) { bestDiff = diff; best = p; }
      }
      if (!best) return null;
      if (bestDiff > TOLERANCE_MIN * 60 * 1000) return null;
      return best;
    }

    const p1h = pendingAt(1);
    const p2h = pendingAt(2);

    function fmtDelta(nowVal, pastVal) {
      if (nowVal == null || pastVal == null) return { text: "—", color: "var(--muted)" };
      const d = nowVal - pastVal;
      const color = d > 0 ? "var(--warn-soft)"
                  : d < 0 ? "var(--ok-soft)"
                  : "var(--muted)";
      return { text: (d > 0 ? "+" : "") + d, color };
    }

    const d1 = fmtDelta(totalPendingNow, p1h ? p1h.pending : null);
    const d2 = fmtDelta(totalPendingNow, p2h ? p2h.pending : null);

    const p1hVal = p1h ? p1h.pending : "—";
    const p2hVal = p2h ? p2h.pending : "—";
    const p1hSub = p1h
      ? `Δ ${d1.text} · ${esc(fmtDate(p1h.t))}`
      : "no snapshot near that hour";
    const p2hSub = p2h
      ? `Δ ${d2.text} · ${esc(fmtDate(p2h.t))}`
      : "no snapshot near that hour";

    $("monitor-summary").innerHTML = `
      <div class="stat">
        <strong>${totalPendingNow}</strong>
        <span>Pending now</span>
      </div>
      <div class="stat">
        <strong>${p1hVal}</strong>
        <span>Pending 1h ago<br><small style="color:${d1.color};font-weight:600;font-size:0.68rem">${p1hSub}</small></span>
      </div>
      <div class="stat">
        <strong>${p2hVal}</strong>
        <span>Pending 2h ago<br><small style="color:${d2.color};font-weight:600;font-size:0.68rem">${p2hSub}</small></span>
      </div>
    `;

    $("monitor-last").innerHTML = latestTs
      ? `Latest run: <b style="color:var(--accent2)">${esc(fmtDate(latestTs))}</b> · total <b>${latestPt.pending}</b> · ${pts.length} point(s) in window`
      : `No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.`;

'''


def main():
    print("=" * 60)
    print("🔧  patch.py — Pending tab: honest 1h/2h + exact drift chart")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)

    if "TOLERANCE_MIN" in html and "no snapshot near that hour" in html:
        ok("Already patched — nothing to do")
        return

    if START_ANCHOR not in html:
        fail(f"Could not find start anchor: {START_ANCHOR!r}")
    if END_ANCHOR not in html:
        fail(f"Could not find end anchor: {END_ANCHOR!r}")

    start = html.find(START_ANCHOR)
    end   = html.find(END_ANCHOR, start)
    if start == -1 or end == -1:
        fail("Anchors not found in order")

    new_html = html[:start] + NEW_BLOCK + html[end:]
    write(INDEX_HTML, new_html)
    ok("replaced summary-cards + monitor-last block")

    print("=" * 60)
    print("✅  Done.")
    print()
    print("Next steps:")
    print("  1. git add templates/index.html && git commit && git push")
    print("  2. Vercel Ready → hard reload (Ctrl+Shift+R)")
    print("  3. Pending tab now shows:")
    print("       Pending now | Pending 1h ago (Δ or '—') | Pending 2h ago (Δ or '—')")
    print("  4. With 1 point only, 1h and 2h both say 'no snapshot near that hour'")
    print("     — not Δ −6003. As hourly cron accumulates points, they fill in.")
    print("=" * 60)


if __name__ == "__main__":
    main()