"""
Staging Viewer — read-only dashboard + cron drain.

Reads niche configs from staging-service/settings.json
(or env var SETTINGS_JSON on Vercel).
Reads staging data from Neon.

/api/cron drains the oldest pending staged posts into Buffer queues.
/api/cron/snapshot records hourly pending counts for loss detection.
Public endpoint — no auth. Keep the URL to yourself.
"""
import os
import sys
import json
import time
import threading
from datetime import datetime, timezone

import requests
from flask import Flask, request, jsonify, send_from_directory

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:
    print("❌ psycopg not installed. Run: pip install \"psycopg[binary]\"")
    sys.exit(1)

import zernio_client


BASE_DIR      = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
CONFIG_FILE   = os.path.join(BASE_DIR, "config.json")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")


# ------------------------------------------------------------------
# Settings loader — env var on Vercel, file locally
# ------------------------------------------------------------------
def _load_settings():
    raw = os.environ.get("SETTINGS_JSON")
    if raw:
        try:
            return json.loads(raw)
        except Exception as e:
            print(f"⚠️  SETTINGS_JSON is not valid JSON: {e}")

    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"⚠️  settings.json unreadable: {e}")

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            return {"NICHES": {}, **cfg}
        except Exception:
            pass

    return {"NICHES": {}}


SETTINGS = _load_settings()
NICHES   = SETTINGS.get("NICHES", {}) or {}


def _db_url():
    return (
        os.environ.get("NEON_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or SETTINGS.get("NEON_DATABASE_URL")
        or ""
    )


DB_URL = _db_url()
PORT   = int(os.environ.get("PORT", SETTINGS.get("PORT", 5050)))


def _buffer_niches():
    return {
        k: v for k, v in NICHES.items()
        if isinstance(v, dict) and (v.get("publisher") or "").lower() == "buffer"
    }


def _zernio_configs():
    out = {}
    for k, v in NICHES.items():
        if not isinstance(v, dict):
            continue
        if (v.get("publisher") or "").lower() != "zernio":
            continue
        if not v.get("zernio_api_key") or not v.get("zernio_profile_id"):
            continue
        out[k] = {
            "label":             v.get("label", k),
            "zernio_api_key":    v["zernio_api_key"],
            "zernio_account_id": v.get("zernio_account_id", ""),
            "zernio_profile_id": v["zernio_profile_id"],
            "platform":          (v.get("platform") or "youtube").lower(),
            "channel_link":      v.get("channel_link", ""),
        }
    return out


# ------------------------------------------------------------------
# Neon
# ------------------------------------------------------------------
_lock = threading.Lock()
_conn = None


def conn():
    global _conn
    with _lock:
        if _conn is None or _conn.closed:
            _conn = psycopg.connect(DB_URL, autocommit=True, row_factory=dict_row)
        return _conn


def init_schema():
    with conn().cursor() as cur:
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


def q_summary():
    niches = _buffer_niches()
    with conn().cursor() as cur:
        cur.execute("SELECT niche, mode, last_drain FROM niche_state")
        states = {r["niche"]: r for r in cur.fetchall()}
    rows = []
    for key, cfg in niches.items():
        with conn().cursor() as cur:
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
            "key": key,
            "label": cfg.get("label", key),
            "platform": (cfg.get("platform") or "youtube").lower(),
            "mode": states.get(key, {}).get("mode", "direct"),
            "last_drain": str(states.get(key, {}).get("last_drain") or ""),
            "pending": pending,
            "sent_today": sent_today,
        })
    rows.sort(key=lambda r: (r["mode"] != "staging", r["label"].lower()))
    return rows


def q_queue(niche):
    with conn().cursor() as cur:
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


def q_post(pid):
    with conn().cursor() as cur:
        cur.execute("SELECT * FROM staged_posts WHERE id=%s", (pid,))
        return cur.fetchone()


def q_log():
    with conn().cursor() as cur:
        cur.execute("""
            SELECT id, niche, title, sent_at, buffer_post_id
              FROM staged_posts WHERE status='sent'
             ORDER BY sent_at DESC LIMIT 200
        """)
        return cur.fetchall()


# ------------------------------------------------------------------
# Snapshot queries (inline — mirrors db.py)
# ------------------------------------------------------------------
def take_snapshot(niche):
    with conn().cursor() as cur:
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


def get_last_snapshot(niche):
    with conn().cursor() as cur:
        cur.execute("""
            SELECT * FROM staging_snapshots
             WHERE niche=%s
             ORDER BY taken_at DESC LIMIT 1
        """, (niche,))
        return cur.fetchone()


