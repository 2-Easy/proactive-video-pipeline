"""One writer per planned batch. A blocked slot never spins or triggers an automatic replay."""

import shutil
import time
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from .files import check_row, exclusive, folder, jsonl, load, make_index, read, save, sha
from .gateway import HELD, Gateway
from .qwen import Qwen


def inspect(root, spec, verify=False):
    counts = Counter()
    records = defaultdict(dict)
    hashes = set()
    outstanding = []
    fresh = []
    for s in spec["slots"]:
        d = folder(root, s)
        receipt = d / "api_job.json"
        state = read(receipt) if receipt.exists() else {}
        if (d / "caption.json").exists():
            r = check_row(root, s, verify)
            records[s["macro_scene"]][s["id"]] = r
            hashes.add(r["video_sha256"])
            counts["done"] += 1
            if not state.get("cleaned_at"):
                counts["cleanup_pending"] += 1
        elif state.get("state") in HELD:
            counts["held"] += 1
            print("HELD", s["macro_scene"], s["id"], state["state"])
        elif state.get("id") or (d / "video.mp4").exists():
            outstanding.append(s)
            counts["resume"] += 1
        else:
            fresh.append(s)
            counts["pending"] += 1
    for g in spec["scenes"]:
        print(g, len(records[g]), "/", spec["per_scene"])
        if verify:
            index = root / g / "captions.jsonl"
            if not index.is_file() or index.read_text(encoding="utf-8") != jsonl(records[g].values()):
                raise ValueError(f"{g}: stale index; run reindex")
    print(dict(counts), "distinct_hashes", len(hashes), flush=True)
    if verify and counts["done"] != len(spec["slots"]):
        raise ValueError("Incomplete batch")
    return records, outstanding, fresh, counts


def one(root, slot, defs, qwen, gateway):
    d = folder(root, slot)
    d.mkdir(parents=True, exist_ok=True)
    request = d / "request.json"
    if not request.exists():
        if (d / "api_job.json").exists() or (d / "video.mp4").exists():
            raise ValueError("Missing original request; refusing to regenerate")
        save(request, qwen.prompt(slot, defs[slot["scenario_id"]]))
    row = read(request)
    if any(row[k] != v for k, v in slot.items()):
        raise ValueError("Request and plan disagree")
    state = gateway.render(d, row)
    video = d / "video.mp4"
    caption = qwen.caption(video)
    row.update(
        origin="new",
        video=video.relative_to(root).as_posix(),
        video_api_id=state["id"],
        video_sha256=state["sha256"],
        caption=caption,
        caption_source=qwen.model + "_observed_frames",
        filtered=False,
    )
    save(d / "caption.json", row)
    return row


def run(root, workers, minutes, maximum):
    with exclusive(root):
        spec = load(root)
        defs = read(root / "scenes.json")
        records, resume, fresh, counts = inspect(root, spec)
        for g in spec["scenes"]:
            make_index(root, spec, records[g], g)
        if not (resume or fresh):
            return 2 if counts["held"] else 0
        if not all(shutil.which(binary) for binary in ("ffmpeg", "ffprobe")):
            raise RuntimeError("Install ffmpeg and ffprobe before starting a batch")
        gateway = Gateway(time.monotonic() + minutes * 60)
        qwen = Qwen()
        qwen.check()
        gateway.check()
        remaining = maximum or len(spec["slots"])
        dirty = Counter()
        errors = 0
        try:
            with ThreadPoolExecutor(workers) as pool:
                try:
                    # Drain previously accepted jobs first. Do not keep posting while a timeout hides in-flight work.
                    for group in (resume, fresh):
                        it = iter(group)
                        active = {}
                        while True:
                            while (
                                len(active) < workers
                                and remaining
                                and not gateway.stop.is_set()
                                and time.monotonic() < gateway.deadline
                            ):
                                slot = next(it, None)
                                if slot is None:
                                    break
                                active[pool.submit(one, root, slot, defs, qwen, gateway)] = slot
                                remaining -= 1
                            if not active:
                                break
                            for fut in wait(active, return_when=FIRST_COMPLETED).done:
                                slot = active.pop(fut)
                                g, k = slot["macro_scene"], slot["id"]
                                try:
                                    row = fut.result()
                                except Exception as e:
                                    errors += 1
                                    code = getattr(getattr(e, "response", None), "status_code", "")
                                    print("PENDING", g, k, type(e).__name__, code, flush=True)
                                    p = folder(root, slot) / "api_job.json"
                                    st = read(p) if p.exists() else {}
                                    if (
                                        errors >= 4
                                        or code in (401, 403, 429)
                                        or (
                                            st.get("id")
                                            and st.get("state") not in HELD | {"downloaded"}
                                        )
                                    ):
                                        gateway.stop.set()
                                    continue
                                records[g][k] = row
                                dirty[g] += 1
                                print("CAPTION_OK", g, k, flush=True)
                                if dirty[g] >= 10:
                                    make_index(root, spec, records[g], g)
                                    dirty[g] = 0
                except BaseException:
                    gateway.stop.set()
                    raise
        finally:
            for g in spec["scenes"]:
                make_index(root, spec, records[g], g)
        return 0 if sum(map(len, records.values())) == len(spec["slots"]) else 2


def resolve(root, g, k, remote_id, confirmed):
    with exclusive(root):
        spec = load(root)
        s = next((s for s in spec["slots"] if (s["macro_scene"], s["id"]) == (g, k)), None)
        if not s:
            raise ValueError("Unknown slot")
        d = folder(root, s)
        receipt = d / "api_job.json"
        state = read(receipt)
        if state["state"] not in HELD or (d / "video.mp4").exists() or (d / "caption.json").exists():
            raise ValueError("Only held slots without media may be reconciled")
        save(d / f"receipt-{time.time_ns()}.json", state)
        if remote_id:
            if not remote_id.strip() or remote_id in (".", ".."):
                raise ValueError("Invalid remote ID")
            state.update(state="accepted", id=remote_id, submitted_at=time.time())
            save(receipt, state)
        elif confirmed:
            receipt.unlink()
        else:
            raise ValueError("Reconciliation requires confirmation")


def cleanup(root):
    with exclusive(root):
        spec = load(root)
        gateway = Gateway(time.monotonic() + 600)
        for slot in spec["slots"]:
            d = folder(root, slot)
            if not (d / "caption.json").exists():
                continue
            state = read(d / "api_job.json")
            if state.get("cleaned_at"):
                continue
            row = check_row(root, slot, True)
            if (
                state.get("state") != "downloaded"
                or not state.get("id")
                or state["id"] != row["video_api_id"]
                or state["sha256"] != sha(d / "video.mp4")
            ):
                raise ValueError("Unverified receipt; not deleting")
            result = gateway.render(d, row)
            if "cleaned_at" not in result:
                raise RuntimeError("Remote cleanup still pending")
