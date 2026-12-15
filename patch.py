#!/usr/bin/env python3
"""
patch_html.py — HTML-only enhancements for the Pending tab.
Run from project root:  python patch_html.py
"""
import shutil, sys, time
from pathlib import Path

ROOT = Path.cwd()
HTML = ROOT / "templates" / "index.html"
BACKUP = ROOT / f".patch_html_backup_{time.strftime('%Y%m%d_%H%M%S')}"

if not HTML.exists():
    print(f"[x] {HTML} not found", file=sys.stderr)
    sys.exit(1)

src = HTML.read_text(encoding="utf-8", errors="replace")
BACKUP.mkdir(exist_ok=True)
shutil.copy2(HTML, BACKUP / "index.html")
print(f"[*] backup -> {BACKUP / 'index.html'}")

changed = False

# ------------------------------------------------------------------
# 1. Total banner + last-snapshot line above the per-niche cards
# ------------------------------------------------------------------
anchor_total = '    <div id="monitor-body"></div>\n'
new_total = (
    '    <div id="monitor-summary" class="stats" style="margin-bottom:16px"></div>\n'
    '    <div id="monitor-last" style="color:var(--muted);font-size:0.74rem;'
    'margin-bottom:12px"></div>\n'
    '    <div id="monitor-body"></div>\n'
)
if anchor_total in src and 'id="monitor-summary"' not in src:
    src = src.replace(anchor_total, new_total, 1)
    changed = True
    print("[+] added monitor-summary + monitor-last placeholders")
else:
    print("[=] summary placeholders already present or anchor missing")

# ------------------------------------------------------------------
# 2. Replace the loadMonitor() function body's tail to render summary
# ------------------------------------------------------------------
# Insert summary-render logic right before `$("monitor-body").innerHTML = Object.entries`
marker = '    $("monitor-body").innerHTML = Object.entries(byNiche).map'
summary_block = '''    // ---- overall summary ----
    const totalPending = rows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestHour = rows.reduce((a, r) =>
      (!a || new Date(r.captured_at) > new Date(a)) ? r.captured_at : a, null);
    const nicheCount = Object.keys(byNiche).length;
    const dropsTotal = Object.values(byNiche).reduce((acc, pts) => {
      let d = 0;
      for (let i = 1; i < pts.length; i++) {
        const diff = (pts[i - 1].pending || 0) - (pts[i].pending || 0);
        if (diff > 0) d += diff;
      }
      return acc + d;
    }, 0);
    $("monitor-summary").innerHTML = `
      <div class="stat"><strong>${totalPending}</strong><span>Pending (all niches)</span></div>
      <div class="stat"><strong>${nicheCount}</strong><span>Niche${nicheCount === 1 ? "" : "s"} monitored</span></div>
      <div class="stat"><strong>${rows.length}</strong><span>Hourly points</span></div>
      <div class="stat" style="${dropsTotal ? "border-color:var(--danger)" : ""}">
        <strong style="color:${dropsTotal ? "var(--danger-soft)" : "var(--ok-soft)"}">
          −${dropsTotal}
        </strong><span>Total drops in window</span>
      </div>`;
    $("monitor-last").innerHTML = latestHour
      ? `Last snapshot: <b style="color:var(--accent2)">${esc(fmtDate(latestHour))}</b> ·
         cron writes one per hour`
      : "";

'''
if marker in src and "// ---- overall summary ----" not in src:
    src = src.replace(marker, summary_block + marker, 1)
    changed = True
    print("[+] injected overall summary render")
else:
    print("[=] summary block already present or anchor missing")

# ------------------------------------------------------------------
# 3. Auto-refresh timer — refresh every 60s while monitor tab is active
# ------------------------------------------------------------------
timer_anchor = 'document.addEventListener("change", (e) => {\n  if (e.target && e.target.id === "monitor-hours") loadMonitor();\n});\n'
timer_js = '''let _monitorTimer = null;
function _startMonitorRefresh() {
  if (_monitorTimer) return;
  _monitorTimer = setInterval(() => {
    const v = document.getElementById("view-monitor");
    if (v && v.classList.contains("active")) loadMonitor();
  }, 60000);
}
document.addEventListener("change", (e) => {
  if (e.target && e.target.id === "monitor-hours") loadMonitor();
});
// start the refresh loop once on script load
_startMonitorRefresh();
'''
if timer_anchor in src and "_startMonitorRefresh" not in src:
    src = src.replace(timer_anchor, timer_js, 1)
    changed = True
    print("[+] added 60s auto-refresh while Pending tab is active")
else:
    print("[=] auto-refresh already present or anchor missing")

# ------------------------------------------------------------------
# 4. Empty-state: mention hourly cadence
# ------------------------------------------------------------------
empty_old = 'No hourly readings yet. Cron writes one per hour.'
empty_new = 'No hourly readings yet. The cron writes one row per Buffer niche per hour — hit /api/cron once to seed it.'
if empty_old in src and empty_new not in src:
    src = src.replace(empty_old, empty_new, 1)
    changed = True
    print("[+] improved empty-state hint")
else:
    print("[=] empty-state hint already improved")

# ------------------------------------------------------------------
# write back
# ------------------------------------------------------------------
if changed:
    HTML.write_text(src, encoding="utf-8")
    print(f"[+] wrote {HTML}")
    print("\nNext: restart the app and open the 📈 Pending tab.")
else:
    print("\nNo changes needed — file already up to date.")