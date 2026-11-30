import datetime
import json
import shutil

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))
shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})
niches["bassvoltage"] = {
    "label":             "Bass Voltage",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "UyN3GLhCfm4a3_SJOUFRI_qRhkAU_576LizEd1SIreM",
    "buffer_channel_id": "6b0d15218541f09ecbf1b9a6",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["bassvoltage"] = ["bassvoltage"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
print("✅ Added bassvoltage to staging-service/settings.json")
print("   Channel ID: 6b0d15218541f09ecbf1b9a6")
print("   Total NICHES: {}".format(len(niches)))