"""TwitchClipper - daily CineSnappa CLIP COURT Shorts from popular English Twitch clips.

Run by .github/workflows/daily.yml. Environment:
  TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET, GEMINI_API_KEY   (Actions secrets; never logged)
Usage:
  python twitch_clipper.py [--date YYYY-MM-DD] [--existing existing/schedule.json] [--force]
  python twitch_clipper.py --local-test sample.mp4          (render only, no APIs)
Output: out/<date>/<date>_<HHMM>_<login>.mp4 + .json, out/<date>/schedule.json; used_clips.json; logs/<date>.log
"""
import argparse
import datetime as dt
import json
import logging
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo

import requests

import judge
import render

ROOT = pathlib.Path(__file__).resolve().parent
USED = ROOT / "used_clips.json"
log = logging.getLogger("clipper")


# ---------------------------------------------------------------- logging (secrets redacted)

class Redact(logging.Filter):
    def __init__(self):
        super().__init__()
        self.secrets = [v for k in ("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET", "GEMINI_API_KEY")
                        if len(v := os.environ.get(k, "").strip()) >= 6]

    def filter(self, record):
        msg = record.getMessage()
        for s in self.secrets:
            msg = msg.replace(s, "***")
        msg = re.sub(r"(access_token|client_secret|key)=[^&\s]+", r"\1=***", msg)
        record.msg, record.args = msg, ()
        return True


