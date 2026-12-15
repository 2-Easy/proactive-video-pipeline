import argparse
import sys
from pathlib import Path

from .files import SCENES, exclusive, load, make_index, plan
from .gateway import Gateway
from .qwen import Qwen
from .runner import cleanup, inspect, resolve, run


def main():
    parser = argparse.ArgumentParser(description="Proactive interaction video production")
    subs = parser.add_subparsers(dest="action", required=True)
    commands = {
        name: subs.add_parser(name)
        for name in ("plan", "check", "run", "status", "verify", "reindex", "resolve", "cleanup")
    }
    for name, cmd in commands.items():
        if name != "check":
            cmd.add_argument("root", type=Path)
    p = commands["plan"]
    p.add_argument("--batch", required=True)
    p.add_argument("--scenes", nargs="+", default=list(SCENES), choices=SCENES)
    p.add_argument("--per-scene", type=int, default=1)
    p.add_argument("--seed", type=int, default=120800000)
    p = commands["run"]
    p.add_argument("--workers", type=int, choices=range(1, 17), default=1)
    p.add_argument("--minutes", type=int, default=60)
    p.add_argument(
        "--max-slots", type=int, default=None, help="Limit attempts including resumes, not target total"
    )
    p.add_argument(
        "--execute",
        action="store_true",
        required=True,
        help="Authorize API calls and removal of verified gateway copies",
    )
    commands["cleanup"].add_argument("--execute", action="store_true", required=True)
    p = commands["resolve"]
    p.add_argument("scene", choices=SCENES)
    p.add_argument("slot_id")
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--remote-id")
    choice.add_argument("--confirmed-no-live-job", action="store_true")
    a = parser.parse_args()
    if a.action == "check":
        Qwen().check()
        Gateway(0).check()
        return 0
    root = a.root
    if a.action == "plan":
        slots = plan(root, a.batch, a.scenes, a.per_scene, a.seed, "fast")
        print(len(slots), "planned; no API calls")
    elif a.action == "run":
        if a.minutes < 1 or (a.max_slots is not None and a.max_slots < 1):
            parser.error("Positive limits required")
        return run(root, a.workers, a.minutes, a.max_slots)
    elif a.action == "resolve":
        resolve(root, a.scene, a.slot_id, a.remote_id, a.confirmed_no_live_job)
    elif a.action == "cleanup":
        cleanup(root)
    elif a.action == "reindex":
        with exclusive(root):
            spec = load(root)
            records, *_ = inspect(root, spec)
            for g in spec["scenes"]:
                make_index(root, spec, records[g], g)
    else:
        inspect(root, load(root), verify=a.action == "verify")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        # No request bodies, headers, environment dumps or signed URLs in job logs.
        status = getattr(getattr(e, "response", None), "status_code", "")
        msg = (
            str(e) if type(e) in (ValueError, RuntimeError, FileExistsError, FileNotFoundError) else ""
        )
        print("ERROR", type(e).__name__, status, msg, file=sys.stderr)
        sys.exit(1)
