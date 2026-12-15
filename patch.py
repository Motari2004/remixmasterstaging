#!/usr/bin/env python3
"""
patch.py — fix: define latestTs in loadMonitor()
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


def main():
    if not os.path.exists(INDEX_HTML):
        fail(f"Not found: {INDEX_HTML}")

    html = read(INDEX_HTML)

    if "const latestTs = latestPt ? latestPt.t : null;" in html:
        ok("latestTs already defined — nothing to do")
        return

    needle = "const latestPt = pts.length ? pts[pts.length - 1] : null;"
    if needle not in html:
        fail("Could not find `const latestPt = ...` line in loadMonitor()")

    # Insert latestTs right after latestPt
    insert = needle + "\n    const latestTs = latestPt ? latestPt.t : null;"
    html = html.replace(needle, insert, 1)

    write(INDEX_HTML, html)
    ok("added: const latestTs = latestPt ? latestPt.t : null;")
    print("Next: git add templates/index.html && git commit && git push")


if __name__ == "__main__":
    main()