#!/usr/bin/env python3
"""
patch.py — fixed for Windows (forces UTF-8 on all file I/O).

Adds hourly pending snapshots to the staging viewer:
  - db.py            : pending_hourly table + record_pending_hourly() + q_pending_hourly()
  - cron.py OR app.py: call record_pending_hourly() once per hour
  - app.py           : GET /api/monitor/pending-hourly
  - templates/index.html : new "Pending" tab + chart + drops list
"""

import os
import re
import shutil
import sys
import time
from pathlib import Path

ROOT = Path.cwd()
BACKUP_DIR = ROOT / f".patch_backup_{time.strftime('%Y%m%d_%H%M%S')}"

READ_ENC  = dict(encoding="utf-8", errors="replace")
WRITE_ENC = dict(encoding="utf-8")


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def log(msg):  print(f"\033[1;36m▶ {msg}\033[0m")
def ok(msg):   print(f"\033[1;32m✓ {msg}\033[0m")
def warn(msg): print(f"\033[1;33m⚠ {msg}\033[0m")
def die(msg):  print(f"\033[1;31m✗ {msg}\033[0m", file=sys.stderr); sys.exit(1)

def backup(path: Path):
    if not path.exists():
        return
    dst = BACKUP_DIR / path.relative_to(ROOT)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dst)


# ======================================================================
# 1. db.py
# ======================================================================
DB_HELPERS = '''

# ------------------------------------------------------------------
# Hourly pending snapshots
# ------------------------------------------------------------------
def ensure_pending_hourly_table():
    with get_conn().cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS pending_hourly (
                id          BIGSERIAL PRIMARY KEY,
                captured_at TIMESTAMPTZ NOT NULL,
                niche       TEXT NOT NULL,
                pending     INT NOT NULL,
                UNIQUE (captured_at, niche)
            )
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS idx_pending_hourly_niche
              ON pending_hourly (niche, captured_at DESC)
        """)


def record_pending_hourly(now=None):
    """
    Read current pending count per Buffer niche from staged_posts
    and persist one row per niche for this hour.
    Idempotent — re-running in the same hour updates the same row.
    """
    ensure_pending_hourly_table()

    if now is None:
        now = datetime.now(timezone.utc).replace(
            minute=0, second=0, microsecond=0
        )

    niches = get_buffer_niches()
    saved = []
    with get_conn().cursor() as cur:
        for key in niches:
            cur.execute("""
                SELECT COUNT(*) AS n
                  FROM staged_posts
                 WHERE niche=%s AND status='pending'
            """, (key,))
            pending = cur.fetchone()["n"]
            cur.execute("""
                INSERT INTO pending_hourly (captured_at, niche, pending)
                VALUES (%s, %s, %s)
                ON CONFLICT (captured_at, niche) DO UPDATE
                  SET pending = EXCLUDED.pending
            """, (now, key, pending))
            saved.append({"niche": key, "pending": pending})
    return {"captured_at": now.isoformat(), "rows": saved}


def q_pending_hourly(niche=None, hours=168):
    """Return hourly pending readings, oldest first."""
    ensure_pending_hourly_table()
    with get_conn().cursor() as cur:
        if niche:
            cur.execute("""
                SELECT captured_at, niche, pending
                  FROM pending_hourly
                 WHERE niche=%s
                   AND captured_at >= NOW() - (%s || ' hours')::interval
                 ORDER BY captured_at ASC
            """, (niche, hours))
        else:
            cur.execute("""
                SELECT captured_at, niche, pending
                  FROM pending_hourly
                 WHERE captured_at >= NOW() - (%s || ' hours')::interval
                 ORDER BY niche, captured_at ASC
            """, (hours,))
        return cur.fetchall()
'''


def patch_db():
    log("Patching db.py")
    p = ROOT / "db.py"
    if not p.exists():
        die("db.py not found in project root")

    backup(p)
    src = p.read_text(**READ_ENC)

    if "from datetime import datetime, timezone" not in src:
        src = src.replace(
            "import os\nimport threading\n",
            "import os\nimport threading\nfrom datetime import datetime, timezone\n",
            1,
        )

    if "def record_pending_hourly" not in src:
        src = src.rstrip() + "\n" + DB_HELPERS
    else:
        warn("db.py already has record_pending_hourly — skipping helpers")

    p.write_text(src, **WRITE_ENC)
    ok("db.py")


