"""
Neon helpers. Used by both the viewer (app.py) and the drain (cron.py).

DB_URL resolution:
  • Local:  app.py reads config.json and overrides db.DB_URL at import
  • Vercel: NEON_DATABASE_URL env var (read at import time)
"""
import os
import threading

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    raise RuntimeError("psycopg not installed — add psycopg[binary] to requirements.txt")


DB_URL = os.environ.get("NEON_DATABASE_URL", "")

_lock = threading.Lock()
_conn = None


def get_conn():
    global _conn
    if not DB_URL:
        raise RuntimeError("NEON_DATABASE_URL is not set")
    with _lock:
        if _conn is None or _conn.closed:
            _conn = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
        return _conn


# ------------------------------------------------------------------
# Schema
# ------------------------------------------------------------------
def init_schema():
    """Create all tables if they don't exist. Safe to call repeatedly."""
    with get_conn().cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS staged_posts (
                id              BIGSERIAL PRIMARY KEY,
                niche           TEXT NOT NULL,
                video_url       TEXT NOT NULL,
                title           TEXT NOT NULL,
                caption         TEXT NOT NULL,
                status          TEXT NOT NULL DEFAULT 'pending',
                error           TEXT,
                queued_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                sent_at         TIMESTAMPTZ,
                buffer_post_id  TEXT,
                attempts        INT NOT NULL DEFAULT 0
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS niche_state (
                niche        TEXT PRIMARY KEY,
                mode         TEXT NOT NULL DEFAULT 'direct',
                last_drain   TIMESTAMPTZ,
                updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_staged_pending
              ON staged_posts (niche, queued_at)
              WHERE status = 'pending'
        """)
        # ---- Hourly pending snapshots for loss detection / recovery ----
        cur.execute("""
            CREATE TABLE IF NOT EXISTS staging_snapshots (
                id            BIGSERIAL PRIMARY KEY,
                niche         TEXT NOT NULL,
                pending_count INT NOT NULL DEFAULT 0,
                sending_count INT NOT NULL DEFAULT 0,
                failed_count  INT NOT NULL DEFAULT 0,
                sent_today    INT NOT NULL DEFAULT 0,
                total_rows    INT NOT NULL DEFAULT 0,
                taken_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_snapshots_niche_time
              ON staging_snapshots (niche, taken_at DESC)
        """)
        # ---- Loss events ----
        cur.execute("""
            CREATE TABLE IF NOT EXISTS staging_loss_events (
                id              BIGSERIAL PRIMARY KEY,
                niche           TEXT NOT NULL,
                prev_pending    INT NOT NULL,
                curr_pending    INT NOT NULL,
                loss            INT NOT NULL,
                detected_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved        BOOLEAN NOT NULL DEFAULT FALSE,
                note            TEXT
            )
        """)


# ------------------------------------------------------------------
# Niche configs
# ------------------------------------------------------------------
def get_buffer_niches(include_key=False):
    """
    Return {niche: cfg} for every publisher='buffer' row in niche_configs.
    If include_key=True, cfg['buffer_api_key'] is populated (drain only).
    """
    cols = "niche, label, platform, buffer_channel_id"
    if include_key:
        cols += ", buffer_api_key"

    with get_conn().cursor() as cur:
        cur.execute(f"""
            SELECT {cols}
              FROM niche_configs
             WHERE publisher = 'buffer'
        """)
        rows = cur.fetchall()

    out = {}
    for r in rows:
        cfg = {
            "label":             r["label"] or r["niche"],
            "platform":          (r["platform"] or "youtube").lower(),
            "buffer_channel_id": r["buffer_channel_id"] or "",
        }
        if include_key:
            cfg["buffer_api_key"] = r["buffer_api_key"] or ""
        out[r["niche"]] = cfg
    return out


# ------------------------------------------------------------------
# Viewer queries
# ------------------------------------------------------------------
def q_summary():
    niches = get_buffer_niches()

    with get_conn().cursor() as cur:
        cur.execute("SELECT niche, mode, last_drain FROM niche_state")
        states = {r["niche"]: r for r in cur.fetchall()}

    rows = []
    for key, cfg in niches.items():
        with get_conn().cursor() as cur:
            cur.execute("""
                SELECT COUNT(*) AS n FROM staged_posts
                 WHERE niche=%s AND status IN ('pending','sending')
            """, (key,))
            pending = cur.fetchone()["n"]

            cur.execute("""
                SELECT COUNT(*) AS n FROM staged_posts
                 WHERE niche=%s AND status='sent'
                   AND sent_at >= CURRENT_DATE
            """, (key,))
            sent_today = cur.fetchone()["n"]

        rows.append({
            "key":        key,
            "label":      cfg.get("label", key),
            "platform":   (cfg.get("platform") or "youtube").lower(),
            "mode":       states.get(key, {}).get("mode", "direct"),
            "last_drain": str(states.get(key, {}).get("last_drain") or ""),
            "pending":    pending,
            "sent_today": sent_today,
        })

    rows.sort(key=lambda r: (r["mode"] != "staging", r["label"].lower()))
    return rows


def q_queue(niche):
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT id, video_url, title, caption, status, attempts,
                   queued_at, sent_at, buffer_post_id, error
              FROM staged_posts WHERE niche=%s
             ORDER BY CASE status
                        WHEN 'pending' THEN 0
                        WHEN 'sending' THEN 1
                        WHEN 'failed'  THEN 2
                        WHEN 'sent'    THEN 3
                        ELSE 4
                      END, queued_at DESC LIMIT 500
        """, (niche,))
        items = cur.fetchall()

        cur.execute("SELECT mode FROM niche_state WHERE niche=%s", (niche,))
        r = cur.fetchone()
        mode = r["mode"] if r else "direct"
    return mode, items


def q_post(post_id):
    with get_conn().cursor() as cur:
        cur.execute("SELECT * FROM staged_posts WHERE id=%s", (post_id,))
        return cur.fetchone()


def q_log():
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT id, niche, title, sent_at, buffer_post_id
              FROM staged_posts WHERE status='sent'
             ORDER BY sent_at DESC LIMIT 200
        """)
        return cur.fetchall()


# ------------------------------------------------------------------
# Drain queries
# ------------------------------------------------------------------
def pop_oldest(niche):
    with get_conn().cursor() as cur:
        cur.execute("""
            WITH picked AS (
                SELECT id FROM staged_posts
                 WHERE niche=%s AND status='pending'
                 ORDER BY queued_at ASC LIMIT 1
                 FOR UPDATE SKIP LOCKED
            )
            UPDATE staged_posts
               SET status='sending', attempts = attempts + 1
             WHERE id IN (SELECT id FROM picked)
             RETURNING id, niche, video_url, title, caption, attempts
        """, (niche,))
        return cur.fetchone()


def mark_sent(pid, buf_id=""):
    with get_conn().cursor() as cur:
        cur.execute("""
            UPDATE staged_posts
               SET status='sent', sent_at=NOW(),
                   buffer_post_id=%s, error=NULL
             WHERE id=%s
        """, (buf_id, pid))


def mark_failed(pid, err):
    with get_conn().cursor() as cur:
        cur.execute("""
            UPDATE staged_posts SET status='failed', error=%s WHERE id=%s
        """, (str(err)[:500], pid))


def delete_staged_post(pid):
    """Hard-delete one staged post by id. Returns rowcount (0 or 1)."""
    with get_conn().cursor() as cur:
        cur.execute("DELETE FROM staged_posts WHERE id=%s", (pid,))
        return cur.rowcount


def delete_staged_for_niche(niche, statuses=("pending",)):
    """
    Delete every staged post for a niche whose status is in `statuses`.
    Default: only 'pending' (never touches 'sending' mid-drain).
    Returns rowcount.
    """
    with get_conn().cursor() as cur:
        cur.execute("""
            DELETE FROM staged_posts
             WHERE niche=%s AND status = ANY(%s)
        """, (niche, list(statuses)))
        return cur.rowcount


def mark_staged_cancelled(pid):
    """Soft-delete: flip status to 'cancelled' so the drain skips it."""
    with get_conn().cursor() as cur:
        cur.execute("""
            UPDATE staged_posts
               SET status='cancelled'
             WHERE id=%s AND status='pending'
        """, (pid,))
        return cur.rowcount


def get_staged_ids(niche):
    """Return [(id, status)] for every staged row of a niche."""
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT id, status FROM staged_posts
             WHERE niche=%s ORDER BY id
        """, (niche,))
        return [(r["id"], r["status"]) for r in cur.fetchall()]


def requeue(pid):
    with get_conn().cursor() as cur:
        cur.execute("UPDATE staged_posts SET status='pending' WHERE id=%s", (pid,))


def count_pending(niche):
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) AS n FROM staged_posts
             WHERE niche=%s AND status IN ('pending','sending')
        """, (niche,))
        return cur.fetchone()["n"]


def set_niche_mode(niche, mode):
    assert mode in ("direct", "staging")
    with get_conn().cursor() as cur:
        cur.execute("""
            INSERT INTO niche_state (niche, mode, updated_at)
            VALUES (%s, %s, NOW())
            ON CONFLICT (niche) DO UPDATE
              SET mode = EXCLUDED.mode,
                  updated_at = NOW()
        """, (niche, mode))


def mark_last_drain(niche):
    with get_conn().cursor() as cur:
        cur.execute("UPDATE niche_state SET last_drain = NOW() WHERE niche = %s", (niche,))


# ------------------------------------------------------------------
# Hourly snapshot / loss detection
# ------------------------------------------------------------------
def take_snapshot(niche):
    """Record current counts for one niche. Returns the snapshot dict."""
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE status='pending')  AS pending,
                COUNT(*) FILTER (WHERE status='sending')  AS sending,
                COUNT(*) FILTER (WHERE status='failed')   AS failed,
                COUNT(*) FILTER (WHERE status='sent' AND sent_at >= CURRENT_DATE) AS sent_today,
                COUNT(*)                                   AS total
              FROM staged_posts WHERE niche=%s
        """, (niche,))
        r = cur.fetchone()
        cur.execute("""
            INSERT INTO staging_snapshots
                (niche, pending_count, sending_count, failed_count, sent_today, total_rows)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, taken_at
        """, (
            niche,
            r["pending"] or 0,
            r["sending"] or 0,
            r["failed"] or 0,
            r["sent_today"] or 0,
            r["total"] or 0,
        ))
        ins = cur.fetchone()
    return {
        "id": ins["id"],
        "niche": niche,
        "pending": r["pending"] or 0,
        "sending": r["sending"] or 0,
        "failed": r["failed"] or 0,
        "sent_today": r["sent_today"] or 0,
        "total": r["total"] or 0,
        "taken_at": str(ins["taken_at"]),
    }


