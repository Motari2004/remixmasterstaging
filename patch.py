r"""
Patch app.py: insert CREATE TABLE IF NOT EXISTS staging_loss_events
guard before the SELECT in get_loss_events(), so the Vercel DB
self-creates the table on first request.

BEFORE RUNNING: confirm COLUMNS below matches your real table.
Get it from your LOCAL SQL editor with:

  SELECT string_agg(
           column_name || ' ' || data_type ||
           CASE WHEN character_maximum_length IS NOT NULL
                THEN '(' || character_maximum_length || ')' ELSE '' END ||
           CASE WHEN is_nullable = 'NO' THEN ' NOT NULL' ELSE '' END ||
           CASE WHEN column_default IS NOT NULL
                THEN ' DEFAULT ' || column_default ELSE '' END,
           ', ' ORDER BY ordinal_position
         )
  FROM information_schema.columns
  WHERE table_name = 'staging_loss_events';
"""
import re, shutil, datetime, ast, sys, os

TS = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
APP = r"C:\Users\PC\Desktop\staging-service\app.py"

# ---------------------------------------------------------------
# Column list — REPLACE with the real one from the query above.
# This is the reconstruction from how app.py uses the table.
# ---------------------------------------------------------------
COLUMNS = """
    id          BIGSERIAL PRIMARY KEY,
    niche       TEXT,
    video_id    TEXT,
    url         TEXT,
    title       TEXT,
    reason      TEXT,
    resolved    BOOLEAN DEFAULT FALSE,
    created_at  TIMESTAMPTZ DEFAULT NOW()
"""


def main():
    if not os.path.isfile(APP):
        print("❌ File not found: {}".format(APP))
        return 1

    src = open(APP, encoding="utf-8").read()

    if "CREATE TABLE IF NOT EXISTS staging_loss_events" in src:
        print("✅ Guard already present — nothing to do.")
        return 0

    fn = re.search(r"def\s+get_loss_events\s*\(", src)
    if not fn:
        print("❌ Could not find `def get_loss_events(` in app.py")
        return 1

    sel = re.search(r"SELECT\s+\*\s+FROM\s+staging_loss_events", src[fn.start():])
    if not sel:
        print("❌ Could not find `SELECT * FROM staging_loss_events` after get_loss_events")
        return 1

    insert_at = fn.start() + sel.start()
    exe = src.rfind("cur.execute(", fn.start(), insert_at)
    if exe == -1:
        print("❌ Could not find cur.execute( before the SELECT")
        return 1
    line_start = src.rfind("\n", 0, exe) + 1

    # Build the guard, indented to match the function body
    body = "\n".join("    " + ln.strip() for ln in COLUMNS.strip().splitlines())
    guard = (
        '    cur.execute("""\n'
        '        CREATE TABLE IF NOT EXISTS staging_loss_events (\n'
        + "\n".join("        " + ln.strip() for ln in COLUMNS.strip().splitlines()) + "\n"
        '        )\n'
        '    """)\n'
    )

    backup = "{}.bak.{}".format(APP, TS)
    shutil.copy2(APP, backup)
    print("📦 Backup: {}".format(backup))

    new_src = src[:line_start] + guard + src[line_start:]

    try:
        ast.parse(new_src)
    except SyntaxError as e:
        print("❌ Syntax error after insert: {}".format(e))
        print("   app.py NOT modified.")
        return 1

    open(APP, "w", encoding="utf-8").write(new_src)
    print("✅ Inserted CREATE TABLE IF NOT EXISTS guard into get_loss_events")
    print("   (before the SELECT, same cursor context)")
    return 0


if __name__ == "__main__":
    sys.exit(main())