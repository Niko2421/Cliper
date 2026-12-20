#!/usr/bin/env python3
"""
Video clipper: YouTube URL -> AI picks the most shareable moments -> vertical
9:16 MP4 clips with burned-in captions.

    python clipper.py "https://www.youtube.com/watch?v=VIDEO_ID"
    python clipper.py --video my.mp4 --transcript my.en.json3     # no YouTube needed

Needs: ffmpeg, yt-dlp, the `anthropic` package, and ANTHROPIC_API_KEY set.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

MODEL = os.environ.get("CLIP_MODEL", "claude-sonnet-5-5")
MIN_LEN, MAX_LEN = 20.0, 60.0   # seconds
MAX_CLIPS = 8
FONT = "DejaVu Sans"            # installed on GitHub runners via fonts-dejavu-core


# --------------------------------------------------------------------------- #
# 1. Download
# --------------------------------------------------------------------------- #
def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def download(url: str, workdir: Path):
    """Download video + English captions with yt-dlp. Returns (video, json3 or None, info)."""
    workdir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "yt-dlp", "--no-playlist",
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
        "--merge-output-format", "mp4",
        "--write-subs", "--write-auto-subs", "--sub-langs", "en.*,en",
        "--sub-format", "json3",
        "--write-info-json",
        "-o", str(workdir / "source.%(ext)s"),
    ]
    cookies = os.environ.get("YT_COOKIES")
    if cookies:  # optional: helps when YouTube says "confirm you're not a bot"
        (workdir / "cookies.txt").write_text(cookies)
        cmd += ["--cookies", str(workdir / "cookies.txt")]
    if shutil.which("node"):
        cmd += ["--js-runtimes", "node"]
    cmd.append(url)
    try:
        run(cmd)
    except subprocess.CalledProcessError:
        sys.exit(
            "\nYouTube refused the download (common from cloud servers).\n"
            "Fix: run this on your own computer instead, or add a YT_COOKIES secret. See README."
        )
    video = workdir / "source.mp4"
    if not video.exists():
        sys.exit("Download finished but source.mp4 was not found.")
    subs = sorted(workdir.glob("source.*.json3"))
    info = json.loads((workdir / "source.info.json").read_text())
    return video, (subs[0] if subs else None), info


# --------------------------------------------------------------------------- #
# 2. Transcript -> word list [{"w": str, "s": sec, "e": sec}]
# --------------------------------------------------------------------------- #
def words_from_json3(path: Path):
    data = json.loads(path.read_text())
    words = []
    for ev in data.get("events", []):
        segs = ev.get("segs")
        if not segs or "tStartMs" not in ev:
            continue
        ev_start = ev["tStartMs"]
        ev_end = ev_start + ev.get("dDurationMs", 0)
        for i, seg in enumerate(segs):
            text = seg.get("utf8", "").replace("\n", " ").strip()
            if not text:
                continue
            s = ev_start + seg.get("tOffsetMs", 0)
            # a segment lasts until the next one starts (or the event ends)
            nxt = next((ev_start + x.get("tOffsetMs", 0) for x in segs[i + 1:] if x.get("utf8", "").strip()), ev_end)
            e = max(nxt, s + 200)
            toks = text.split()
            step = (e - s) / len(toks)  # >1 word in a segment (manual captions): spread evenly
            for j, t in enumerate(toks):
                words.append({"w": t, "s": (s + j * step) / 1000, "e": (s + (j + 1) * step) / 1000})
    words.sort(key=lambda x: x["s"])
    # no word should run into the next one
    for a, b in zip(words, words[1:]):
        a["e"] = min(a["e"], b["s"]) if b["s"] > a["s"] else a["e"]
    return words


def words_from_whisper(video: Path):
    """Fallback when the video has no captions: transcribe locally with faster-whisper."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        sys.exit("No captions found. Install faster-whisper (pip install faster-whisper) to transcribe, "
                 "or turn on auto-captions for the video.")
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(video), word_timestamps=True)
    return [{"w": w.word.strip(), "s": w.start, "e": w.end}
            for seg in segments for w in seg.words if w.word.strip()]


