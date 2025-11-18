import httpx, os

API_KEY = os.getenv("GEMINI_API_KEY")
MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

payload = {
    "contents": [{"parts": [{"text": "Resuma em 3 linhas as principais mudanças de um painel de BI hipotético."}]}],
    "generationConfig": {"maxOutputTokens": 256},
}

with httpx.Client(timeout=30) as client:
    r = client.post(url, params={"key": API_KEY}, json=payload)
    print("Status:", r.status_code)
    print("Body:", r.text[:500])
