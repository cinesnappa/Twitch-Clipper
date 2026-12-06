"""Gemini copywriting, the Clip Court judge's script, and the judge's voice.

Script: Gemini (retried) -> stock template.
Voice:  Gemini TTS (voice from config, retried, TTS models auto-discovered) -> edge-tts backup -> text only.
The Gemini key is only ever sent in the x-goog-api-key header and never logged.
"""
import asyncio
import base64
import json
import logging
import os
import random
import re
import subprocess
import time
import wave

import requests

log = logging.getLogger("clipper")

API = "https://generativelanguage.googleapis.com/v1beta"
VERDICTS = ("GUILTY", "NOT GUILTY", "CASE DISMISSED")


def _key():
    return os.environ.get("GEMINI_API_KEY", "").strip()


def _post(model, body, timeout=60):
    return requests.post(
        f"{API}/models/{model}:generateContent",
        headers={"x-goog-api-key": _key(), "Content-Type": "application/json"},
        json=body,
        timeout=timeout,
    )


_MODELS_CACHE = None


def list_models():
    """Model names (without 'models/') that support generateContent."""
    global _MODELS_CACHE
    if _MODELS_CACHE is not None:
        return _MODELS_CACHE
    names = []
    if not _key():
        _MODELS_CACHE = names
        return names
    try:
        url, token = f"{API}/models", None
        for _ in range(10):
            params = {"pageSize": 200}
            if token:
                params["pageToken"] = token
            r = requests.get(url, headers={"x-goog-api-key": _key()}, params=params, timeout=30)
            if r.status_code != 200:
                log.warning("gemini: list models HTTP %s", r.status_code)
                break
            data = r.json()
            for m in data.get("models", []):
                if "generateContent" in m.get("supportedGenerationMethods", []):
                    names.append(m["name"].split("/", 1)[-1])
            token = data.get("nextPageToken")
            if not token:
                break
    except requests.RequestException as e:
        log.warning("gemini: list models failed (%s)", type(e).__name__)
    _MODELS_CACHE = names
    return names


def pick_text_models(preferred):
    avail = list_models()
    if not avail:
        return list(preferred)
    bad = ("tts", "image", "audio", "live", "embedding", "vision", "robotics", "computer-use", "lite")

    def ver(m):
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", m)
        return float(v.group(1)) if v else 0.0

    found = [m for m in avail if "flash" in m and not any(b in m for b in bad)]
    found.sort(key=lambda m: (-ver(m), "preview" in m or "exp" in m, len(m)))
    out = found[:3] + [m for m in preferred if m in avail and m not in found[:3]]
    return out or list(preferred)


def pick_tts_models(preferred):
    avail = list_models()
    tts = [m for m in avail if "tts" in m]
    out = [m for m in preferred if m in tts] + sorted([m for m in tts if m not in preferred], key=lambda m: ("flash" not in m, m))
    return out or list(preferred)


# ---------------------------------------------------------------- copywriting

PROMPT = """You write viral YouTube Shorts / Instagram Reels / TikTok copy for CineSnappa, a channel that reposts Twitch clips (with credit) as a comedy series called CLIP COURT. In every episode a robot judge, JUDGE.EXE, puts the streamer "on trial" for what happens in the clip.

Clip facts:
- Streamer (display name): {streamer}
- Twitch login: {login}
- Game / category: {game}
- Clip title: {title}
- Views: {views}
- Duration: {duration:.0f}s
- Transcript (auto, may be wrong): {transcript}

Return ONLY JSON with these keys:
{{
 "safe": true/false   (false if the clip is sexual, explicit, hateful/slurs, real violence, self-harm, or otherwise not brand-safe),
 "unsafe_reason": "" ,
 "hook": "on-screen title, ALL CAPS, max 6 words, curiosity-driven, no emojis",
 "youtube_title": "max 80 chars, punchy, mentions the streamer, ends with #Shorts",
 "youtube_description": "1-2 sentences, no hashtags",
 "instagram_caption": "1-2 punchy sentences, may use 1-2 emojis, no hashtags",
 "instagram_hashtags": ["#..."]  (exactly 5),
 "tiktok_caption": "1 short punchy sentence in TikTok style, may use 1 emoji, no hashtags",
 "tiktok_hashtags": ["#..."]  (4 or 5),
 "charge": "the funny mock-legal charge, max 7 words, e.g. 'First-degree rage quit in a public lobby'",
 "ruling": "the judge's ruling, 1 or 2 short deadpan funny sentences, max 20 words, explaining the verdict; do not say the score",
 "verdict": "GUILTY" or "NOT GUILTY" or "CASE DISMISSED",
 "score": integer 1-10 (how hard the clip goes)
}}
Keep everything clean (no slurs, no sexual jokes). Do not invent facts that are not in the clip info."""


