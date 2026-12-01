"""
Staging settings-only patch — adds funnyworld niche to staging settings.json.
"""
import json, shutil, datetime, sys

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))

if "funnyworld" in s.get("NICHES", {}):
    print("funnyworld already in staging settings — nothing to do")
    sys.exit(0)

shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["funnyworld"] = {
    "label":             "Funny World",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "_C6QxmFBhkv6rRv19m7MNc87YBjsxglbos0tEsEYqsw",
    "buffer_channel_id": "6b0e76f98541f09ecb054361",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["funnyworld"] = ["funnyworld"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

print("✅ Added funnyworld to staging-service/settings.json")
print("   Channel ID: 6b0e76f98541f09ecb054361")
print("   Total NICHES: {}".format(len(niches)))
print()
print("Restart staging app: Ctrl+C then python app.py")