"""ffmpeg rendering of a 1080x1920 CLIP COURT Short.

Segments (rendered separately with identical encoding, then concatenated):
  1. intro  - frozen, dimmed first frame + case file; the judge reads case no., defendant, charge
  2. clip   - the Twitch clip (blurred fill), hook on top, credit, word captions, judge bottom-left
  3. ruling - frozen, dimmed last frame; ruling text, stamp slam (verdict + score/10), OVERRULE ME
"""
import json
import logging
import math
import os
import pathlib
import subprocess
import textwrap
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

log = logging.getLogger("clipper")
ROOT = pathlib.Path(__file__).resolve().parent
FONTS = ROOT / "assets" / "fonts"
ANTON = str(FONTS / "Anton-Regular.ttf")
SANS = str(FONTS / "DejaVuSans-Bold.ttf")
JUDGE_CLOSED = ROOT / "assets" / "judge" / "judge_closed.png"
JUDGE_OPEN = ROOT / "assets" / "judge" / "judge_open.png"

W, H, FPS = 1080, 1920, 30
MAX_TOTAL = 89.0  # Facebook Reels: 3-90 s
VO_DELAY = 0.35
ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-maxrate", "7M", "-bufsize", "14M", "-pix_fmt", "yuv420p", "-r", str(FPS),
       "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
STAMP_COLORS = {"GUILTY": (226, 38, 38), "NOT GUILTY": (34, 197, 94), "CASE DISMISSED": (59, 130, 246)}


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        tail = "\n".join(p.stderr.strip().splitlines()[-12:])
        raise RuntimeError(f"{cmd[0]} failed: {tail}")
    return p.stdout


