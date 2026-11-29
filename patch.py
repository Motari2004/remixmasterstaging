import datetime
import json
import shutil

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))
shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["kovaai"] = {
    "label":             "Kova AI",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "o9sCfhF2wh5nEH5Om9w3l4qJ8wzLmNqrF8lqpvaQ4p5",
    "buffer_channel_id": "6b0c0a418541f09ecbe2fd48",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["kovaai"] = ["kovaai"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print("✅ Added kovaai to staging-service/settings.json")
print("   Channel ID: 6b0c0a418541f09ecbe2fd48")
print("   Total NICHES: {}".format(len(niches)))