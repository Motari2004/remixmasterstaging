import json, shutil, datetime

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))
shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["oriongaming"] = {
    "label":             "Orion Gaming",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "_C6QxmFBhkv6rRv19m7MNc87YBjsxglbos0tEsEYqsw",
    "buffer_channel_id": "6b0deace8541f09ecbfd05db",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["oriongaming"] = ["oriongaming"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print("✅ Added oriongaming to staging-service/settings.json")
print("   Channel ID: 6b0deace8541f09ecbfd05db")
print("   Total NICHES: {}".format(len(niches)))