#!/usr/bin/env python3
"""
patch.py — backend: pending_totals + record_pending_total + total-history

What it does to app.py
----------------------
1. init_schema()
   Adds CREATE TABLE IF NOT EXISTS for pending_totals and
   staging_loss_events (so a fresh DB works, and so dropped tables
   get recreated on next cold start).

2. Adds record_pending_total(source="cron") helper that sums pending
   across all buffer niches and inserts one pending_totals row with
   the exact timestamp.

3. /api/cron/snapshot
   Calls record_pending_total() after the per-niche snapshot loop and
   includes "total": {...} in the JSON response.

4. /api/snapshot/total-history
   Rewrites the query to read from pending_totals (exact points, no
   hour bucketing). Keeps a "pending" alias of pending_total so the
   current templates/index.html continues to work without changes.

Usage
-----
    cd <project root>
    python patch.py
    git add app.py
    git commit -m "Backend: pending_totals + record_pending_total + total-history"
    git push origin main
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP_PY = os.path.join(HERE, "app.py")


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
# 1) init_schema DDL additions
# ------------------------------------------------------------------
PENDING_TOTALS_DDL = '''
        cur.execute("""
            CREATE TABLE IF NOT EXISTS pending_totals (
                id            BIGSERIAL PRIMARY KEY,
                pending_total INT NOT NULL,
                niche_count   INT NOT NULL DEFAULT 0,
                source        TEXT NOT NULL DEFAULT 'cron',
                taken_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_pending_totals_time
              ON pending_totals (taken_at DESC)
        """)
'''

LOSS_EVENTS_DDL = '''
        cur.execute("""
            CREATE TABLE IF NOT EXISTS staging_loss_events (
                id              BIGSERIAL PRIMARY KEY,
                niche           TEXT NOT NULL,
                prev_pending    INT NOT NULL DEFAULT 0,
                curr_pending    INT NOT NULL DEFAULT 0,
                loss            INT NOT NULL DEFAULT 0,
                detected_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved        BOOLEAN NOT NULL DEFAULT FALSE,
                note            TEXT
            )
        """)
'''


# ------------------------------------------------------------------
# 2) record_pending_total helper
# ------------------------------------------------------------------
RECORD_PENDING_TOTAL = '''

def record_pending_total(source="cron"):
    """
    Sum pending across ALL buffer niches right now and persist one row
    with the exact timestamp. Called by /api/cron/snapshot so every run
    is captured as a distinct point on the drift chart.
    """
    niches = _buffer_niches()
    keys = list(niches.keys())
    if not keys:
        return None

    with conn().cursor() as cur:
        cur.execute("""
            SELECT COALESCE(SUM(cnt), 0) AS total, COUNT(*) AS n
              FROM (
                SELECT COUNT(*) FILTER (WHERE status IN ('pending','sending')) AS cnt
                  FROM staged_posts
                 WHERE niche = ANY(%s)
                 GROUP BY niche
              ) sub
        """, (keys,))
        r = cur.fetchone()
        total = int(r["total"] or 0)
        n = int(r["n"] or 0)

        cur.execute("""
            INSERT INTO pending_totals (pending_total, niche_count, source)
            VALUES (%s, %s, %s)
            RETURNING id, taken_at
        """, (total, n, source))
        ins = cur.fetchone()

    return {
        "id": ins["id"],
        "pending_total": total,
        "niche_count": n,
        "source": source,
        "taken_at": str(ins["taken_at"]),
    }

'''


# ------------------------------------------------------------------
# 3) /api/cron/snapshot — add record_pending_total call + total field
# ------------------------------------------------------------------
CRON_SNAPSHOT_OLD_TAIL = '''    return jsonify(
        success=True,
        ran_at=datetime.now(timezone.utc).isoformat(),
        elapsed_s=round(time.time() - t0, 2),
        snapshots=snapshots,
        loss_events=loss_events,
        loss_count=len(loss_events),
    )'''

CRON_SNAPSHOT_NEW_TAIL = '''    # Record the exact total at this moment
    total_row = None
    try:
        total_row = record_pending_total(source="cron")
    except Exception as e:
        print(f"⚠️  record_pending_total failed: {e}")

    return jsonify(
        success=True,
        ran_at=datetime.now(timezone.utc).isoformat(),
        elapsed_s=round(time.time() - t0, 2),
        snapshots=snapshots,
        loss_events=loss_events,
        loss_count=len(loss_events),
        total=total_row,
    )'''


# ------------------------------------------------------------------
# 4) /api/snapshot/total-history — replace the whole function body
# ------------------------------------------------------------------
NEW_TOTAL_HISTORY_FUNC = '''@app.route("/api/snapshot/total-history")
def api_snapshot_total_history():
    """
    Exact pending totals per snapshot run (no hour bucketing).
    Returns oldest-first for the drift chart / run-history table.

    Query params:
      ?hours=N   (default 168)
      ?limit=N   (default 2000)
    """
    hours = int(request.args.get("hours", 168))
    limit = int(request.args.get("limit", 2000))
    try:
        with conn().cursor() as cur:
            cur.execute("""
                SELECT id,
                       pending_total,
                       pending_total AS pending,
                       niche_count,
                       source,
                       taken_at
                  FROM pending_totals
                 WHERE taken_at >= NOW() - (%s || ' hours')::interval
                 ORDER BY taken_at ASC
                 LIMIT %s
            """, (hours, limit))
            rows = cur.fetchall()
        return jsonify(success=True, hours=hours, rows=rows)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500
'''


def patch_init_schema(text):
    """Add pending_totals + staging_loss_events DDL inside init_schema()."""
    if "CREATE TABLE IF NOT EXISTS pending_totals" in text:
        ok("init_schema: pending_totals DDL already present")
        return text

    # Anchor: the staging_snapshots index inside init_schema
    anchor = '''        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_snapshots_niche_time
              ON staging_snapshots (niche, taken_at DESC)
        """)'''

    if anchor not in text:
        fail(
            "Could not find the staging_snapshots index in init_schema(). "
            "Expected:\n" + anchor
        )

    insert = anchor + "\n" + PENDING_TOTALS_DDL + LOSS_EVENTS_DDL
    text = text.replace(anchor, insert, 1)
    ok("init_schema: added pending_totals + staging_loss_events DDL")
    return text


def patch_record_pending_total(text):
    """Insert record_pending_total() after take_snapshot() (or init_schema)."""
    if "def record_pending_total(" in text:
        ok("record_pending_total already defined")
        return text

    # Insert right before the "def q_summary(" if it's first; else before
    # "/# ---- Snapshot queries" or next def after take_snapshot.
    # Simplest: insert before the first occurrence of "def q_summary(".
    anchor = "def q_summary("
    idx = text.find(anchor)
    if idx == -1:
        fail("Could not find `def q_summary(` to insert record_pending_total before it")

    # Walk back to the line start
    line_start = text.rfind("\n", 0, idx) + 1

    text = text[:line_start] + RECORD_PENDING_TOTAL.lstrip("\n") + "\n" + text[line_start:]
    ok("inserted record_pending_total() helper")
    return text


def patch_cron_snapshot(text):
    """Add record_pending_total call + total field to /api/cron/snapshot."""
    if '"total": total_row' in text or "total=total_row" in text:
        ok("/api/cron/snapshot already returns total")
        return text

    if CRON_SNAPSHOT_OLD_TAIL not in text:
        fail(
            "Could not find /api/cron/snapshot return block. Expected:\n"
            + CRON_SNAPSHOT_OLD_TAIL[:200] + "\n..."
        )

    text = text.replace(CRON_SNAPSHOT_OLD_TAIL, CRON_SNAPSHOT_NEW_TAIL, 1)
    ok("/api/cron/snapshot: now calls record_pending_total and returns total")
    return text


def patch_total_history(text):
    """Replace the /api/snapshot/total-history function body."""
    if 'FROM pending_totals' in text and 'pending_total AS pending' in text:
        ok("/api/snapshot/total-history already uses pending_totals")
        return text

    # Find the @app.route("/api/snapshot/total-history") decorator
    route = '@app.route("/api/snapshot/total-history")'
    if route not in text:
        fail("Could not find " + route)

    start = text.find(route)

    # Find the END of this function — the next `@app.route(` after start
    next_route = text.find("@app.route(", start + len(route))
    if next_route == -1:
        # It's the last route — cut to end of file
        end = len(text)
    else:
        # Walk back to the start of the line before @app.route(
        end = text.rfind("\n", 0, next_route) + 1

    # Also find the line right before the decorator (usually blank line)
    start_line = text.rfind("\n", 0, start) + 1
    # Keep one blank line separation
    replacement = NEW_TOTAL_HISTORY_FUNC + "\n\n"

    new_text = text[:start_line] + replacement + text[end:]
    ok("/api/snapshot/total-history: replaced with pending_totals query")
    return new_text


def main():
    print("=" * 60)
    print("🔧  patch.py — backend: pending_totals + record_pending_total")
    print("=" * 60)

    if not os.path.exists(APP_PY):
        fail(f"app.py not found at {APP_PY}")

    text = read(APP_PY)

    text = patch_init_schema(text)
    text = patch_record_pending_total(text)
    text = patch_cron_snapshot(text)
    text = patch_total_history(text)

    write(APP_PY, text)

    print("=" * 60)
    print("✅  Patch complete.")
    print()
    print("Next:")
    print("  1. git add app.py")
    print("  2. git commit -m 'Backend: pending_totals + record_pending_total'")
    print("  3. git push origin main")
    print("  4. Vercel Ready (~1 min)")
    print("  5. Hit:  https://<your-app>/api/cron/snapshot")
    print("     Expected: response JSON has 'total': {...} field")
    print("  6. Hit:  https://<your-app>/api/snapshot/total-history?hours=24")
    print("     Expected: rows have pending_total + pending (alias)")
    print("  7. Reload the Pending tab → cards should show ~3019")
    print("=" * 60)


if __name__ == "__main__":
    main()