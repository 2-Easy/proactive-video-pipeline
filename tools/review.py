"""Generate an offline, private audit viewer for a selected subset; never serves a directory."""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build(roots, rows, notes, out):
    if not rows:
        raise ValueError("No samples")
    out.mkdir(parents=True, exist_ok=False)
    clips = []
    for n, r in enumerate(rows):
        key = r["macro_scene"] + "/" + r["id"]
        if (
            not re.fullmatch(r"S[1-8]/new_[A-Za-z0-9_-]+_\d{4}", key)
            or r["video"] != key + "/video.mp4"
        ):
            raise ValueError("Unexpected sample path")
        base = roots[r["archive_index"]].resolve()
        src = (base / r["video"]).resolve()
        if not src.is_relative_to(base) or sha(src) != r["video_sha256"]:
            raise ValueError("Missing media or hash mismatch: " + key)
        dest = out / f"{n:03}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(src),
                "-map",
                "0:v:0",
                "-c:v",
                "copy",
                "-an",
                "-map_metadata",
                "-1",
                "-movflags",
                "+faststart",
                str(dest),
            ],
            check=True,
        )
        spans = notes.get(key, [[0, r["caption"], "未分段：原始 caption 无时间戳"]])
        if (
            not spans
            or spans[0][0] != 0
            or not all(0 <= t < 8 for t, _, _ in spans)
            or any(x[0] >= y[0] for x, y in zip(spans, spans[1:]))
            or "".join(text for _, text, _ in spans) != r["caption"]
        ):
            raise ValueError(f"{key}: keep exact caption text and ascending times from 0 to <8")
        clips.append(
            dict(file=dest.name, scene=r["scenario_id"], key=key, prompt=r["prompt_zh"], spans=spans)
        )
    data = json.dumps(clips, ensure_ascii=False).replace("<", r"\u003c")
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    (out / "index.html").write_text(template.replace("/* CLIP_DATA */", data), encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("selected", type=Path)
    p.add_argument("roots", type=Path, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--notes", type=Path)
    a = p.parse_args()
    notes = json.loads(a.notes.read_text(encoding="utf-8")) if a.notes else {}
    build(a.roots, json.loads(a.selected.read_text(encoding="utf-8")), notes, a.out)