def _clean_json(text):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)


def gemini_copy(meta, transcript, cfg):
    """Returns (dict, source) where source is 'gemini' or 'template'."""
    if not _key():
        log.warning("gemini: no GEMINI_API_KEY; using stock lines")
        return template_copy(meta), "template"
    prompt = PROMPT.format(
        streamer=meta["streamer"], login=meta["login"], game=meta["game"] or "Unknown",
        title=meta["title"], views=meta["views"], duration=meta["duration"],
        transcript=(transcript or "(no speech detected)")[:3000],
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
    }
    waits = [20, 45, 90]
    models = pick_text_models(cfg.get("gemini_text_models", []))
    for attempt in range(4):
        for model in models:
            try:
                r = _post(model, body)
            except requests.RequestException as e:
                log.warning("gemini copy: %s %s", model, type(e).__name__)
                continue
            if r.status_code == 200:
                try:
                    data = r.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"]
                    out = _validate_copy(_clean_json(text), meta)
                    log.info("gemini copy: ok (%s)", model)
                    return out, "gemini"
                except Exception as e:  # malformed answer: try next model
                    log.warning("gemini copy: %s bad answer (%s)", model, type(e).__name__)
                    continue
            log.warning("gemini copy: %s HTTP %s", model, r.status_code)
        if attempt < 3:
            log.info("gemini copy: retrying in %ss", waits[attempt])
            time.sleep(waits[attempt])
    log.warning("gemini copy: giving up; using stock lines")
    return template_copy(meta), "template"


def _tags(items, n):
    out = []
    for t in items or []:
        t = "#" + re.sub(r"[^A-Za-z0-9_]", "", str(t).lstrip("#"))
        if len(t) > 1 and t.lower() not in [x.lower() for x in out]:
            out.append(t)
    return out[:n]


def _validate_copy(d, meta):
    verdict = str(d.get("verdict", "GUILTY")).upper().strip()
    if verdict not in VERDICTS:
        verdict = "GUILTY"
    try:
        score = max(1, min(10, int(round(float(d.get("score", 7))))))
    except (TypeError, ValueError):
        score = 7
    hook = re.sub(r"\s+", " ", str(d.get("hook", "")).upper()).strip() or template_copy(meta)["hook"]
    hook = " ".join(hook.split()[:7])
    base = template_copy(meta)
    return {
        "safe": bool(d.get("safe", True)),
        "unsafe_reason": str(d.get("unsafe_reason", "")),
        "hook": hook,
        "youtube_title": str(d.get("youtube_title") or base["youtube_title"])[:95],
        "youtube_description": str(d.get("youtube_description") or base["youtube_description"]),
        "instagram_caption": str(d.get("instagram_caption") or base["instagram_caption"]),
        "instagram_hashtags": _tags(d.get("instagram_hashtags"), 5) or base["instagram_hashtags"],
        "tiktok_caption": str(d.get("tiktok_caption") or base["tiktok_caption"]),
        "tiktok_hashtags": _tags(d.get("tiktok_hashtags"), 5) or base["tiktok_hashtags"],
        "charge": str(d.get("charge") or base["charge"]).strip().rstrip("."),
        "ruling": str(d.get("ruling") or base["ruling"]).strip(),
        "verdict": verdict,
        "score": score,
    }


STOCK_CHARGES = [
    "Disturbing the peace of chat",
    "First-degree chaos on a live stream",
    "Aggravated overreaction in a public lobby",
    "Reckless endangerment of the vibe",
    "Grand theft of the spotlight",
]
STOCK_RULINGS = {
    "GUILTY": "The evidence is clear and chat saw everything. This court finds the defendant guilty of pure entertainment.",
    "NOT GUILTY": "After careful review, the defendant was simply built different. This court finds no crime here.",
    "CASE DISMISSED": "This court has seen many things today. None of them make sense. Case dismissed.",
}