def setup_logging(date):
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    log.setLevel(logging.INFO)
    red = Redact()
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(ROOT / "logs" / f"{date}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        h.addFilter(red)
        log.addHandler(h)


# ---------------------------------------------------------------- state

def load_used():
    if USED.exists():
        return json.loads(USED.read_text())
    return {"next_case": 1, "clips": {}}


def save_used(state):
    USED.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- Twitch Helix

class Twitch:
    def __init__(self):
        self.cid = os.environ.get("TWITCH_CLIENT_ID", "").strip()
        secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
        if not self.cid or not secret:
            raise SystemExit("TWITCH_CLIENT_ID / TWITCH_CLIENT_SECRET are not set")
        r = requests.post("https://id.twitch.tv/oauth2/token",
                          data={"client_id": self.cid, "client_secret": secret, "grant_type": "client_credentials"},
                          timeout=30)
        if r.status_code != 200:
            raise SystemExit(f"Twitch token request failed: HTTP {r.status_code}")
        self.token = r.json()["access_token"]
        log.info("twitch: app token ok")

    def get(self, path, params):
        for attempt in range(3):
            try:
                r = requests.get(f"https://api.twitch.tv/helix/{path}", params=params, timeout=30,
                                 headers={"Client-Id": self.cid, "Authorization": f"Bearer {self.token}"})
            except requests.RequestException as e:
                log.warning("twitch: %s %s", path, type(e).__name__)
                time.sleep(3)
                continue
            if r.status_code == 429:
                reset = int(r.headers.get("Ratelimit-Reset", "0") or 0)
                time.sleep(max(1, min(60, reset - time.time() + 1)) if reset else 5)
                continue
            if r.status_code != 200:
                log.warning("twitch: %s HTTP %s", path, r.status_code)
                return []
            return r.json().get("data", [])
        return []


def find_candidates(tw, cfg, used):
    now = dt.datetime.now(dt.timezone.utc)
    since = (now - dt.timedelta(hours=cfg["lookback_hours"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    streams = tw.get("streams", {"language": cfg["language"], "first": 100})
    streams = streams[: cfg["top_streams_to_scan"]]
    log.info("twitch: %d live %s streams to scan", len(streams), cfg["language"])
    ids = [s["user_id"] for s in streams]
    labels = {}
    for i in range(0, len(ids), 100):
        for ch in tw.get("channels", [("broadcaster_id", x) for x in ids[i:i + 100]]):
            labels[ch["broadcaster_id"]] = set(ch.get("content_classification_labels") or [])
    blocked_labels = set(cfg["blocked_content_labels"])
    blocked_games = {g.lower() for g in cfg["blocked_games"]}
    bad_words = [w.lower() for w in cfg["blocked_title_words"]]
    games = {}
    cands = []
    skipped = {"labels": 0, "lang": 0, "dur": 0, "used": 0, "views": 0, "game": 0, "title": 0}
    for s in streams:
        bid = s["user_id"]
        if labels.get(bid, set()) & blocked_labels:
            skipped["labels"] += 1
            continue
        clips = tw.get("clips", {"broadcaster_id": bid, "started_at": since, "ended_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "first": cfg["clips_per_streamer_to_scan"]})
        for c in clips:
            if c["id"] in used["clips"]:
                skipped["used"] += 1
                continue
            if (c.get("language") or "").split("-")[0] != cfg["language"]:
                skipped["lang"] += 1
                continue
            if not (cfg["min_duration"] <= float(c.get("duration", 0)) <= cfg["max_duration"]):
                skipped["dur"] += 1
                continue
            if c.get("view_count", 0) < cfg["min_views"]:
                skipped["views"] += 1
                continue
            if any(w in c.get("title", "").lower() for w in bad_words):
                skipped["title"] += 1
                continue
            c["_login"] = s["user_login"]
            c["_game_id"] = c.get("game_id") or s.get("game_id")
            cands.append(c)
    # game names
    gids = sorted({c["_game_id"] for c in cands if c["_game_id"]})
    for i in range(0, len(gids), 100):
        for g in tw.get("games", [("id", x) for x in gids[i:i + 100]]):
            games[g["id"]] = g["name"]
    out = []
    for c in cands:
        c["_game"] = games.get(c["_game_id"], "")
        if c["_game"].lower() in blocked_games:
            skipped["game"] += 1
            continue
        out.append(c)
    out.sort(key=lambda c: c["view_count"], reverse=True)
    best, seen = [], set()
    for c in out:  # one clip per streamer per day
        if c["broadcaster_id"] in seen:
            continue
        seen.add(c["broadcaster_id"])
        best.append(c)
    log.info("twitch: %d candidate clips (skipped %s)", len(best), skipped)
    return best


def download(url, dest):
    cmd = [sys.executable, "-m", "yt_dlp", "-q", "--no-warnings", "--no-playlist",
           "-f", "best[height<=1080][ext=mp4]/best[height<=1080]/best", "-o", str(dest), url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
    if p.returncode != 0 or not dest.exists() or dest.stat().st_size < 50_000:
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or ["no output"]
        raise RuntimeError(f"download failed: {tail[0][:200]}")


# ---------------------------------------------------------------- transcription

_WHISPER = None


def transcribe(src, work, model_name):
    global _WHISPER
    wav = pathlib.Path(work) / "audio16k.wav"
    render.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
    from faster_whisper import WhisperModel
    if _WHISPER is None:
        t = time.time()
        _WHISPER = WhisperModel(model_name, device="cpu", compute_type="int8")
        log.info("whisper: loaded %s in %.0fs", model_name, time.time() - t)
    import wave
    import numpy as np
    with wave.open(str(wav)) as w:  # decode ourselves: newer PyAV breaks faster-whisper's own decoder
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    segs, _ = _WHISPER.transcribe(audio, language="en", word_timestamps=True, vad_filter=True,
                                  condition_on_previous_text=False)
    words, text = [], []
    for s in segs:
        text.append(s.text.strip())
        for w in s.words or []:
            words.append({"start": float(w.start), "end": float(w.end), "word": w.word})
    return " ".join(text).strip(), words


# ---------------------------------------------------------------- captions

def build_copy(c, meta, case):
    court = f"⚖️ Clip Court #{case:03d}: {c['verdict']} {c['score']}/10. Overrule me 👇"
    credit = f"🎮 Clip: twitch.tv/{meta['login']}"
    ig = f"{c['instagram_caption']}\n\n{court}\n\n{credit}\n🔗 {meta['url']}\n\n" + " ".join(c["instagram_hashtags"][:5])
    tt = f"{c['tiktok_caption']}\n\n{court}\n{credit}\n🔗 {meta['url']}\n\n" + " ".join(c["tiktok_hashtags"][:5])
    title = c["youtube_title"]
    if "#shorts" not in title.lower():
        title = (title[:90] + " #Shorts").strip()
    yd = (f"{c['youtube_description']}\n\n{court}\n\n{credit}\nOriginal clip: {meta['url']}\n\n"
          "All credit to the streamer. Clip Court is commentary/parody by CineSnappa.\n\n#Shorts #Twitch #ClipCourt")
    return ig.strip(), tt.strip(), title, yd


# ---------------------------------------------------------------- main

def slot_utc(date, hhmm, tz):
    h, m = map(int, hhmm.split(":"))
    local = dt.datetime.combine(dt.date.fromisoformat(date), dt.time(h, m), tzinfo=ZoneInfo(tz))
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def process(c, meta, case, slot, date, outdir, cfg, local_src=None):
    jcfg = cfg["judge"]
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        src = work / "src.mp4"
        if local_src:
            shutil.copy(local_src, src)
        else:
            download(meta["url"], src)
        info = render.probe(src)
        meta["duration"] = info["duration"]
        log.info("  downloaded %.1fs %dx%d audio=%s", info["duration"], info["width"], info["height"], info["has_audio"])
        if info["width"] == 0 or info["duration"] < 3:
            raise RuntimeError("downloaded file has no usable video")
        if local_src:
            transcript, words = "local test clip", [
                {"start": 0.5 + i * 0.45, "end": 0.9 + i * 0.45, "word": w}
                for i, w in enumerate("this is a local render test of clip court captions".split())]
        else:
            transcript, words = transcribe(src, work, cfg["whisper_model"]) if info["has_audio"] else ("", [])
        log.info("  transcript: %d words", len(words))

        copy, source = (judge.template_copy(meta), "template") if local_src else judge.gemini_copy(meta, transcript, cfg)
        if not copy["safe"]:
            return {"skipped": f"Gemini flagged unsafe: {copy['unsafe_reason'][:120]}"}

        t0 = time.time()
        intro_txt = judge.intro_line(case, meta["streamer"], copy["charge"])
        rule_txt = judge.ruling_line(copy["ruling"], copy["verdict"], copy["score"])
        intro_wav, rule_wav = work / "intro.wav", work / "ruling.wav"
        e1 = None if local_src else judge.voice(intro_txt, str(intro_wav), jcfg)
        e2 = None if local_src else judge.voice(rule_txt, str(rule_wav), jcfg)
        if not e1:
            intro_wav = None
        if not e2:
            rule_wav = None
        if e1 == e2:
            engine = e1
        else:
            engine = f"{e1 or 'text only'} / {e2 or 'text only'}"

        stem = f"{date}_{slot.replace(':', '')}_{meta['login']}"
        mp4 = outdir / f"{stem}.mp4"
        res = render.render_short(
            src, work, mp4, case=case, streamer=meta["streamer"], login=meta["login"], charge=copy["charge"],
            hook=copy["hook"], ruling=copy["ruling"], verdict=copy["verdict"], score=copy["score"],
            words=words, intro_wav=intro_wav, ruling_wav=rule_wav)
        voiced = f"voiced: {engine}" if engine else "text only"
        log.info("judge: case %03d %s %d/10 (%s script, %s, %.0fs)", case, copy["verdict"], copy["score"],
                 source, voiced, time.time() - t0)

    ig, tt, yt_title, yt_desc = build_copy(copy, meta, case)
    entry = {
        "file": mp4.name,
        "json": f"{stem}.json",
        "slot": slot,
        "slot_utc": slot_utc(date, slot, cfg["timezone"]),
        "streamer": meta["streamer"],
        "login": meta["login"],
        "game": meta["game"],
        "clip_url": meta["url"],
        "clip_id": meta["id"],
        "clip_title": meta["title"],
        "clip_views": meta["views"],
        "hook": copy["hook"],
        "instagram": ig,
        "tiktok": tt,
        "youtube_title": yt_title,
        "youtube_description": yt_desc,
        "duration": res["duration"],
        "judge": {"case": case, "charge": copy["charge"], "ruling": copy["ruling"], "verdict": copy["verdict"],
                  "score": copy["score"], "source": source, "voice": engine or "text only"},
    }
    (outdir / f"{stem}.json").write_text(json.dumps(entry, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    log.info("  wrote %s (%.1fs, %d caption lines)", mp4.name, res["duration"], res["captions"])
    return entry


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--existing", help="schedule.json already published for this date")
    ap.add_argument("--force", action="store_true", help="run even if today's slots are filled")
    ap.add_argument("--local-test", help="render this local mp4 without any API (smoke test)")
    args = ap.parse_args()

    cfg = json.loads((ROOT / "config.json").read_text())
    tz = ZoneInfo(cfg["timezone"])
    date = args.date or dt.datetime.now(tz).date().isoformat()
    setup_logging(date)
    log.info("=== TwitchClipper run %s (UK time %s) ===", date, dt.datetime.now(tz).strftime("%H:%M"))

    outdir = ROOT / "out" / date
    outdir.mkdir(parents=True, exist_ok=True)
    existing = []
    if args.existing and os.path.exists(args.existing):
        existing = json.loads(pathlib.Path(args.existing).read_text())
        log.info("already published today: %d clip(s) in slots %s", len(existing), [e["slot"] for e in existing])
    free_slots = [s for s in cfg["slots"][: cfg["clips_per_day"]] if s not in {e["slot"] for e in existing}]
    if not free_slots:
        log.info("all slots for %s are already filled; nothing to do", date)
        return write_outputs(outdir, existing, 0)

    state = load_used()
    if args.local_test:
        meta = {"id": "localtest", "url": "https://clips.twitch.tv/localtest", "streamer": "TestStreamer",
                "login": "teststreamer", "game": "Just Chatting", "title": "local test", "views": 1}
        e = process(None, meta, 999, free_slots[0], date, outdir, cfg, local_src=args.local_test)
        return write_outputs(outdir, existing + [e], 1)

    tw = Twitch()
    cands = find_candidates(tw, cfg, state)
    made, fails, tried = [], 0, 0
    for c in cands:
        if not free_slots:
            break
        if tried >= cfg["max_candidates_to_try"]:
            log.warning("tried %d candidates; stopping", tried)
            break
        tried += 1
        meta = {"id": c["id"], "url": c["url"], "streamer": c["broadcaster_name"], "login": c["_login"],
                "game": c["_game"], "title": c["title"], "views": c["view_count"], "duration": float(c["duration"])}
        slot = free_slots[0]
        case = state["next_case"]
        log.info("clip %d: %s | %s | %s | %d views | %.0fs -> slot %s, case %03d", tried, meta["streamer"], meta["game"],
                 meta["title"][:60], meta["views"], meta["duration"], slot, case)
        try:
            e = process(c, meta, case, slot, date, outdir, cfg)
        except Exception as ex:
            fails += 1
            log.error("  FAILED (%d in a row): %s", fails, str(ex)[:400])
            if fails >= cfg["stop_after_consecutive_failures"]:
                log.error("STOPPING: %d failures in a row", fails)
                break
            continue
        if "skipped" in e:
            log.warning("  skipped: %s", e["skipped"])
            state["clips"][c["id"]] = {"date": date, "skipped": e["skipped"]}
            save_used(state)
            continue
        fails = 0
        free_slots.pop(0)
        state["next_case"] = case + 1
        state["clips"][c["id"]] = {"date": date, "login": meta["login"], "file": e["file"], "case": case}
        save_used(state)
        made.append(e)

    log.info("made %d/%d new clip(s)", len(made), len(made) + len(free_slots))
    write_outputs(outdir, existing + made, len(made))
    if not made:
        sys.exit(1)


def write_outputs(outdir, entries, new_count):
    entries = sorted(entries, key=lambda e: e["slot"])
    (outdir / "schedule.json").write_text(json.dumps(entries, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"date={outdir.name}\nnew_clips={new_count}\n")
    log.info("schedule.json: %s", [(e["slot"], e["file"]) for e in entries])


if __name__ == "__main__":
    main()
