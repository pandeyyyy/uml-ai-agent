import asyncio, os, httpx
from fastapi import HTTPException
from validate import clean

THINKING_OFF = os.environ.get("GEMINI_THINKING_OFF", "1") == "1"

async def gemini(client, key, model, system, user, json_mode=False):
    cfg = {"temperature": 0.2}
    if json_mode:
        cfg["responseMimeType"] = "application/json"
    if THINKING_OFF and model.startswith("gemini-2.5-flash"):
        cfg["thinkingConfig"] = {"thinkingBudget": 0}
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": cfg}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    for attempt in range(3):
        try:
            r = await client.post(url, headers={"x-goog-api-key": key}, json=body)
        except httpx.HTTPError as e:
            if attempt == 2:
                raise HTTPException(504, f"Gemini request failed: {e!r}")
            await asyncio.sleep(1.5 * (attempt + 1)); continue
        if r.status_code in (429, 500, 503) and attempt < 2:
            await asyncio.sleep(1.5 * (attempt + 1)); continue
        break
    try:
        data = r.json()
    except ValueError:
        raise HTTPException(502, "Non-JSON response from Gemini")
    if r.status_code != 200:
        raise HTTPException(r.status_code, data.get("error", {}).get("message", "Gemini error"))
    try:
        text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
    except (KeyError, IndexError):
        raise HTTPException(502, "Empty or blocked model response")
    return text.strip() if json_mode else clean(text)
