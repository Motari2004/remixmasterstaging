import json
import os
import urllib.request

BASE_DIR = r"C:\Users\PC\Desktop\remixmaster"
SETTINGS_PATH = os.path.join(BASE_DIR, "settings.json")
AI_ENGINE_PATH = os.path.join(BASE_DIR, "ai_engine.py")

with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
    settings = json.load(f)

niches = settings.get("NICHES", {})
bc = niches.get("billionaire_code")
print("Niche 'billionaire_code' in settings.json:", bool(bc))
if bc:
    print("  buffer_channel_id:", bc.get("buffer_channel_id"))
    print("  publisher:", bc.get("publisher"))
    print("  ai_profile:", bc.get("ai_profile"))

with open(AI_ENGINE_PATH, "r", encoding="utf-8") as f:
    ai_src = f.read()
print("Profile 'billionaire_code' in ai_engine.py:", '"billionaire_code"' in ai_src or "'billionaire_code'" in ai_src)

# Verify Buffer GraphQL channel query for Billionaire Code
api_key = (bc or {}).get("buffer_api_key") or "qmzGXNf2STbQde-o6hgcLGh8yT-cQPeY71CdETXzsjK"
org_id = (bc or {}).get("buffer_organization_id") or "6b12cd19598c59d9e661ce63"
payload = json.dumps({
    "query": f'query {{ channels(input: {{ organizationId: "{org_id}" }}) {{ id name service }} }}'
}).encode("utf-8")

req = urllib.request.Request(
    "https://api.buffer.com",
    data=payload,
    headers={
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    },
    method="POST",
)
with urllib.request.urlopen(req, timeout=15) as resp:
    body = json.loads(resp.read().decode("utf-8"))
print("Buffer channels response:", body)