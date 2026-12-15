"""Technical validation only: no semantic rejection."""

import json
import subprocess
from fractions import Fraction


def validate(path):
    raw = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        timeout=60,
    )
    meta = json.loads(raw)
    video = next((s for s in meta["streams"] if s["codec_type"] == "video"), {})
    audio = next((s for s in meta["streams"] if s["codec_type"] == "audio"), {})
    duration = float(meta["format"]["duration"])
    if not (
        7.8 <= duration <= 8.2
        and video.get("width") == 960
        and video.get("height") == 544
        and Fraction(video["avg_frame_rate"]) == 24
        and audio.get("codec_name") == "aac"
        and int(audio["sample_rate"]) == 32000
        and audio.get("channels") == 2
    ):
        raise ValueError("Expected 8s, 960x544, 24 fps, 32 kHz stereo AAC")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-xerror",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ],
        check=True,
        timeout=120,
    )
    return dict(width=960, height=544, seconds=duration, fps=24, audio_hz=32000, audio_channels=2)


def frames(video, target):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-threads",
            "1",
            "-i",
            str(video),
            "-vf",
            "fps=1,scale=640:-2",
            "-frames:v",
            "8",
            "-threads",
            "1",
            "-q:v",
            "3",
            str(target / "frame-%02d.jpg"),
        ],
        check=True,
        timeout=90,
    )
    paths = sorted(target.glob("frame-*.jpg"))
    if len(paths) != 8:
        raise ValueError("Expected eight caption frames")
    return paths
