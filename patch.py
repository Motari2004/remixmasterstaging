#!/usr/bin/env python3
"""
patch.py — apply the aggregate pending-trend patch.

What it does
------------
1. app.py:
   Insert /api/snapshot/total-history route right after api_snapshot_history.

2. templates/index.html:
   Replace the loadMonitor() block with the aggregate-total chart version.

Idempotent: re-running is safe; each edit is guarded by a sentinel check.

Usage
-----
    cd <project root>          # where app.py lives
    python patch.py
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
APP_PY = os.path.join(HERE, "app.py")
INDEX_HTML = os.path.join(HERE, "templates", "index.html")


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
def read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def fail(msg):
    print(f"❌  {msg}")
    sys.exit(1)


def ok(msg):
    print(f"✅  {msg}")


# ------------------------------------------------------------------
# Patch 1: app.py — add /api/snapshot/total-history
# ------------------------------------------------------------------
TOTAL_HISTORY_ROUTE = '''

@app.route("/api/snapshot/total-history")
def api_snapshot_total_history():
    """
    Aggregate pending count across ALL niches per snapshot hour.
    Returns oldest-first series for the overall trend chart.

    Query params:
      ?hours=N   (default 168)
    """
    hours = int(request.args.get("hours", 168))
    try:
        with conn().cursor() as cur:
            cur.execute("""
                WITH buckets AS (
                    SELECT
                        date_trunc('hour', taken_at) AS bucket,
                        SUM(pending_count) AS pending
                      FROM staging_snapshots
                     WHERE taken_at >= NOW() - (%s || ' hours')::interval
                     GROUP BY 1
                     ORDER BY 1
                )
                SELECT bucket AS taken_at, pending
                  FROM buckets
                 ORDER BY bucket ASC
            """, (hours,))
            rows = cur.fetchall()
        return jsonify(success=True, hours=hours, rows=rows)
    except Exception as e:
        return jsonify(success=False, error=str(e)), 500

'''


def patch_app_py():
    text = read(APP_PY)

    if "api_snapshot_total_history" in text:
        ok("app.py already has /api/snapshot/total-history — skipping")
        return

    # Insert after api_snapshot_history
    anchor = '@app.route("/api/snapshot/history")'
    if anchor not in text:
        fail(
            "Could not find /api/snapshot/history in app.py — "
            "make sure the snapshot patch has already been applied."
        )

    # Find the end of api_snapshot_history function: next '@app.route('
    idx = text.index(anchor)
    next_route = text.find("@app.route(", idx + len(anchor))
    if next_route == -1:
        # Insert at end of file
        insert_at = len(text)
    else:
        insert_at = next_route

    new_text = text[:insert_at] + TOTAL_HISTORY_ROUTE.lstrip("\n") + "\n\n" + text[insert_at:]

    # Make sure jsonify / request are imported (they already are in app.py)
    write(APP_PY, new_text)
    ok("app.py: inserted /api/snapshot/total-history")


# ------------------------------------------------------------------
# Patch 2: templates/index.html — replace loadMonitor()
# ------------------------------------------------------------------
NEW_LOADMONITOR = r'''// -----------------------------------------------------
// PENDING MONITOR (hourly snapshot + loss events) — aggregate view
// -----------------------------------------------------
let _monitorTimer = null;

async function loadMonitor() {
  const hours = ($("monitor-hours") || {}).value || 168;
  $("monitor-body").innerHTML = `<div class="empty">Loading…</div>`;
  $("monitor-losses").innerHTML = "";

  try {
    const [summaryRes, lossesRes, totalRes] = await Promise.all([
      fetch("/api/summary"),
      fetch("/api/snapshot/loss-events?limit=50"),
      fetch(`/api/snapshot/total-history?hours=${hours}`),
    ]);
    const summary = await summaryRes.json();
    const losses  = await lossesRes.json();
    const total   = await totalRes.json();

    const summaryRows = summary.rows || [];
    const lossRows    = losses.rows || [];
    const pts         = (total.rows || []).map(r => ({
      t: r.taken_at,
      pending: r.pending,
    }));

    // ---- Summary cards ----
    const totalPending = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const unresolvedLosses = lossRows.filter(l => !l.resolved).length;
    const totalLossAmount = lossRows
      .filter(l => !l.resolved)
      .reduce((s, l) => s + (l.loss || 0), 0);
    const latestTs = pts.length ? pts[pts.length - 1].t : null;

    $("monitor-summary").innerHTML = `
      <div class="stat"><strong>${totalPending}</strong><span>Pending now</span></div>
      <div class="stat"><strong>${summaryRows.length}</strong><span>Niches monitored</span></div>
      <div class="stat" style="${unresolvedLosses ? 'border-color:var(--danger)' : ''}">
        <strong style="color:${unresolvedLosses ? 'var(--danger-soft)' : 'var(--ok-soft)'}">${unresolvedLosses}</strong>
        <span>Unresolved loss events</span>
      </div>
      <div class="stat" style="${totalLossAmount ? 'border-color:var(--danger)' : ''}">
        <strong style="color:${totalLossAmount ? 'var(--danger-soft)' : 'var(--ok-soft)'}">−${totalLossAmount}</strong>
        <span>Total lost pending</span>
      </div>
    `;

    $("monitor-last").innerHTML = latestTs
      ? `Last snapshot: <b style="color:var(--accent2)">${esc(fmtDate(latestTs))}</b> · snapshots recorded hourly by <code>/api/cron/snapshot</code>`
      : `No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron.`;

    // ---- Loss events block ----
    if (lossRows.length) {
      $("monitor-losses").innerHTML = `
        <h2 class="section-title" style="margin-top:16px">
          ⚠️ Unexplained loss events
          <small>${lossRows.length} event(s), ${unresolvedLosses} unresolved</small>
        </h2>
        ${lossRows.map(l => `
          <div class="loss-row">
            <span class="loss-num">−${l.loss}</span>
            <span class="loss-meta">
              <b>${esc(l.niche)}</b> ·
              ${l.prev_pending} → ${l.curr_pending} pending ·
              detected ${esc(fmtDate(l.detected_at))}
              ${l.note ? `<br><span style="color:var(--muted-2)">${esc(l.note)}</span>` : ""}
            </span>
            <span class="loss-actions">
              ${l.resolved
                ? `<span class="loss-badge resolved">✓ resolved</span>`
                : `<button class="btn resolve-loss" data-loss-id="${l.id}" style="min-height:32px;padding:6px 10px;font-size:0.75rem">Mark resolved</button>`}
            </span>
          </div>
        `).join("")}
      `;

      $("monitor-losses").querySelectorAll(".resolve-loss").forEach(btn => {
        btn.addEventListener("click", async () => {
          const id = btn.dataset.lossId;
          btn.disabled = true;
          btn.textContent = "…";
          try {
            const r = await fetch(
              `/api/snapshot/loss-events/${id}/resolve`,
              {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ note: "manually resolved" }),
              }
            );
            const d = await r.json();
            if (!d.success) throw new Error(d.error || "failed");
            toast("Marked resolved");
            loadMonitor();
          } catch (e) {
            toast("Resolve failed: " + e.message, true);
            btn.disabled = false;
            btn.textContent = "Mark resolved";
          }
        });
      });
    }

    // ---- Aggregate trend chart ----
    if (!pts.length) {
      $("monitor-body").innerHTML =
        `<div class="empty">No snapshots yet. Click <b>📸 Snapshot now</b> or wait for the hourly cron to record the first point.</div>`;
      return;
    }

    const max = Math.max(1, ...pts.map(p => p.pending || 0));
    const w = 600, h = 140, pad = 10;
    const step = pts.length > 1 ? (w - pad * 2) / (pts.length - 1) : 0;

    const path = pts.map((p, i) => {
      const x = pad + i * step;
      const y = h - pad - ((p.pending || 0) / max) * (h - pad * 2);
      return `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(" ");

    // unexplained drops between consecutive hourly buckets
    const drops = [];
    for (let i = 1; i < pts.length; i++) {
      const diff = (pts[i - 1].pending || 0) - (pts[i].pending || 0);
      if (diff > 0) {
        drops.push({
          from: pts[i - 1].t,
          to:   pts[i].t,
          before: pts[i - 1].pending,
          after:  pts[i].pending,
          diff,
        });
      }
    }

    const first = pts[0], last = pts[pts.length - 1];

    $("monitor-body").innerHTML = `
      <div class="card" style="margin-bottom:16px">
        <div class="top">
          <div class="name">📈 Total pending — all niches</div>
          <span class="pill ${last.pending > 0 ? "staging" : "direct"}">
            ${last.pending} pending now
          </span>
        </div>

        <svg viewBox="0 0 ${w} ${h}" style="width:100%;height:140px;display:block">
          <path d="${path}" fill="none" stroke="var(--accent2)" stroke-width="2"/>
          ${pts.map((p, i) => {
            const x = pad + i * step;
            const y = h - pad - ((p.pending || 0) / max) * (h - pad * 2);
            return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.5"
                      fill="var(--accent2)"><title>${esc(fmtDate(p.t))}: ${p.pending} pending</title></circle>`;
          }).join("")}
        </svg>

        <div style="display:flex;justify-content:space-between;color:var(--muted);
                    font-size:0.7rem;margin-top:4px">
          <span>${esc(fmtDate(first.t))}</span>
          <span>max ${max}</span>
          <span>${esc(fmtDate(last.t))}</span>
        </div>

        ${drops.length ? `
          <div style="margin-top:12px">
            <div style="font-size:0.68rem;font-weight:700;text-transform:uppercase;
                        letter-spacing:0.7px;color:var(--muted);margin-bottom:6px">
              Drops in window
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
      </div>
    `;
  } catch (e) {
    $("monitor-body").innerHTML =
      `<div class="empty err">Error: ${esc(e.message)}</div>`;
  }
}
'''


def patch_index_html():
    text = read(INDEX_HTML)

    if "aggregate view" in text and "/api/snapshot/total-history" in text:
        ok("templates/index.html already patched — skipping")
        return

    # Find the start of the PENDING MONITOR block
    start_marker = "// PENDING MONITOR"
    start_idx = text.find(start_marker)
    if start_idx == -1:
        fail("Could not find '// PENDING MONITOR' block in index.html")

    # Rewind to the comment line above "// PENDING MONITOR"
    # (usually the "// -----------------------------------------------------" line)
    line_start = text.rfind("\n", 0, start_idx) + 1

    # Find the end: the "// Snapshot now button" comment (next block)
    end_marker = "// Snapshot now button"
    end_idx = text.find(end_marker, start_idx)
    if end_idx == -1:
        # Fallback: end at "document.addEventListener(\"change\""
        end_marker2 = 'document.addEventListener("change"'
        end_idx = text.find(end_marker2, start_idx)
        if end_idx == -1:
            fail("Could not find end of PENDING MONITOR block")
        # Walk back to the line start of that marker
        end_idx = text.rfind("\n", 0, end_idx) + 1
    else:
        # Walk back to the line start of "// Snapshot now button"
        end_idx = text.rfind("\n", 0, end_idx) + 1

    new_text = text[:line_start] + NEW_LOADMONITOR + "\n" + text[end_idx:]
    write(INDEX_HTML, new_text)
    ok("templates/index.html: replaced loadMonitor() with aggregate version")


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------
def main():
    print("=" * 60)
    print("🔧  patch.py — aggregate pending-trend patch")
    print("=" * 60)

    if not os.path.exists(APP_PY):
        fail(f"app.py not found at {APP_PY}")
    if not os.path.exists(INDEX_HTML):
        fail(f"templates/index.html not found at {INDEX_HTML}")

    patch_app_py()
    patch_index_html()

    print("=" * 60)
    print("✅  Patch complete.")
    print()
    print("Next steps:")
    print("  1. Deploy (or restart local server).")
    print("  2. Hit  GET /api/cron/snapshot   once to seed a snapshot.")
    print("  3. Open  📈 Pending  tab → click  📸 Snapshot now.")
    print("  4. Reload after the hourly cron runs a few times to see the trend line.")
    print("=" * 60)


if __name__ == "__main__":
    main()