def transcript_lines(words, per_line=12):
    """Compact text for the AI: '[83.2] words words words'."""
    out = []
    for i in range(0, len(words), per_line):
        chunk = words[i:i + per_line]
        out.append(f"[{chunk[0]['s']:.1f}] " + " ".join(w["w"] for w in chunk))
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# 3. Ask Claude which moments will pop
# --------------------------------------------------------------------------- #
CLIP_SCHEMA = {
    "type": "object",
    "properties": {
        "clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number", "description": "Start time in seconds"},
                    "end": {"type": "number", "description": "End time in seconds"},
                    "title": {"type": "string", "description": "Punchy title, under 60 characters"},
                    "hook": {"type": "string", "description": "The opening line that grabs attention"},
                    "why": {"type": "string", "description": "One sentence: why this could blow up"},
                    "score": {"type": "integer", "description": "Viral potential 1-10"},
                    "caption": {"type": "string", "description": "Post caption for TikTok/Reels/Shorts"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["start", "end", "title", "hook", "why", "score", "caption", "hashtags"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["clips"],
    "additionalProperties": False,
}

SYSTEM = """You are an expert short-form video editor who picks clips from long videos that \
perform on TikTok, Instagram Reels and YouTube Shorts.

Pick the moments most likely to be watched to the end, shared and rewatched: a strong hook in \
the first 3 seconds, a surprising or funny or emotional beat, a bold opinion, a story with a \
payoff, or a useful tip delivered fast.

Rules:
- Each clip is {min_len:.0f}-{max_len:.0f} seconds long (30-45 is ideal).
- Start on the first word of a sentence and end on the last word of a sentence, never mid-thought.
- A clip must make sense on its own with zero outside context.
- Clips must not overlap.
- Use the [seconds] markers in the transcript for start and end.
- Choose as many clips as genuinely deserve it (up to {max_clips}). Fewer great clips beat many \
mediocre ones. Return an empty list if nothing is good enough."""


def pick_clips(words, title: str, duration: float):
    import anthropic
    client = anthropic.Anthropic()
    prompt = (f"Video title: {title}\nVideo length: {duration:.0f} seconds\n\n"
              f"Transcript:\n{transcript_lines(words)}")
    # Fallback: if a safety filter ever declines the request, the API retries on another model.
    resp = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=SYSTEM.format(min_len=MIN_LEN, max_len=MAX_LEN, max_clips=MAX_CLIPS),
        messages=[{"role": "user", "content": prompt}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": CLIP_SCHEMA}},
    )
    if resp.stop_reason == "refusal":
        sys.exit(f"The AI declined this video: {getattr(resp.stop_details, 'explanation', '')}")
    text = next(b.text for b in resp.content if b.type == "text")
    u = resp.usage
    print(f"AI tokens: {u.input_tokens} in, {u.output_tokens} out", flush=True)
    return json.loads(text)["clips"]


def clean_clips(raw, words, duration):
    """Snap to real word boundaries, enforce length limits, drop overlaps."""
    if not words:
        return []
    clips = []
    for c in raw:
        s = min(words, key=lambda w: abs(w["s"] - c["start"]))["s"]
        e = min(words, key=lambda w: abs(w["e"] - c["end"]))["e"]
        s = max(0.0, s - 0.15)                  # tiny lead-in so the first word isn't clipped
        e = min(duration, e + 0.35)
        length = e - s
        if length > MAX_LEN:                    # too long: trim the end, keep the hook
            e = s + MAX_LEN
            length = MAX_LEN
        if length < MIN_LEN - 3:
            continue
        clips.append({**c, "start": round(s, 2), "end": round(e, 2)})
    clips.sort(key=lambda c: -c["score"])
    kept = []
    for c in clips:
        if all(c["end"] <= k["start"] or c["start"] >= k["end"] for k in kept):
            kept.append(c)
    kept = kept[:MAX_CLIPS]
    kept.sort(key=lambda c: c["start"])
    return kept


# --------------------------------------------------------------------------- #
# 4. Captions (ASS, one word highlighted at a time) + render
# --------------------------------------------------------------------------- #
def ass_time(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def make_ass(words, start, end, path: Path):
    ws = [w for w in words if w["s"] >= start - 0.05 and w["s"] < end]
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Cap,{FONT},84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines = []
    GROUP = 3
    for g in range(0, len(ws), GROUP):
        grp = ws[g:g + GROUP]
        for i, w in enumerate(grp):
            ev_start = w["s"] - start
            nxt = grp[i + 1]["s"] if i + 1 < len(grp) else min(w["e"] + 0.25, (ws[g + GROUP]["s"] if g + GROUP < len(ws) else 1e9))
            ev_end = max(nxt, w["s"] + 0.12) - start
            parts = []
            for j, x in enumerate(grp):
                txt = re.sub(r"[{}\\]", "", x["w"]).upper()
                # current word yellow, others white (ASS colours are BGR)
                parts.append(("{\\c&H0000E5FF&}" if j == i else "{\\c&H00FFFFFF&}") + txt)
            lines.append(f"Dialogue: 0,{ass_time(ev_start)},{ass_time(ev_end)},Cap,,0,0,0,,{' '.join(parts)}")
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def render(video: Path, clip, words, out: Path, mode: str, tmp: Path):
    ass = tmp / (out.stem + ".ass")
    make_ass(words, clip["start"], clip["end"], ass)
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    if mode == "fill":   # crop the middle of the frame to 9:16
        vf = f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,ass='{ass_arg}'"
    else:                # "fit": full frame in the middle, blurred copy behind it
        vf = ("split[a][b];"
              "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:6[bg];"
              "[b]scale=1080:-2[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,ass='{ass_arg}'")
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{clip['start']}", "-t", f"{clip['end'] - clip['start']:.2f}",
         "-i", str(video), "-filter_complex" if mode != "fill" else "-vf", vf,
         "-r", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out)])


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "clip"


# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", nargs="?", help="YouTube link")
    ap.add_argument("--video", help="use a local video file instead of downloading")
    ap.add_argument("--transcript", help="local .json3 captions for --video (otherwise Whisper transcribes)")
    ap.add_argument("--out", default="output", help="folder for finished clips (default: output)")
    ap.add_argument("--mode", choices=["fit", "fill"], default=os.environ.get("CLIP_MODE", "fit"),
                    help="fit = whole frame on blurred background, fill = crop to 9:16")
    a = ap.parse_args()
    if not a.url and not a.video:
        ap.error("give a YouTube URL or --video")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    work = out / "_work"
    work.mkdir(parents=True, exist_ok=True)

    if a.video:
        video, subs, info = Path(a.video), (Path(a.transcript) if a.transcript else None), {}
        info["title"] = Path(a.video).stem
        info["id"] = slug(Path(a.video).stem)
    else:
        video, subs, info = download(a.url, work)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True, check=True)
    duration = float(probe.stdout.strip())
    title = info.get("title", "Untitled")

    words = words_from_json3(subs) if subs else words_from_whisper(video)
    print(f"{title}: {duration/60:.1f} min, {len(words)} words", flush=True)
    if len(words) < 30:
        sys.exit("Not enough speech in this video to find clips.")

    clips = clean_clips(pick_clips(words, title, duration), words, duration)
    if not clips:
        sys.exit("The AI found no clip-worthy moments in this video.")

    results = []
    for n, c in enumerate(clips, 1):
        name = f"{n:02d}-{slug(c['title'])}.mp4"
        print(f"\nClip {n}/{len(clips)}: {c['title']}  ({c['start']}s-{c['end']}s)", flush=True)
        render(video, c, words, out / name, a.mode, work)
        results.append({**c, "file": name, "duration": round(c["end"] - c["start"], 1)})

    meta = {"video_id": info.get("id", ""), "title": title, "url": a.url or "", "clips": results}
    (out / "clips.json").write_text(json.dumps(meta, indent=2))
    shutil.rmtree(work, ignore_errors=True)
    print(f"\nDone: {len(results)} clips in {out}/")


if __name__ == "__main__":
    main()
