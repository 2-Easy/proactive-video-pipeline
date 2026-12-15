"""Merge one or more read-only S*/captions.jsonl trees. Never downloads or filters video."""

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path


def audit(roots, batch, scenes, per_scene, sample_size, seed):
    rng = random.Random(seed)
    seen = set()
    hashes = set()
    selected = []
    models = Counter()
    stats = Counter()
    for g in scenes:
        groups = defaultdict(list)
        for j, root in enumerate(roots):
            with (root / g / "captions.jsonl").open(encoding="utf-8") as stream:
                for line in stream:
                    if not line.strip():
                        continue
                    r = json.loads(line)
                    k = r["id"]
                    if not k.startswith("new_" + batch + "_"):
                        continue
                    if (g, k) in seen:
                        raise ValueError(f"Overlapping archives: {g}/{k}. Resolve before counting.")
                    if (
                        r["macro_scene"] != g
                        or not r["scenario_id"].startswith(g + "-")
                        or r["video"] != f"{g}/{k}/video.mp4"
                        or not r["caption"].strip()
                        or r.get("filtered") is not False
                        or not re.fullmatch("[0-9a-f]{64}", r["video_sha256"])
                    ):
                        raise ValueError(f"Invalid record {g}/{k}")
                    seen.add((g, k))
                    hashes.add(r["video_sha256"])
                    models[r.get("video_model", "unspecified")] += 1
                    stats[r.get("prompt_strategy") or "unspecified"] += 1
                    groups[r["scenario_id"]].append(dict(r, archive_index=j))
        expected = {f"new_{batch}_{n:04d}" for n in range(1, per_scene + 1)}
        actual = {k for scene, k in seen if scene == g}
        if actual != expected:
            raise ValueError(
                f"{g}: missing {len(expected - actual)}, unexpected {len(actual - expected)}"
            )
        labels = sorted(groups)
        extra = rng.sample(labels, sample_size % len(labels))
        chosen = []
        for label in labels:
            n = sample_size // len(labels) + int(label in extra)
            chosen += rng.sample(sorted(groups[label], key=lambda x: x["id"]), n)
        selected.extend(dict(x, slot=f"{g[1:]}-{k:02d}") for k, x in enumerate(chosen))
        print(g, len(actual), "subscenarios", len(groups), "sample", len(chosen))
    print("keys", len(seen), "distinct indexed hashes", len(hashes), "sample", len(selected))
    print("video_model", dict(models), "prompt_strategy", dict(stats))
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("roots", type=Path, nargs="+")
    p.add_argument("--batch", required=True)
    p.add_argument("--per-scene", type=int, required=True)
    p.add_argument("--scenes", nargs="+", default=[f"S{i}" for i in range(1, 9)])
    p.add_argument("--sample", type=int, default=0, help="per scene")
    p.add_argument("--seed", type=int, default=20261214)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if not 0 <= a.sample <= a.per_scene or a.per_scene < 1 or (a.sample and not a.out):
        p.error("Require 0 <= sample <= per-scene and an output path for sampling")
    rows = audit(a.roots, a.batch, a.scenes, a.per_scene, a.sample, a.seed)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        with a.out.open("x", encoding="utf-8") as stream:
            json.dump(rows, stream, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
