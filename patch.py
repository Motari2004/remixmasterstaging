r"""
Patch templates/index.html:
  1) fmtDate: 24h en-GB -> 12h en-US with AM/PM (e.g. "5:53 PM")
  2) Run history "Niches" cell: undefined -> "—"
     (total-history response has no `niches` field)

Backs up index.html first, verifies both replacements landed,
rolls back if either pattern is missing.
"""
import shutil, datetime, sys, os

TS = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
HTML = r"C:\Users\PC\Desktop\staging-service\templates\index.html"


def main():
    if not os.path.isfile(HTML):
        print("❌ File not found: {}".format(HTML))
        return 1

    src = open(HTML, encoding="utf-8").read()
    orig = src
    changed = []

    # ---------------------------------------------------------------
    # 1) fmtDate: en-GB 2-digit hour -> en-US numeric hour + hour12
    # ---------------------------------------------------------------
    old_fmt = (
        '    return d.toLocaleString("en-GB", {\n'
        '      timeZone: "Africa/Nairobi",\n'
        '      year: "numeric", month: "short", day: "2-digit",\n'
        '      hour: "2-digit", minute: "2-digit",\n'
        '    });'
    )
    new_fmt = (
        '    return d.toLocaleString("en-US", {\n'
        '      timeZone: "Africa/Nairobi",\n'
        '      year: "numeric", month: "short", day: "2-digit",\n'
        '      hour: "numeric", minute: "2-digit", hour12: true,\n'
        '    });'
    )
    if old_fmt in src:
        src = src.replace(old_fmt, new_fmt, 1)
        changed.append("fmtDate -> 12h en-US")
    elif 'hour12: true' in src and '"en-US"' in src:
        print("   fmtDate already 12h — skipping")
    else:
        print("❌ Could not find fmtDate block (en-GB / 2-digit hour).")
        print("   Open index.html, find `function fmtDate`, paste it here.")
        return 1

    # ---------------------------------------------------------------
    # 2) Niches cell: undefined -> "—"
    #    The total-history rows have no `niches` field, so map it.
    # ---------------------------------------------------------------
    old_niches = '        niches: p.niches,\n'
    new_niches = '        niches: (p.niches == null ? "—" : p.niches),\n'
    if old_niches in src:
        src = src.replace(old_niches, new_niches, 1)
        changed.append('Niches undefined -> "—"')
    elif 'p.niches == null' in src:
        print("   niches mapping already guarded — skipping")
    else:
        print("❌ Could not find `niches: p.niches,` line.")
        print("   Open index.html, search `niches: p.niches` and paste the block.")
        return 1

    if src == orig:
        print("✅ Nothing to change — both fixes already present.")
        return 0

    backup = "{}.bak.{}".format(HTML, TS)
    shutil.copy2(HTML, backup)
    print("📦 Backup: {}".format(backup))

    open(HTML, "w", encoding="utf-8").write(src)
    for c in changed:
        print("✅ " + c)
    print("Done. Redeploy to Vercel (or restart the 5002 app if serving locally).")
    return 0


if __name__ == "__main__":
    sys.exit(main())