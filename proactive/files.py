"""Immutable run plan and recoverable per-slot artifacts. POSIX filesystems only."""

import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[1] / "config" / "scenes.json"
SCENES = tuple(f"S{i}" for i in range(1, 9))


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    tmp.replace(path)


def save(path, obj):
    atomic(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def jsonl(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


@contextmanager
def exclusive(root):
    with (root / ".run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def plan(root, batch, scenes, count, seed, quality):
    if not re.fullmatch("[A-Za-z0-9_-]{1,48}", batch):
        raise ValueError("Invalid batch name")
    if not scenes or not set(scenes) <= set(SCENES) or len(set(scenes)) != len(scenes):
        raise ValueError("Expected distinct S1..S8 labels")
    if not 1 <= count <= 9999 or not 0 <= seed <= 2**31 - 100000:
        raise ValueError("Invalid count or seed")
    defs = read(CATALOG)
    groups = {g: sorted(k for k in defs if k.startswith(g + "-")) for g in scenes}
    slots = []
    for n in range(1, count + 1):
        for g in scenes:
            variant, pos = divmod(n - 1, len(groups[g]))
            key = groups[g][pos]
            refs = defs[key]["examples"]
            ref = refs[variant % len(refs)]
            slots.append(
                dict(
                    id=f"new_{batch}_{n:04d}",
                    macro_scene=g,
                    number=n,
                    scenario_id=key,
                    variant=variant + 1,
                    seed=seed + int(g[1]) * 10000 + n,
                    source_prompt_id=ref["prompt_id"],
                    quality=quality,
                )
            )
    # A run owns its root. Never silently merge with or truncate another batch.
    root.mkdir(parents=True, exist_ok=False)
    save(root / "scenes.json", defs)
    save(
        root / "plan.json",
        dict(
            schema=1,
            batch=batch,
            per_scene=count,
            scenes=scenes,
            catalog_sha256=sha(root / "scenes.json"),
            slots=slots,
        ),
    )
    return slots


def folder(root, slot):
    g, k = slot["macro_scene"], slot["id"]
    if g not in SCENES or not re.fullmatch(r"new_[A-Za-z0-9_-]+_\d{4}", k):
        raise ValueError("Unsafe slot key")
    return root / g / k


def load(root):
    spec = read(root / "plan.json")
    if spec["schema"] != 1 or sha(root / "scenes.json") != spec["catalog_sha256"]:
        raise ValueError("Unknown schema or scene catalog changed")
    keys = {folder(root, s) for s in spec["slots"]}
    if len(keys) != len(spec["slots"]) or len(keys) != len(spec["scenes"]) * spec["per_scene"]:
        raise ValueError("Duplicate or missing slot in plan")
    return spec


def check_row(root, slot, full_hash=False):
    d = folder(root, slot)
    row = read(d / "caption.json")
    if (
        any(row[k] != slot[k] for k in ("macro_scene", "id", "scenario_id", "seed"))
        or row["video"] != (d / "video.mp4").relative_to(root).as_posix()
        or not row["caption"].strip()
        or row.get("filtered") is not False
        or not (d / "video.mp4").is_file()
    ):
        raise ValueError(f"Inconsistent caption: {d}")
    if full_hash and sha(d / "video.mp4") != row["video_sha256"]:
        raise ValueError(f"Video hash mismatch: {d}")
    return row


def make_index(root, spec, records, scene):
    rows = [records[s["id"]] for s in spec["slots"] if s["macro_scene"] == scene and s["id"] in records]
    atomic(root / scene / "captions.jsonl", jsonl(rows))