def probe(path):
    out = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]))
    v = next((s for s in out["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in out["streams"] if s["codec_type"] == "audio"), None)
    return {
        "duration": float(out["format"].get("duration", 0) or 0),
        "width": int(v["width"]) if v else 0,
        "height": int(v["height"]) if v else 0,
        "has_audio": a is not None,
    }


def wav_duration(path):
    with wave.open(str(path)) as w:
        return w.getnframes() / float(w.getframerate())


# ---------------------------------------------------------------- drawing helpers

def font(path, size):
    return ImageFont.truetype(path, size)


def wrap(draw, text, fnt, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=fnt) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit_lines(draw, text, path, size, max_w, max_lines):
    while size > 30:
        f = font(path, size)
        lines = wrap(draw, text, f, max_w)
        if len(lines) <= max_lines and all(draw.textlength(l, font=f) <= max_w for l in lines):
            return f, lines
        size -= 4
    f = font(path, size)
    return f, wrap(draw, text, f, max_w)[:max_lines]


def centered(draw, y, lines, fnt, fill, stroke=0, stroke_fill=(0, 0, 0), gap=8):
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=fnt, stroke_width=stroke)
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(((W - w) / 2 - bbox[0], y - bbox[1]), line, font=fnt, fill=fill,
                  stroke_width=stroke, stroke_fill=stroke_fill)
        y += h + gap
    return y


def badge(draw, y, text, size=54, fg=(20, 14, 4), bg=(240, 190, 70)):
    f = font(ANTON, size)
    tw = draw.textlength(text, font=f)
    pad = 28
    x0 = (W - tw) / 2 - pad
    draw.rounded_rectangle([x0, y, x0 + tw + 2 * pad, y + size + 30], radius=18, fill=bg, outline=(0, 0, 0), width=4)
    bbox = draw.textbbox((0, 0), text, font=f)
    draw.text(((W - tw) / 2, y + 15 - bbox[1]), text, font=f, fill=fg)
    return y + size + 30


def still_bg(frame_png, darken):
    """Frame laid out like the clip segment (blurred fill + fitted foreground), then dimmed."""
    fr = Image.open(frame_png).convert("RGB")
    s = max(W / fr.width, H / fr.height)
    bg = fr.resize((math.ceil(fr.width * s), math.ceil(fr.height * s)))
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = bg.filter(ImageFilter.GaussianBlur(24))
    bg = Image.blend(bg, Image.new("RGB", (W, H)), 0.25)
    fs = min(W / fr.width, 1300 / fr.height)
    fg = fr.resize((round(fr.width * fs), round(fr.height * fs)))
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return Image.blend(bg, Image.new("RGB", (W, H)), darken).convert("RGBA")


def intro_png(frame_png, out, case, streamer, charge):
    img = still_bg(frame_png, 0.62)
    d = ImageDraw.Draw(img)
    badge(d, 110, "CLIP COURT  •  CASE FILE")
    card = [70, 250, W - 70, 1030]
    d.rounded_rectangle(card, radius=26, fill=(243, 230, 196), outline=(60, 40, 10), width=6)
    d.rectangle([card[0] + 6, 250 + 6, card[2] - 6, 250 + 26], fill=(214, 190, 140))
    y = centered(d, 300, [f"CASE #{case:03d}"], font(ANTON, 120), (40, 28, 8))
    d.line([140, y + 20, W - 140, y + 20], fill=(120, 90, 40), width=4)
    y = centered(d, y + 50, ["DEFENDANT"], font(SANS, 38), (130, 92, 40))
    f, lines = fit_lines(d, streamer.upper(), ANTON, 96, W - 220, 1)
    y = centered(d, y + 6, lines, f, (20, 14, 4))
    y = centered(d, y + 30, ["CHARGE"], font(SANS, 38), (130, 92, 40))
    f, lines = fit_lines(d, charge.upper(), ANTON, 78, W - 220, 3)
    centered(d, y + 6, lines, f, (170, 24, 24))
    img.save(out)


def ruling_png(frame_png, out, ruling):
    img = still_bg(frame_png, 0.66)
    d = ImageDraw.Draw(img)
    badge(d, 110, "THE COURT RULES")
    f, lines = fit_lines(d, ruling, SANS, 54, W - 200, 6)
    lh = d.textbbox((0, 0), "Ag", font=f)[3] + 14
    box_h = lh * len(lines) + 60
    d.rounded_rectangle([60, 240, W - 60, 240 + box_h], radius=24, fill=(10, 12, 18, 235), outline=(240, 190, 70), width=4)
    centered(d, 270, lines, f, (255, 255, 255), gap=14)
    f2 = font(ANTON, 76)
    centered(d, 1180, ["OVERRULE ME IN THE COMMENTS"], f2, (255, 214, 64), stroke=5)
    centered(d, 1275, ["▼"], font(SANS, 64), (255, 214, 64), stroke=4)
    img.save(out)


def stamp_png(out, verdict, score, scale=1.0, cy=880):
    col = STAMP_COLORS.get(verdict, (226, 38, 38))
    sw, sh = 840, 330
    st = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(st)
    d.rounded_rectangle([8, 8, sw - 8, sh - 8], radius=30, outline=col + (255,), width=16, fill=(255, 255, 255, 40))
    f = font(ANTON, 150 if len(verdict) <= 10 else 112)
    tw = d.textlength(verdict, font=f)
    bb = d.textbbox((0, 0), verdict, font=f)
    d.text(((sw - tw) / 2, 30 - bb[1]), verdict, font=f, fill=col + (255,))
    f2 = font(ANTON, 92)
    s = f"SCORE {score}/10"
    tw = d.textlength(s, font=f2)
    bb = d.textbbox((0, 0), s, font=f2)
    d.text(((sw - tw) / 2, sh - 125 - bb[1]), s, font=f2, fill=col + (255,))
    st = st.rotate(-9, expand=True, resample=Image.BICUBIC)
    if scale != 1.0:
        st = st.resize((round(st.width * scale), round(st.height * scale)), Image.BICUBIC)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    img.alpha_composite(st, ((W - st.width) // 2, cy - st.height // 2))
    img.save(out)


def header_png(out, hook, case, login):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    badge(d, 70, f"CLIP COURT  •  CASE #{case:03d}", size=46)
    f, lines = fit_lines(d, hook, ANTON, 104, W - 100, 3)
    centered(d, 175, lines, f, (255, 255, 255), stroke=7)
    centered(d, 588, [f"CLIP: TWITCH.TV/{login.upper()}"], font(SANS, 34), (235, 235, 235), stroke=3)
    img.save(out)


# ---------------------------------------------------------------- captions

def ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def write_ass(words, path, y=1390):
    head = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: Cap,Anton,96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,7,3,5,60,60,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= 3 or w["start"] - cur[0]["start"] > 1.3 or w["start"] - cur[-1]["end"] > 0.6):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    lines = []
    for i, c in enumerate(chunks):
        start = c[0]["start"]
        end = c[-1]["end"] + 0.15
        if i + 1 < len(chunks):
            end = min(end, chunks[i + 1][0]["start"])
        text = " ".join(x["word"].strip() for x in c).upper()
        text = text.replace("{", "(").replace("}", ")").replace("\\", "")
        if not text.strip() or end <= start:
            continue
        lines.append(
            f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Cap,,0,0,0,,"
            f"{{\\an5\\pos(540,{y})\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)}}{text}"
        )
    pathlib.Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


# ---------------------------------------------------------------- audio helpers

def mouth_expr(wav_path, offset, dur_fallback=None):
    """ffmpeg enable expression that opens the judge's mouth while he speaks."""
    win = 0.09
    intervals = []
    if wav_path and os.path.exists(wav_path):
        with wave.open(str(wav_path)) as w:
            rate = w.getframerate()
            data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
        n = int(rate * win)
        if n and len(data) > n:
            frames = data[: len(data) // n * n].reshape(-1, n)
            rms = np.sqrt((frames ** 2).mean(axis=1))
            thr = max(500.0, np.percentile(rms, 90) * 0.22)
            for i, v in enumerate(rms):
                if v > thr and i % 2 == 0:
                    intervals.append([offset + i * win, offset + (i + 1) * win])
    elif dur_fallback:
        t = offset
        while t < offset + dur_fallback:
            intervals.append([t, t + win])
            t += 2 * win
    merged = []
    for a, b in intervals:
        if merged and a - merged[-1][1] < 0.02:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    if not merged:
        return "0"
    return "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in merged[:400])


def gavel_wav(path):
    rate = 48000
    t = np.arange(int(rate * 0.6)) / rate
    thump = np.sin(2 * np.pi * 85 * t) * np.exp(-t * 14)
    knock = np.sin(2 * np.pi * 420 * t) * np.exp(-t * 60)
    noise = np.random.default_rng(1).normal(0, 1, len(t)) * np.exp(-t * 90) * 0.35
    sig = (thump * 0.9 + knock * 0.5 + noise)
    sig = (sig / np.abs(sig).max() * 0.9 * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(sig.tobytes())


# ---------------------------------------------------------------- segments

def _still_segment(bg_png, out, vo_wav, dur, judge_w, judge_xy, extra_inputs=(), extra_filters="", extra_audio=None):
    """Background still + talking judge (+ optional overlays) + VO."""
    jx, jy = judge_xy
    inputs = ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.2f}", "-i", str(bg_png),
              "-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.2f}", "-i", str(JUDGE_CLOSED),
              "-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.2f}", "-i", str(JUDGE_OPEN)]
    idx = 3
    for p in extra_inputs:
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.2f}", "-i", str(p)]
        idx += 1
    expr = mouth_expr(vo_wav, VO_DELAY, None if vo_wav else max(0.5, dur - 1.2))
    fc = (
        f"[1:v]scale={judge_w}:-1[jc];[2:v]scale={judge_w}:-1[jo];"
        f"[0:v][jc]overlay={jx}:{jy}[b0];[b0][jo]overlay={jx}:{jy}:enable='{expr}'[b1]"
    )
    fc += extra_filters  # must consume [b1] and output [v]
    if not extra_filters:
        fc += ";[b1]null[v]"
    audio_in = []
    if vo_wav:
        audio_in += ["-i", str(vo_wav)]
        a_idx = idx
        idx += 1
        fc += (f";[{a_idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,"
               f"adelay={int(VO_DELAY * 1000)}:all=1,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[vo]")
    else:
        fc += ";anullsrc=r=48000:cl=stereo[vo]"
    if extra_audio:
        path, at = extra_audio
        audio_in += ["-i", str(path)]
        fc += (f";[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo,adelay={int(at * 1000)}:all=1,volume=0.9[fx]"
               f";[vo][fx]amix=inputs=2:duration=longest:normalize=0[am]")
        amap = "[am]"
    else:
        amap = "[vo]"
    fc += f";{amap}apad,atrim=0:{dur:.2f}[a]"
    run(["ffmpeg", "-y", "-v", "error", *inputs, *audio_in, "-filter_complex", fc,
         "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}", *ENC, str(out)])


def render_short(src, work, out, *, case, streamer, login, charge, hook, ruling, verdict, score,
                 words, intro_wav, ruling_wav):
    work = pathlib.Path(work)
    info = probe(src)
    dur = info["duration"]
    run(["ffmpeg", "-y", "-v", "error", "-ss", "0.05", "-i", str(src), "-frames:v", "1", str(work / "first.png")])
    run(["ffmpeg", "-y", "-v", "error", "-sseof", "-0.25", "-i", str(src), "-frames:v", "1", "-update", "1", str(work / "last.png")])
    if not (work / "last.png").exists():
        run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0, dur - 0.5):.2f}", "-i", str(src), "-frames:v", "1", str(work / "last.png")])

    # 1. intro
    intro_png(work / "first.png", work / "intro_bg.png", case, streamer, charge)
    vo1 = wav_duration(intro_wav) if intro_wav else 4.0
    d1 = round(vo1 + VO_DELAY + 0.55, 2)
    _still_segment(work / "intro_bg.png", work / "seg1.mp4", intro_wav, d1, 500, ((W - 500) // 2, H - 625 - 40))

    # keep the whole Short under Facebook's 90 s Reel limit: trim the end of the clip if needed
    vo3 = wav_duration(ruling_wav) if ruling_wav else 6.0
    d3 = round(vo3 + VO_DELAY + 1.4, 2)
    budget = MAX_TOTAL - d1 - d3
    if dur > budget:
        if budget < 8:
            raise RuntimeError(f"judge segments too long ({d1}s + {d3}s)")
        log.info("  trimming clip %.1fs -> %.1fs to stay under %ss", dur, budget, MAX_TOTAL)
        dur = round(budget, 2)

    # 2. clip
    header_png(work / "header.png", hook, case, login)
    n_caps = write_ass(words, work / "caps.ass")
    a_src = "[0:a]" if info["has_audio"] else None
    fc = (
        "[0:v]fps=30,split[s1][s2];"
        "[s1]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=22:2,eq=brightness=-0.12[bg];"
        "[s2]scale=1080:1300:force_original_aspect_ratio=decrease[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2[c0];"
        "[c0][1:v]overlay=0:0[c1];"
        f"[c1]ass=caps.ass:fontsdir={FONTS}[c2];"
        "[2:v]scale=290:-1[jd];"
        "[c2][jd]overlay=24:H-h-30+6*sin(2*PI*t/1.7):eval=frame[v]"
    )
    if a_src:
        fc += ";[0:a]aformat=sample_rates=48000:channel_layouts=stereo,loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"
    else:
        fc += f";anullsrc=r=48000:cl=stereo,atrim=0:{dur:.2f}[a]"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(pathlib.Path(src).resolve()),
         "-loop", "1", "-framerate", str(FPS), "-i", "header.png",
         "-loop", "1", "-framerate", str(FPS), "-i", str(JUDGE_CLOSED),
         "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}", *ENC, "seg2.mp4"], cwd=work)

    # 3. ruling
    ruling_png(work / "last.png", work / "ruling_bg.png", ruling)
    stamp_png(work / "stamp.png", verdict, score)
    stamp_png(work / "stamp_big.png", verdict, score, scale=1.28)
    gavel_wav(work / "gavel.wav")
    t_stamp = round(max(1.0, VO_DELAY + vo3 - 3.6), 2)
    extra = (f";[b1][3:v]overlay=0:0:enable='between(t,{t_stamp},{t_stamp + 0.09})'[b2]"
             f";[b2][4:v]overlay=0:0:enable='gte(t,{t_stamp + 0.09})'[v]")
    _still_segment(work / "ruling_bg.png", work / "seg3.mp4", ruling_wav, d3, 430, ((W - 430) // 2 + 250, H - 538 - 20),
                   extra_inputs=(work / "stamp_big.png", work / "stamp.png"), extra_filters=extra,
                   extra_audio=(work / "gavel.wav", t_stamp))

    (work / "list.txt").write_text("file 'seg1.mp4'\nfile 'seg2.mp4'\nfile 'seg3.mp4'\n")
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy",
         "-movflags", "+faststart", str(pathlib.Path(out).resolve())], cwd=work)
    final = probe(out)
    if final["width"] != W or final["height"] != H or not final["has_audio"] or final["duration"] < dur or final["duration"] > 90:
        raise RuntimeError(f"bad output {final}")
    return {"duration": round(final["duration"], 2), "captions": n_caps, "intro_s": d1, "ruling_s": d3}