# ======================================================================
# 2. cron.py
# ======================================================================
SNAP_CALL = (
    "    # Snapshot pending count BEFORE draining, so the hourly reading\n"
    "    # reflects the state this hour started with.\n"
    "    try:\n"
    "        snap = db.record_pending_hourly()\n"
    "        print(\"pending snapshot:\", snap[\"captured_at\"],\n"
    "              {r[\"niche\"]: r[\"pending\"] for r in snap[\"rows\"]})\n"
    "    except Exception as e:\n"
    "        print(\"⚠️ pending snapshot failed:\", e)\n"
    "\n"
)


def patch_cron():
    p = ROOT / "cron.py"
    if not p.exists():
        warn("cron.py not found — snapshot will be added to app.py /api/cron instead")
        return False

    log("Patching cron.py")
    backup(p)
    src = p.read_text(**READ_ENC)

    if "record_pending_hourly" in src:
        warn("cron.py already calls record_pending_hourly — skipping")
        ok("cron.py")
        return True

    m = re.search(r"(def\s+main\s*\([^\)]*\)\s*:\s*\n)", src)
    if m:
        src = src[: m.end()] + SNAP_CALL + src[m.end():]
    elif "import db\n" in src:
        src = src.replace("import db\n", "import db\n\n" + SNAP_CALL, 1)
    else:
        warn("no main() or `import db` found in cron.py — appending at EOF")
        src = src.rstrip() + "\n\n# auto-injected snapshot helper\n" + SNAP_CALL

    p.write_text(src, **WRITE_ENC)
    ok("cron.py")
    return True


# ======================================================================
# 3. app.py
# ======================================================================
SNAPSHOT_BLOCK = (
    "\n"
    "    snapshot = None\n"
    "    if not dry:\n"
    "        try:\n"
    "            import db as _db\n"
    "            _db.DB_URL = DB_URL\n"
    "            snapshot = _db.record_pending_hourly()\n"
    "        except Exception as e:\n"
    "            print(f\"⚠️ pending_hourly snapshot failed: {e}\")\n"
)

PENDING_ENDPOINT = '''

@app.route("/api/monitor/pending-hourly")
def api_pending_hourly():
    import db as _db
    _db.DB_URL = DB_URL
    niche = request.args.get("niche")
    hours = int(request.args.get("hours", 168))
    try:
        rows = _db.q_pending_hourly(niche=niche, hours=hours)
        return jsonify(success=True, rows=rows)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500


'''

CRON_HEADER = '''def api_cron():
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
'''


def patch_app(snapshot_in_cron: bool):
    log("Patching app.py")
    p = ROOT / "app.py"
    if not p.exists():
        die("app.py not found")

    backup(p)
    src = p.read_text(**READ_ENC)

    if not snapshot_in_cron:
        if "record_pending_hourly" not in src:
            if CRON_HEADER in src:
                src = src.replace(CRON_HEADER, CRON_HEADER + SNAPSHOT_BLOCK, 1)
            else:
                warn("api_cron header pattern not found — skipping snapshot inject")
        else:
            warn("app.py /api/cron already has snapshot logic")

        if "snapshot=snapshot" not in src:
            src = src.replace(
                "results=[result],\n        )",
                "results=[result],\n        snapshot=snapshot,\n        )",
                1,
            )
            src = src.replace(
                "results=results,\n    )",
                "results=results,\n        snapshot=snapshot,\n    )",
                1,
            )

    if "/api/monitor/pending-hourly" not in src:
        marker = (
            "# ------------------------------------------------------------------\n"
            "# Boot (local dev only"
        )
        if marker in src:
            src = src.replace(marker, PENDING_ENDPOINT + "\n" + marker, 1)
        else:
            src = src.rstrip() + "\n" + PENDING_ENDPOINT
            warn("boot marker not found — endpoint appended at EOF")
    else:
        warn("app.py already has /api/monitor/pending-hourly")

    p.write_text(src, **WRITE_ENC)
    ok("app.py")


