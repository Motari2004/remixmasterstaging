"""
Staging settings-only patch — adds billionaire_code niche to staging settings.json.
"""
import json, shutil, datetime, sys

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))

if "billionaire_code" in s.get("NICHES", {}):
    print("billionaire_code already in staging settings — nothing to do")
    sys.exit(0)

shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["billionaire_code"] = {
    "label":             "Billionaire Code",
    "publisher":         "buffer",
    "platform":          "youtube",
    "buffer_api_key":    "qmzGXNf2STbQde-o6hgcLGh8yT-cQPeY71CdETXzsjK",
    "buffer_channel_id": "6b12d3088541f09ecb43ff75",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["billionaire_code"] = ["billionaire_code"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

print("✅ Added billionaire_code to staging-service/settings.json")
print("   Channel ID: 6b12d3088541f09ecb43ff75")
print("   Total NICHES: {}".format(len(niches)))
print()
print("Restart staging app: Ctrl+C then python app.py")