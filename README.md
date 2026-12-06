# TwitchClipper (CineSnappa · CLIP COURT)

Every day at about 10:15 UK, a GitHub Actions workflow (`.github/workflows/daily.yml`):

1. Finds 3 popular English Twitch clips from the last 36 h with the Helix API (client credentials). It skips clips already in `used_clips.json`, channels with sexual, gambling, drug or graphic-violence labels, and blocked categories. It takes at most one clip per streamer.
2. Downloads each clip (yt-dlp) and transcribes it (faster-whisper `small`, word timestamps).
3. Asks Gemini for the hook, YouTube title and description, Instagram and TikTok captions, and the judge's charge, ruling, verdict and score. Gemini can also mark a clip unsafe, and an unsafe clip is skipped.
4. Voices the judge with Gemini TTS (voice `Charon`). If that fails it uses edge-tts, and after that on-screen text only. If Gemini is down, the script falls back to stock lines.
5. Renders a 1080x1920 **CLIP COURT** Short in three parts, with ffmpeg:
   - a case-file intro
   - the clip itself, with the hook, the credit, captions and the judge
   - the ruling, with a stamp, the score out of 10 and OVERRULE ME IN THE COMMENTS
6. Publishes `<date>_<HHMM>_<login>.mp4` + `.json` for each clip and a `schedule.json` (slots 12:30, 15:30 and 20:30 UK). They go to a GitHub release named **`clips-<YYYY-MM-DD>`**.
7. Commits `used_clips.json` and `logs/<date>.log` back to the repo. The run stops after 3 failures in a row. Secrets are never printed.

## Run it now
Use Actions → *TwitchClipper daily* → *Run workflow*. You can also commit any change to `.github/run-now`. A run on a day that already has a release only fills the slots that are still empty.

## Secrets (repo → Settings → Secrets → Actions)
`TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`, `GEMINI_API_KEY`

## Per-clip JSON
`file, json, slot, slot_utc, streamer, login, game, clip_url, clip_id, clip_title, clip_views, hook, instagram, tiktok, youtube_title, youtube_description, duration, judge{case, charge, ruling, verdict, score, source, voice}`

## Files
- `twitch_clipper.py`: main script (Twitch, download, whisper, captions, schedule)
- `judge.py`: Gemini copy, judge script and voice, with fallbacks
- `render.py`: ffmpeg/Pillow rendering
- `config.json`: settings
- `assets/`: fonts and the judge art (`tools/make_judge_art.py` redraws it)

Local smoke test (no APIs): `python twitch_clipper.py --local-test some.mp4 --date 2099-01-01`
