#!/usr/bin/env python3
"""
patch.py — Pending tab: 3-card summary (now / 1h ago / 2h ago)

What it does
------------
1. templates/index.html
   - Adds #monitor-summary grid rule (2 cols mobile, 3 cols tablet+)
   - Replaces the summary-cards block in loadMonitor() with the
     3-card version (Pending now, Pending 1h ago, Pending 2h ago)
     including a pendingAt(hoursAgo) helper that picks the snapshot
     closest to "now - N hours" from the pts array.

No backend changes required.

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


def fail(msg):
    print(f"❌  {msg}")
    sys.exit(1)


def ok(msg):
    print(f"✅  {msg}")


# ------------------------------------------------------------------
# 1. CSS — add #monitor-summary grid rules
# ------------------------------------------------------------------
CSS_SENTINEL = "#monitor-summary"
CSS_RULE_MOBILE = """
    #monitor-summary {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
"""
CSS_RULE_TABLET = """
      #monitor-summary {
        grid-template-columns: repeat(3, minmax(0, 1fr));
      }
"""


def patch_css(html):
    if CSS_SENTINEL in html:
        ok("CSS: #monitor-summary rule already present — skipping")
        return html

    # Add mobile rule right after the base .stats span rule
    anchor_mobile = ".stat span {"
    idx = html.find(anchor_mobile)
    if idx == -1:
        fail("Could not find `.stat span {` in index.html")

    # Find end of that .stat span { ... } block (next '}')
    close = html.find("}", idx)
    if close == -1:
        fail("Could not find end of `.stat span` block")
    insert_mobile = close + 1

    html = html[:insert_mobile] + CSS_RULE_MOBILE + html[insert_mobile:]

    # Add tablet rule inside @media (min-width: 640px)
    media_anchor = "@media (min-width: 640px) {"
    media_idx = html.find(media_anchor)
    if media_idx == -1:
        fail("Could not find `@media (min-width: 640px)` block")
    # Insert near the top of that media block, right after the `:root` line
    root_anchor = ":root { --shell-pad: var(--s-5); }"
    root_idx = html.find(root_anchor, media_idx)
    if root_idx == -1:
        fail("Could not find `:root { --shell-pad: var(--s-5); }` inside media block")
    insert_tablet = html.find("\n", root_idx) + 1
    html = html[:insert_tablet] + CSS_RULE_TABLET + html[insert_tablet:]

    ok("CSS: added #monitor-summary grid rules (2-col mobile / 3-col tablet)")
    return html


# ------------------------------------------------------------------
# 2. JS — replace summary cards block in loadMonitor()
# ------------------------------------------------------------------
OLD_SUMMARY_START = "    // ---- Summary cards ----"
OLD_SUMMARY_END   = "$(\"monitor-summary\").innerHTML = `"

NEW_SUMMARY_BLOCK = r'''    // ---- Summary cards ----
    const totalPendingNow = summaryRows.reduce((s, r) => s + (r.pending || 0), 0);
    const latestPt = pts.length ? pts[pts.length - 1] : null;

    // Pick the snapshot closest to "now - N hours".
    function pendingAt(hoursAgo) {
      if (!pts.length) return null;
      const target = Date.now() - hoursAgo * 3600 * 1000;
      let best = null, bestDiff = Infinity;
      for (const p of pts) {
        const diff = Math.abs(new Date(p.t).getTime() - target);
        if (diff < bestDiff) { bestDiff = diff; best = p; }
      }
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
    const p1hSub = p1h ? `Δ ${d1.text} · ${esc(fmtDate(p1h.t))}` : "no snapshot";
    const p2hSub = p2h ? `Δ ${d2.text} · ${esc(fmtDate(p2h.t))}` : "no snapshot";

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
'''


def patch_js(html):
    if "Pending 1h ago" in html and "Pending 2h ago" in html:
        ok("JS: 3-card summary already present — skipping")
        return html

    if OLD_SUMMARY_START not in html:
        fail("Could not find '// ---- Summary cards ----' in loadMonitor()")

    start = html.find(OLD_SUMMARY_START)

    # Find the end of the old summary block: from start to the line
    # just after "$("monitor-summary").innerHTML = `...`;" closing backtick.
    marker = '$("monitor-summary").innerHTML = `'
    m_idx = html.find(marker, start)
    if m_idx == -1:
        fail("Could not find `$(\"monitor-summary\").innerHTML = ` in loadMonitor()")

    # Find the closing backtick of that template literal — it ends with
    #   `;
    # We search for the pattern "`;" after m_idx
    end_literal = html.find("`;", m_idx)
    if end_literal == -1:
        fail("Could not find closing backtick of monitor-summary template")

    end_idx = end_literal + 2  # include the `;

    # Walk to end of line so we don't leave a trailing newline mismatch
    nl = html.find("\n", end_idx)
    if nl != -1:
        end_idx = nl + 1

    new_html = html[:start] + NEW_SUMMARY_BLOCK + html[end_idx:]
    ok("JS: replaced summary cards with 3-card (now / 1h / 2h) version")
    return new_html


def main():
    print("=" * 60)
    print("🔧  patch.py — Pending tab 3-card summary")
    print("=" * 60)

    if not os.path.exists(INDEX_HTML):
        fail(f"templates/index.html not found at {INDEX_HTML}")

    html = read(INDEX_HTML)
    html = patch_css(html)
    html = patch_js(html)
    write(INDEX_HTML, html)

    print("=" * 60)
    print("✅  Patch complete.")
    print()
    print("Next steps:")
    print("  1. git add templates/index.html && git commit && git push")
    print("  2. Wait for Vercel Ready → hard reload (Ctrl+Shift+R)")
    print("  3. Pending tab should now show 3 cards:")
    print("       Pending now | Pending 1h ago (Δ) | Pending 2h ago (Δ)")
    print("  4. Ensure external cron hits /api/cron/snapshot hourly so")
    print("     the 1h/2h lookups find real snapshots to compare against.")
    print("=" * 60)


if __name__ == "__main__":
    main()