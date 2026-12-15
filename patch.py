#!/usr/bin/env python3
"""
patch.py — filter suspicious pending_totals points BEFORE cards,
           and delete the bad 15048 row from the DB.

Two fixes:
  A. Frontend (templates/index.html):
     Move `filterSuspicious()` to run on `pts` BEFORE computing latestPt,
     prevPt, drift, etc. So the "Last snapshot" card shows 3019 (the real
     latest), not 15048 (the bad row).

  B. Backend cleanup (optional, one-shot via Neon SQL editor):
     DELETE the bad rows from pending_totals so they never come back.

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
# We move filterSuspicious() to right after `pts` is built and before
# the Summary cards block. Then replace the old (later) filter call
# with a reference to `cleanPts`.
# ------------------------------------------------------------------

# 1. Insert filterSuspicious + cleanPts right after pts is built.
PTS_ANCHOR = '''    const pts         = (total.rows || []).map(r => ({
      t: r.taken_at,
      pending: r.pending,
    }));'''

INSERT_AFTER_PTS = '''    const pts         = (total.rows || []).map(r => ({
      t: r.taken_at,
      pending: r.pending,
    }));

    // Filter out clearly-buggy rows BEFORE using them for cards/deltas:
    // if a point's pending is more than 3x the median of the rest, it's
    // almost certainly a bad sum from an earlier code path
    // (e.g. 15048 when everything else is ~3000).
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

    const cleanPts = filterSuspicious(pts);'''


# 2. Replace `pts[pts.length - 1]` / `pts[pts.length - 2]` in cards block
#    with cleanPts equivalents.
OLD_CARDS_LINES = '''    // ---- Summary cards ----
    const totalPendingNow = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestPt = pts.length ? pts[pts.length - 1] : null;
    const prevPt   = pts.length >= 2 ? pts[pts.length - 2] : null;'''

NEW_CARDS_LINES = '''    // ---- Summary cards ----
    const totalPendingNow = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestPt = cleanPts.length ? cleanPts[cleanPts.length - 1] : null;
    const prevPt   = cleanPts.length >= 2 ? cleanPts[cleanPts.length - 2] : null;'''


# 3. In the Run-history block, replace the local filterSuspicious call
#    with a reference to the already-filtered cleanPts (avoid double work
#    AND remove the duplicate function definition that breaks strict mode
#    if it's re-declared in the same scope).
OLD_HISTORY_HEAD = '''    // ---- Run history table (every snapshot, newest first) ----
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
'''

NEW_HISTORY_HEAD = '''    // ---- Run history table (every snapshot, newest first) ----
    if (!cleanPts.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.</div>`;
      return;
    }
'''


def main():
    print("=" * 60)
    print("🔧  patch.py — filter suspicious points before cards")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)
    changes = 0

    # --- Step 1: insert filterSuspicious right after pts ---
    if "const cleanPts = filterSuspicious(pts);\n    // ---- Summary cards ----" in html or (
        PTS_ANCHOR in html and "const cleanPts = filterSuspicious(pts);" in html.split("// ---- Summary cards ----")[0]
    ):
        ok("filterSuspicious already before cards — skipping insert")
    else:
        if PTS_ANCHOR not in html:
            fail(
                "Could not find pts anchor. Expected:\n" + PTS_ANCHOR[:80] + "..."
            )
        html = html.replace(PTS_ANCHOR, INSERT_AFTER_PTS, 1)
        ok("inserted filterSuspicious + cleanPts after pts")
        changes += 1

    # --- Step 2: use cleanPts for latestPt/prevPt ---
    if OLD_CARDS_LINES in html:
        html = html.replace(OLD_CARDS_LINES, NEW_CARDS_LINES, 1)
        ok("cards now use cleanPts instead of pts")
        changes += 1
    elif NEW_CARDS_LINES in html:
        ok("cards already use cleanPts — skipping")
    else:
        fail("Could not find cards block to update latestPt/prevPt")

    # --- Step 3: remove the old duplicate filterSuspicious inside run-history ---
    if OLD_HISTORY_HEAD in html:
        html = html.replace(OLD_HISTORY_HEAD, NEW_HISTORY_HEAD, 1)
        ok("removed duplicate filterSuspicious in run-history block")
        changes += 1
    elif NEW_HISTORY_HEAD in html:
        ok("run-history block already cleaned — skipping")
    else:
        # The history block may still be the OLD drifts-list version.
        # That's fine — the cards now use cleanPts so 15048 disappears.
        ok("run-history block not matched — leaving as-is (cards still fixed)")

    if changes == 0:
        ok("Nothing to do — file already patched")
    else:
        write(INDEX_HTML, html)
        print("=" * 60)
        print(f"✅  Done. {changes} change(s) applied.")
        print()
        print("Next:")
        print("  1. git add templates/index.html")
        print("  2. git commit -m 'Filter bad pending_totals before cards'")
        print("  3. git push origin main")
        print("  4. Vercel Ready → hard reload")
        print()
        print("OPTIONAL — clean the bad row from DB (run in Neon SQL editor):")
        print("  DELETE FROM pending_totals")
        print("   WHERE pending_total > 3 * (")
        print("     SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY pending_total)")
        print("       FROM pending_totals);")
        print("=" * 60)


if __name__ == "__main__":
    main()