def take_snapshots_all():
    """Snapshot every buffer niche. Returns list of snapshot dicts."""
    niches = get_buffer_niches()
    out = []
    for key in niches:
        out.append(take_snapshot(key))
    return out


def get_last_snapshot(niche):
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT * FROM staging_snapshots
             WHERE niche=%s
             ORDER BY taken_at DESC LIMIT 1
        """, (niche,))
        return cur.fetchone()


def snapshot_history(niche, limit=100):
    with get_conn().cursor() as cur:
        cur.execute("""
            SELECT id, niche, pending_count, sending_count,
                   failed_count, sent_today, total_rows, taken_at
              FROM staging_snapshots
             WHERE niche=%s
             ORDER BY taken_at DESC LIMIT %s
        """, (niche, limit))
        return cur.fetchall()


def detect_loss(niche):
    """
    Compare current pending count against the previous snapshot.
    A loss is recorded if pending dropped WITHOUT a corresponding
    increase in sent_today (i.e. posts vanished, not drained).

    Returns (loss_amount, detail_dict) or (0, None) if no loss.
    """
    prev = get_last_snapshot(niche)
    curr = take_snapshot(niche)

    if not prev:
        return 0, None

    prev_pending = prev["pending_count"]
    curr_pending = curr["pending"]
    loss = prev_pending - curr_pending

    # Expected drain: sent_today grew. If it grew by >= loss, it's a normal drain.
    sent_growth = curr["sent_today"] - prev["sent_today"]
    unexplained = loss - max(sent_growth, 0)

    if unexplained <= 0:
        return 0, None

    # Record the loss event
    with get_conn().cursor() as cur:
        cur.execute("""
            INSERT INTO staging_loss_events
                (niche, prev_pending, curr_pending, loss, note)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, detected_at
        """, (
            niche,
            prev_pending,
            curr_pending,
            unexplained,
            f"expected drain ~{sent_growth}, unexplained loss {unexplained}",
        ))
        ev = cur.fetchone()
        cur.execute("""
            UPDATE staging_snapshots SET taken_at = taken_at WHERE id = %s
        """, (curr["id"],))

    return unexplained, {
        "event_id": ev["id"],
        "niche": niche,
        "prev_pending": prev_pending,
        "curr_pending": curr_pending,
        "loss": unexplained,
        "detected_at": str(ev["detected_at"]),
    }


def detect_loss_all():
    """Run loss detection for every buffer niche."""
    niches = get_buffer_niches()
    events = []
    for key in niches:
        loss, detail = detect_loss(key)
        if loss > 0:
            events.append(detail)
    return events


def get_loss_events(niche=None, unresolved_only=False, limit=200):
    with get_conn().cursor() as cur:
        where = []
        params = []
        if niche:
            where.append("niche=%s")
            params.append(niche)
        if unresolved_only:
            where.append("resolved=FALSE")
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        cur.execute(f"""
            SELECT * FROM staging_loss_events
            {clause}
            ORDER BY detected_at DESC LIMIT %s
        """, (*params, limit))
        return cur.fetchall()


def resolve_loss_event(event_id, note=""):
    with get_conn().cursor() as cur:
        cur.execute("""
            UPDATE staging_loss_events
               SET resolved=TRUE, note=%s
             WHERE id=%s
        """, (note, event_id))
        return cur.rowcount