# ======================================================================
# 4. templates/index.html
# ======================================================================
MONITOR_SECTION = '''
  <!-- =================== PENDING MONITOR =================== -->
  <section id="view-monitor" class="view">
    <div class="zernio-header">
      <div class="zernio-title">
        📈 Pending over time
        <span class="badge">hourly</span>
      </div>
      <div class="zernio-actions">
        <select id="monitor-hours" class="btn" style="min-height:36px">
          <option value="24">Last 24h</option>
          <option value="48">Last 48h</option>
          <option value="168" selected>Last 7d</option>
        </select>
      </div>
    </div>
    <div id="monitor-body"></div>
  </section>
'''

MONITOR_JS = r'''
// -----------------------------------------------------
// PENDING MONITOR
// -----------------------------------------------------
async function loadMonitor() {
  const hours = ($("monitor-hours") || {}).value || 168;
  $("monitor-body").innerHTML = `<div class="empty">Loading…</div>`;
  try {
    const r = await fetch(`/api/monitor/pending-hourly?hours=${hours}`);
    const d = await r.json();
    if (!d.success) throw new Error(d.error || "failed");
    const rows = d.rows || [];

    if (!rows.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">No hourly readings yet. Cron writes one per hour.</div>`;
      return;
    }

    const byNiche = {};
    rows.forEach(r => {
      (byNiche[r.niche] = byNiche[r.niche] || []).push(r);
    });

    $("monitor-body").innerHTML = Object.entries(byNiche).map(([niche, pts]) => {
      const max = Math.max(1, ...pts.map(p => p.pending || 0));
      const w = 600, h = 90, pad = 6;
      const step = pts.length > 1 ? (w - pad * 2) / (pts.length - 1) : 0;

      const path = pts.map((p, i) => {
        const x = pad + i * step;
        const y = h - pad - ((p.pending || 0) / max) * (h - pad * 2);
        return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
      }).join(" ");

      const drops = [];
      for (let i = 1; i < pts.length; i++) {
        const diff = (pts[i - 1].pending || 0) - (pts[i].pending || 0);
        if (diff > 0) drops.push({
          from: pts[i - 1].captured_at,
          to:   pts[i].captured_at,
          before: pts[i - 1].pending,
          after:  pts[i].pending,
          diff,
        });
      }

      const first = pts[0], last = pts[pts.length - 1];

      return `
        <div class="card" style="margin-bottom:16px">
          <div class="top">
            <div class="name">${esc(niche)}</div>
            <span class="pill ${last.pending > 0 ? "staging" : "direct"}">
              ${last.pending} pending now
            </span>
          </div>

          <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:90px;display:block">
            <path d="${path}" fill="none" stroke="var(--accent2)" stroke-width="2"/>
            ${pts.map((p, i) => {
              const x = pad + i * step;
              const y = h - pad - ((p.pending || 0) / max) * (h - pad * 2);
              return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.5"
                        fill="var(--accent2)"><title>${esc(fmtDate(p.captured_at))}: ${p.pending}</title></circle>`;
            }).join("")}
          </svg>

          <div style="display:flex;justify-content:space-between;color:var(--muted);
                      font-size:0.7rem;margin-top:4px">
            <span>${esc(fmtDate(first.captured_at))}</span>
            <span>max ${max}</span>
            <span>${esc(fmtDate(last.captured_at))}</span>
          </div>

          ${drops.length ? `
            <div style="margin-top:12px">
              <div style="font-size:0.68rem;font-weight:700;text-transform:uppercase;
                          letter-spacing:0.7px;color:var(--muted);margin-bottom:6px">
                Drops detected
              </div>
              ${drops.map(dr => `
                <div style="display:flex;justify-content:space-between;gap:8px;
                            padding:6px 10px;background:var(--panel2);
                            border-radius:6px;margin-bottom:4px;font-size:0.78rem">
                  <span style="color:var(--danger-soft);font-weight:700">−${dr.diff}</span>
                  <span style="color:var(--muted);font-size:0.72rem;text-align:right">
                    ${esc(fmtDate(dr.from))}<br>→ ${esc(fmtDate(dr.to))}
                  </span>
                  <span style="color:var(--muted-2);font-size:0.72rem">
                    ${dr.before} → ${dr.after}
                  </span>
                </div>`).join("")}
            </div>` : ""}
        </div>`;
    }).join("");
  } catch (e) {
    $("monitor-body").innerHTML =
      `<div class="empty err">Error: ${esc(e.message)}</div>`;
  }
}

document.addEventListener("change", (e) => {
  if (e.target && e.target.id === "monitor-hours") loadMonitor();
});
'''