def template_copy(meta):
    rnd = random.Random(meta.get("id", ""))
    name = meta["streamer"]
    game = meta.get("game") or "Twitch"
    verdict = rnd.choice(["GUILTY", "GUILTY", "NOT GUILTY", "CASE DISMISSED"])
    words = re.sub(r"[^A-Za-z0-9 ']", " ", meta.get("title", "")).upper().split()
    hook = " ".join(words[:6]) if len(words) >= 2 else f"{name.upper()} DID WHAT?!"
    tag = "#" + re.sub(r"[^A-Za-z0-9]", "", name)
    gtag = "#" + re.sub(r"[^A-Za-z0-9]", "", game)
    return {
        "safe": True,
        "unsafe_reason": "",
        "hook": hook,
        "youtube_title": f"{name} on trial in Clip Court ⚖️ #Shorts",
        "youtube_description": f"{name} goes on trial in Clip Court for this {game} moment.",
        "instagram_caption": f"{name} is on trial for this one 😭",
        "instagram_hashtags": _tags([tag, "#twitch", "#twitchclips", gtag, "#streamer"], 5),
        "tiktok_caption": f"{name} really did this live 😭",
        "tiktok_hashtags": _tags([tag, "#twitch", "#twitchclips", "#fyp", gtag], 5),
        "charge": rnd.choice(STOCK_CHARGES),
        "ruling": STOCK_RULINGS[verdict],
        "verdict": verdict,
        "score": rnd.randint(6, 9),
    }


# ---------------------------------------------------------------- voice

def intro_line(case, streamer, charge):
    return f"Case number {case}. The defendant: {streamer}. The charge: {charge}."


def ruling_line(ruling, verdict, score):
    return f"{ruling} Verdict: {verdict.title()}. {score} out of ten. Overrule me in the comments."


def _pcm_to_wav(pcm, path, rate=24000):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def gemini_tts(text, out_wav, jcfg):
    if not _key():
        return False, "no key"
    voice = jcfg.get("gemini_voice", "Charon")
    style = jcfg.get("style", "")
    body = {
        "contents": [{"parts": [{"text": f"{style}: {text}" if style else text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
        },
    }
    last = ""
    waits = [15, 40, 75]
    for attempt in range(4):
        for model in pick_tts_models(jcfg.get("gemini_tts_models", [])):
            try:
                r = _post(model, body, timeout=120)
            except requests.RequestException as e:
                last = type(e).__name__
                log.warning("judge voice: Gemini %s %s", model, last)
                continue
            if r.status_code == 200:
                try:
                    part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                    pcm = base64.b64decode(part["data"])
                    rate = 24000
                    m = re.search(r"rate=(\d+)", part.get("mimeType", ""))
                    if m:
                        rate = int(m.group(1))
                    if len(pcm) < rate:  # under 0.5 s: not a real reading
                        raise ValueError("audio too short")
                    _pcm_to_wav(pcm, out_wav, rate)
                    return True, f"gemini {model} {voice}"
                except Exception as e:
                    last = f"bad audio ({type(e).__name__})"
                    log.warning("judge voice: Gemini %s %s", model, last)
                    continue
            last = f"HTTP {r.status_code}"
            log.warning("judge voice: Gemini %s HTTP %s", model, r.status_code)
        if attempt < 3:
            time.sleep(waits[attempt])
    return False, last


def edge_tts_voice(text, out_wav, jcfg):
    try:
        import edge_tts
    except ImportError:
        return False, "edge-tts not installed"
    mp3 = out_wav[:-4] + ".edge.mp3"

    async def run():
        c = edge_tts.Communicate(text, jcfg.get("edge_voice", "en-US-ChristopherNeural"), rate="-8%", pitch="-8Hz")
        await c.save(mp3)

    for attempt in range(2):
        try:
            asyncio.run(run())
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", mp3, "-ac", "1", "-ar", "24000", out_wav], check=True)
            return True, "edge-tts (backup)"
        except Exception as e:
            log.warning("judge voice: edge-tts failed (%s)", type(e).__name__)
            time.sleep(5)
    return False, "edge-tts failed"


TIGHTEN = ("silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_duration=0.3:"
           "stop_threshold=-45dB:stop_silence=0.22,atempo={tempo}")


def tighten(path, tempo):
    """Cut long dramatic pauses and speed up slightly so the judge doesn't drag."""
    tmp = path[:-4] + ".tight.wav"
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", path, "-af", TIGHTEN.format(tempo=tempo), "-ac", "1",
                        "-ar", "24000", tmp], check=True, capture_output=True)
        with wave.open(tmp) as w:
            if w.getnframes() > 24000 * 0.8:
                os.replace(tmp, path)
    except Exception as e:
        log.warning("judge voice: tighten failed (%s); keeping raw audio", type(e).__name__)


def voice(text, out_wav, jcfg):
    """Returns engine label, or None when every voice failed (text only)."""
    tempo = str(jcfg.get("tempo", 1.08))
    ok, why = gemini_tts(text, out_wav, jcfg)
    if ok:
        tighten(out_wav, tempo)
        return why
    log.warning("judge voice: Gemini TTS failed (%s); trying edge-tts backup", why)
    ok, why = edge_tts_voice(text, out_wav, jcfg)
    if ok:
        tighten(out_wav, tempo)
        return why
    log.warning("judge voice: every voice failed; text only")
    return None
