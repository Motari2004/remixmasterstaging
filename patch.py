import json, shutil, datetime

SETTINGS = r"C:\Users\PC\Desktop\staging-service\settings.json"
ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

s = json.load(open(SETTINGS, encoding="utf-8"))
shutil.copy2(SETTINGS, "{}.bak.{}".format(SETTINGS, ts))
print("📦 Backup: {}.bak.{}".format(SETTINGS, ts))

niches = s.setdefault("NICHES", {})

niches["oldschooltoons"] = {
    "label":             "Old School Toons",
    "publisher":         "buffer",
    "platform":          "facebook",
    "buffer_api_key":    "UyN3GLhCfm4a3_SJOUFRI_qRhkAU_576LizEd1SIreM",
    "buffer_channel_id": "6b0d6a158541f09ecbf539ec",
    "channel_link":      "",
    "email":             "",
}

groups = s.setdefault("NICHE_GROUPS", {})
groups["oldschooltoons"] = ["oldschooltoons"]

json.dump(s, open(SETTINGS, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

print("✅ Added oldschooltoons to staging-service/settings.json")
print("   Channel ID: 6b0d6a158541f09ecbf539ec")
print("   Total NICHES: {}".format(len(niches)))