def patch_index():
    log("Patching templates/index.html")
    p = ROOT / "templates" / "index.html"
    if not p.exists():
        die("templates/index.html not found")

    backup(p)
    src = p.read_text(**READ_ENC)

    if 'data-nav="monitor"' not in src:
        src = src.replace(
            '    <button data-nav="log" role="tab">📜 Sent Log</button>\n',
            '    <button data-nav="log" role="tab">📜 Sent Log</button>\n'
            '    <button data-nav="monitor" role="tab">📈 Pending</button>\n',
            1,
        )
    else:
        warn("nav button already present")

    if 'id="view-monitor"' not in src:
        anchor = '    <div id="log-body"></div>\n  </section>\n\n</div>'
        if anchor in src:
            src = src.replace(
                anchor,
                '    <div id="log-body"></div>\n  </section>\n'
                + MONITOR_SECTION + '\n</div>',
                1,
            )
        else:
            fallback = "</div>\n\n<script>"
            if fallback in src:
                src = src.replace(
                    fallback,
                    MONITOR_SECTION + "\n</div>\n\n<script>",
                    1,
                )
                warn("log view anchor not found — used <script> fallback")
            else:
                warn("could not find insertion point for monitor view")
    else:
        warn("monitor view already present")

    if 'if (t === "monitor") loadMonitor();' not in src:
        src = src.replace(
            '    if (t === "log") loadLog();\n',
            '    if (t === "log") loadLog();\n'
            '    if (t === "monitor") loadMonitor();\n',
            1,
        )

    if "async function loadMonitor" not in src:
        anchor = "loadDashboard();"
        if anchor in src:
            idx = src.rfind(anchor)
            src = src[:idx] + MONITOR_JS + "\n" + src[idx:]
        else:
            src = src.rstrip() + "\n" + MONITOR_JS
            warn("loadDashboard() anchor not found — JS appended at EOF")
    else:
        warn("loadMonitor already present")

    p.write_text(src, **WRITE_ENC)
    ok("templates/index.html")


# ======================================================================
# 5. vercel.json (optional)
# ======================================================================
def patch_vercel():
    p = ROOT / "vercel.json"
    if not p.exists():
        warn("vercel.json not present — skipping (add cron schedule manually if needed)")
        return
    log("Checking vercel.json")
    import json
    try:
        cfg = json.loads(p.read_text(**READ_ENC))
    except Exception as e:
        warn(f"vercel.json invalid JSON: {e}")
        return

    crons = cfg.get("crons") or []
    has_hourly = any(
        c.get("path") == "/api/cron" and c.get("schedule") == "0 * * * *"
        for c in crons
    )
    if has_hourly:
        ok("vercel.json already has hourly /api/cron")
        return

    backup(p)
    crons.append({"path": "/api/cron", "schedule": "0 * * * *"})
    cfg["crons"] = crons
    p.write_text(json.dumps(cfg, indent=2) + "\n", **WRITE_ENC)
    ok("vercel.json (added hourly /api/cron)")


# ======================================================================
# main
# ======================================================================
def main():
    print(f"\nProject root: {ROOT}")
    print(f"Backups:      {BACKUP_DIR}\n")

    patch_db()
    patched_cron = patch_cron()
    patch_app(snapshot_in_cron=patched_cron)
    patch_index()
    patch_vercel()

    print("\n\033[1;32mAll patches applied.\033[0m")
    print(f"Originals backed up to: {BACKUP_DIR}")
    print("\nNext steps:")
    print("  1. Restart the app:  python app.py")
    print("  2. Hit once:         curl \"http://localhost:5050/api/cron?dry=0\"")
    print("  3. Open the UI and click the 📈 Pending tab")
    print("  4. Verify:           SELECT * FROM pending_hourly ORDER BY captured_at DESC LIMIT 10;")


if __name__ == "__main__":
    main()