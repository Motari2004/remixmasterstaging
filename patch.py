import json, shutil, datetime

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))
shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["thecosmos"] = {
    "label":             "The Cosmos",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "T4AcVVtXff3eF30SRgjyRj8GdMgrH7_t3FXaUZXLCpy",
    "buffer_channel_id": "6b0b0cbe8541f09ecbd6149a",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["thecosmos"] = ["thecosmos"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

print("✅ Added thecosmos to staging-service/settings.json")
print("   Channel ID: 6b0b0cbe8541f09ecbd6149a")
print("   Total NICHES: {}".format(len(niches)))