def snapshot_history(niche, limit=100):
    with conn().cursor() as cur:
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
    """
    prev = get_last_snapshot(niche)
    curr = take_snapshot(niche)

    if not prev:
        return 0, None

    prev_pending = prev["pending_count"]
    curr_pending = curr["pending"]
    loss = prev_pending - curr_pending

    sent_growth = curr["sent_today"] - prev["sent_today"]
    unexplained = loss - max(sent_growth, 0)

    if unexplained <= 0:
        return 0, None

    with conn().cursor() as cur:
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

    return unexplained, {
        "event_id": ev["id"],
        "niche": niche,
        "prev_pending": prev_pending,
        "curr_pending": curr_pending,
        "loss": unexplained,
        "detected_at": str(ev["detected_at"]),
    }


def get_loss_events(niche=None, unresolved_only=False, limit=200):
    with conn().cursor() as cur:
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


# ------------------------------------------------------------------
# Buffer client
# ------------------------------------------------------------------
BUFFER_API = "https://api.buffer.com"
BUFFER_POSTS_PER_RUN = int(os.environ.get("BUFFER_POSTS_PER_RUN", "3"))
BUFFER_MAX_ATTEMPTS  = int(os.environ.get("BUFFER_MAX_ATTEMPTS", "3"))


def _buffer_gql(api_key, query, variables=None):
    r = requests.post(
        BUFFER_API,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={"query": query, "variables": variables or {}},
        timeout=30,
    )
    if not r.ok:
        raise RuntimeError(f"Buffer HTTP {r.status_code}: {r.text[:240]}")
    payload = r.json()
    if payload.get("errors"):
        msgs = "; ".join(e.get("message", "?") for e in payload["errors"])
        raise RuntimeError(f"Buffer GraphQL: {msgs}")
    return payload.get("data") or {}


def _buffer_queue_post(api_key, channel_id, video_url, title, caption, platform="instagram", cfg=None):
    first_line = (title or "").strip()
    rest = (caption or "").strip()
    text = first_line
    if rest:
        text = f"{first_line}\n\n{rest}"
    if len(text) > 2200:
        text = text[:2197].rstrip() + "..."

    query = """
    mutation CreatePost($input: CreatePostInput!) {
      createPost(input: $input) {
        ... on PostActionSuccess {
          post { id status }
        }
        ... on MutationError {
          message
        }
      }
    }
    """
    plat = (platform or "").lower()
    metadata = {}
    if plat == "instagram":
        metadata = {
            "instagram": {
                "type": "reel",
                "shouldShareToFeed": True,
                "isAiGenerated": True,
            }
        }
    elif plat == "facebook":
        metadata = {
            "facebook": {
                "type": "reel",
            }
        }
    elif plat == "youtube":
        t = (title or "").strip()
        if not t:
            t = (caption or "").strip().split("\n")[0][:100] or "ObiEdits"
        if len(t) > 100:
            t = t[:97].rstrip() + "..."
        mfk = False
        if isinstance(cfg, dict):
            mfk = bool(cfg.get("made_for_kids", False))
        metadata = {
            "youtube": {
                "title": t,
                "categoryId": "24",
                "privacy": "public",
                "madeForKids": mfk,
            }
        }

    variables = {
        "input": {
            "channelId": channel_id,
            "text": text,
            "schedulingType": "automatic",
            "mode": "addToQueue",
            "assets": [{"video": {"url": video_url}}],
        }
    }
    if metadata:
        variables["input"]["metadata"] = metadata
    data = _buffer_gql(api_key, query, variables)
    payload = data.get("createPost") or {}
    if payload.get("message"):
        raise RuntimeError(f"Buffer rejected: {payload['message']}")
    post = payload.get("post") or {}
    pid = post.get("id") or ""
    if not pid:
        raise RuntimeError(f"Buffer returned no post id: {payload}")
    return pid


# ------------------------------------------------------------------
# Cron drain
# ------------------------------------------------------------------
def _claim_oldest_pending(niche, limit):
    with conn().cursor() as cur:
        cur.execute("""
            WITH claimed AS (
                SELECT id FROM staged_posts
                 WHERE niche=%s AND status='pending'
                 ORDER BY queued_at ASC
                 LIMIT %s
                 FOR UPDATE SKIP LOCKED
            )
            UPDATE staged_posts sp
               SET status='sending'
              FROM claimed
             WHERE sp.id = claimed.id
         RETURNING sp.id, sp.video_url, sp.title, sp.caption, sp.attempts
        """, (niche, limit))
        return cur.fetchall()


def _mark_sent(pid, buffer_post_id):
    with conn().cursor() as cur:
        cur.execute("""
            UPDATE staged_posts
               SET status='sent',
                   sent_at=NOW(),
                   buffer_post_id=%s,
                   error=NULL
             WHERE id=%s
        """, (buffer_post_id, pid))


def _mark_failed(pid, err_msg, attempts):
    new_attempts = (attempts or 0) + 1
    new_status = "failed" if new_attempts >= BUFFER_MAX_ATTEMPTS else "pending"
    with conn().cursor() as cur:
        cur.execute("""
            UPDATE staged_posts
               SET status=%s,
                   attempts=%s,
                   error=%s
             WHERE id=%s
        """, (new_status, new_attempts, err_msg[:500], pid))


def _drain_niche(niche_key, cfg):
    api_key = (cfg.get("buffer_api_key")
               or SETTINGS.get("BUFFER_API_KEY")
               or "").strip()
    channel_id = (cfg.get("buffer_channel_id") or "").strip()

    result = {
        "niche": niche_key,
        "label": cfg.get("label", niche_key),
        "pushed": 0,
        "failed": 0,
        "buffer_ids": [],
        "error": None,
    }

    if not api_key:
        result["error"] = "no buffer_api_key"
        return result
    if not channel_id:
        result["error"] = "no buffer_channel_id"
        return result

    claimed = _claim_oldest_pending(niche_key, BUFFER_POSTS_PER_RUN)
    if not claimed:
        result["reason"] = "no pending posts"
        return result

    for row in claimed:
        try:
            bid = _buffer_queue_post(
                api_key,
                channel_id,
                row["video_url"],
                row["title"],
                row["caption"],
                platform=cfg.get("platform", "instagram"),
                cfg=cfg,
            )
            _mark_sent(row["id"], bid)
            result["pushed"] += 1
            result["buffer_ids"].append(bid)
        except Exception as e:
            _mark_failed(row["id"], str(e), row["attempts"])
            result["failed"] += 1
            if not result["error"]:
                result["error"] = str(e)[:200]

    return result


def _run_drain():
    niches = _buffer_niches()
    results = []
    for niche_key, cfg in niches.items():
        try:
            results.append(_drain_niche(niche_key, cfg))
        except Exception as e:
            results.append({
                "niche": niche_key,
                "label": cfg.get("label", niche_key),
                "pushed": 0, "failed": 0,
                "error": f"drain error: {e}",
            })
    return results


# ------------------------------------------------------------------
# Flask
# ------------------------------------------------------------------
app = Flask(__name__, template_folder="templates")


@app.route("/")
def index():
    return send_from_directory(TEMPLATES_DIR, "index.html")


@app.route("/api/summary")
def api_summary():
    return jsonify(success=True, rows=q_summary())


@app.route("/api/queue/<niche>")
def api_queue(niche):
    mode, items = q_queue(niche)
    return jsonify(success=True, niche=niche, mode=mode, items=items)


# ---- Staged queue: delete before drain ----
def _delete_staged_one(pid):
    with conn().cursor() as cur:
        cur.execute("DELETE FROM staged_posts WHERE id=%s", (pid,))
        return cur.rowcount


def _delete_staged_pending(niche, statuses=("pending",)):
    with conn().cursor() as cur:
        cur.execute("""
            DELETE FROM staged_posts
             WHERE niche=%s AND status = ANY(%s)
        """, (niche, list(statuses)))
        return cur.rowcount


@app.route("/api/staged/<niche>", methods=["GET"])
def api_staged_list(niche):
    """List every staged row for a niche (same shape as /api/queue)."""
    mode, items = q_queue(niche)
    return jsonify(success=True, niche=niche, mode=mode, items=items)


@app.route("/api/staged/<niche>/<int:pid>", methods=["DELETE"])
def api_staged_delete_one(niche, pid):
    """Hard-delete one staged row. Only pending rows are safe to delete."""
    try:
        n = _delete_staged_one(pid)
        return jsonify(success=True, deleted=n)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/api/staged/<niche>/clear", methods=["POST"])
def api_staged_clear(niche):
    """Delete every pending staged row for a niche."""
    body = request.get_json(silent=True) or {}
    statuses = body.get("statuses") or ["pending"]
    try:
        n = _delete_staged_pending(niche, statuses=tuple(statuses))
        return jsonify(success=True, deleted=n)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/api/post/<int:pid>")
def api_post(pid):
    it = q_post(pid)
    if not it:
        return jsonify(success=False, error="not found"), 404
    return jsonify(success=True, item=it)


@app.route("/api/log")
def api_log():
    return jsonify(success=True, rows=q_log())


# ---- Accounts directory ----
@app.route("/api/accounts")
def api_accounts():
    """One row per niche with its workspace email + channel identifiers."""
    rows = []
    for key, cfg in NICHES.items():
        if not isinstance(cfg, dict):
            continue
        publisher = (cfg.get("publisher") or "").lower()
        api_key = cfg.get("buffer_api_key") or cfg.get("zernio_api_key") or ""
        rows.append({
            "key":          key,
            "label":        cfg.get("label", key),
            "publisher":    publisher,
            "platform":     (cfg.get("platform") or "").lower(),
            "email":        cfg.get("email") or "",
            "channel_id":   cfg.get("buffer_channel_id") or "",
            "account_id":   cfg.get("zernio_account_id") or "",
            "profile_id":   cfg.get("zernio_profile_id") or "",
            "channel_link": cfg.get("channel_link") or "",
            "api_key_hint": (api_key[:10] + "…") if api_key else "",
        })
    rows.sort(key=lambda r: (r["email"] == "", r["email"], r["label"].lower()))
    return jsonify(success=True, rows=rows)


# ---- Zernio ----
@app.route("/api/zernio/niches")
def api_zernio_niches():
    zernio_client.set_niches(_zernio_configs())
    force = request.args.get("force") in ("1", "true", "yes")
    try:
        summaries = zernio_client.all_summaries(force=force)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500
    rows = sorted(summaries.values(), key=lambda r: r.get("label", "").lower())
    return jsonify(success=True, rows=rows, cached=not force)


@app.route("/api/zernio/posts/<niche>")
def api_zernio_posts(niche):
    zernio_client.set_niches(_zernio_configs())
    niches = zernio_client.list_niches()
    cfg = niches.get(niche)
    if not cfg:
        return jsonify(success=False, error="unknown niche"), 404
    page  = int(request.args.get("page", 1))
    limit = int(request.args.get("limit", 50))
    force = request.args.get("force") in ("1", "true", "yes")
    try:
        result = zernio_client.scheduled_posts_for_niche(
            niche, cfg, page=page, limit=limit, force=force
        )
        return jsonify(success=True, niche=niche, **result)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/api/zernio/refresh", methods=["POST"])
def api_zernio_refresh():
    try:
        def _run():
            zernio_client.set_niches(_zernio_configs())
            zernio_client.all_summaries(force=True)
        threading.Thread(target=_run, daemon=True).start()
        return jsonify(success=True, message="refresh started")
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


@app.route("/api/zernio/stats")
def api_zernio_stats():
    return jsonify(success=True, **zernio_client.cache_stats())


# ---- Cron drain ----
@app.route("/api/cron")
def api_cron():
    """
    Cron target — public, no auth.

    For each Buffer niche, pushes the oldest pending staged posts
    (up to BUFFER_POSTS_PER_RUN) into that niche's Buffer channel via
    addToQueue. Marks sent or failed in Neon.

    Query params:
      ?dry=1      -> do not post or update Neon; just report what would happen
      ?niche=KEY  -> only run for one niche
    """
    dry = request.args.get("dry") in ("1", "true", "yes")
    only = request.args.get("niche")

    t0 = time.time()

    if only:
        all_niches = _buffer_niches()
        cfg = all_niches.get(only)
        if not cfg:
            return jsonify(success=False, error=f"unknown niche: {only}"), 404
        if dry:
            with conn().cursor() as cur:
                cur.execute("""
                    SELECT id, title FROM staged_posts
                     WHERE niche=%s AND status='pending'
                     ORDER BY queued_at ASC LIMIT %s
                """, (only, BUFFER_POSTS_PER_RUN))
                rows = cur.fetchall()
            return jsonify(
                success=True,
                dry_run=True,
                niche=only,
                would_push=[{"id": r["id"], "title": r["title"]} for r in rows],
            )
        result = _drain_niche(only, cfg)
        return jsonify(
            success=True,
            ran_at=datetime.now(timezone.utc).isoformat(),
            elapsed_s=round(time.time() - t0, 2),
            results=[result],
        )

    if dry:
        niches = _buffer_niches()
        preview = []
        for key, cfg in niches.items():
            with conn().cursor() as cur:
                cur.execute("""
                    SELECT id, title FROM staged_posts
                     WHERE niche=%s AND status='pending'
                     ORDER BY queued_at ASC LIMIT %s
                """, (key, BUFFER_POSTS_PER_RUN))
                rows = cur.fetchall()
            preview.append({
                "niche": key,
                "label": cfg.get("label", key),
                "would_push": [
                    {"id": r["id"], "title": r["title"]} for r in rows
                ],
            })
        return jsonify(success=True, dry_run=True, preview=preview)

    results = _run_drain()
    return jsonify(
        success=True,
        ran_at=datetime.now(timezone.utc).isoformat(),
        elapsed_s=round(time.time() - t0, 2),
        posts_per_niche=BUFFER_POSTS_PER_RUN,
        results=results,
    )


# ------------------------------------------------------------------
# NEW: Hourly snapshot + loss detection
# ------------------------------------------------------------------
@app.route("/api/cron/snapshot")
def api_cron_snapshot():
    """
    Hourly cron target — public, no auth.

    Records pending/sending/failed counts for every Buffer niche into
    staging_snapshots, then detects unexplained pending drops
    (posts lost, not drained). Returns any loss events found.

    Query params:
      ?niche=KEY  -> only snapshot one niche
    """
    t0 = time.time()
    only = request.args.get("niche")
    niches = _buffer_niches()

    if only:
        if only not in niches:
            return jsonify(success=False, error=f"unknown niche: {only}"), 404
        keys = [only]
    else:
        keys = list(niches.keys())

    snapshots = []
    loss_events = []

    for key in keys:
        try:
            loss, detail = detect_loss(key)
            # detect_loss already inserts a snapshot; re-read latest for the report
            last = get_last_snapshot(key)
            snapshots.append({
                "niche": key,
                "pending": last["pending_count"] if last else 0,
                "sending": last["sending_count"] if last else 0,
                "failed":  last["failed_count"] if last else 0,
                "sent_today": last["sent_today"] if last else 0,
                "total": last["total_rows"] if last else 0,
                "taken_at": str(last["taken_at"]) if last else "",
            })
            if loss > 0:
                loss_events.append(detail)
        except Exception as e:
            snapshots.append({
                "niche": key,
                "error": str(e)[:200],
            })

    # Record the exact total at this moment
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
    )


@app.route("/api/snapshot/history")
def api_snapshot_history():
    """
    View snapshot history for a niche.
    Query params:
      ?niche=KEY   (required)
      ?limit=N     (default 100)
    """
    niche = request.args.get("niche")
    if not niche:
        return jsonify(success=False, error="niche required"), 400
    limit = int(request.args.get("limit", 100))
    rows = snapshot_history(niche, limit=limit)
    return jsonify(success=True, niche=niche, rows=rows)


@app.route("/api/snapshot/total-history")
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


@app.route("/api/snapshot/loss-events")
def api_loss_events():
    """
    List detected pending-loss events.
    Query params:
      ?niche=KEY        -> filter to one niche
      ?unresolved=1     -> only unresolved events
      ?limit=N          (default 200)
    """
    niche = request.args.get("niche")
    unresolved = request.args.get("unresolved") in ("1", "true", "yes")
    limit = int(request.args.get("limit", 200))
    rows = get_loss_events(niche=niche, unresolved_only=unresolved, limit=limit)
    return jsonify(success=True, rows=rows)


@app.route("/api/snapshot/loss-events/<int:event_id>/resolve", methods=["POST"])
def api_resolve_loss(event_id):
    """Mark a loss event as resolved with an optional note."""
    body = request.get_json(silent=True) or {}
    note = body.get("note", "")
    try:
        with conn().cursor() as cur:
            cur.execute("""
                UPDATE staging_loss_events
                   SET resolved=TRUE, note=%s
                 WHERE id=%s
            """, (note, event_id))
            n = cur.rowcount
        return jsonify(success=True, updated=n)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


# ------------------------------------------------------------------
# Boot (local dev only — Vercel uses `app` directly)
# ------------------------------------------------------------------
if __name__ == "__main__":
    print("=" * 60)
    print("👁️  Staging Viewer")
    print("=" * 60)
    print(f"🗄️  Neon URL:        {DB_URL[:50]}…")
    print(f"🌐 Port:            {PORT}")
    print(f"📄 Settings:        "
          f"{'env var SETTINGS_JSON' if os.environ.get('SETTINGS_JSON') else SETTINGS_FILE}")
    print(f"🅱️  Buffer post/run: {BUFFER_POSTS_PER_RUN}")
    print(f"🅱️  Buffer max tries:{BUFFER_MAX_ATTEMPTS}")
    try:
        init_schema()
        print("✅ Schema ready")
    except Exception as e:
        print(f"❌ Schema init failed: {e}")
    zc = _zernio_configs()
    zernio_client.set_niches(zc)
    print(f"🎬 Zernio niches:   {len(zc)}")
    print(f"🅱️  Buffer niches:   {len(_buffer_niches())}")
    zernio_client.start_warmer()
    print(f"🌍 Open:            http://localhost:{PORT}")
    print("=" * 60)
    app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True)