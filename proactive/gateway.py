"""One receipt per slot. A request ID is for tracing, NOT an idempotency guarantee."""

import os
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from . import media
from .files import read, save, sha

MODEL = "MiniMax/MiniMax-H3"
HELD = {"submitting", "unknown_submission", "terminal_error"}
READY = {"completed", "succeeded", "ready", "done"}
FAILED = {"failed", "cancelled", "canceled", "expired", "error"}


def secret(name):
    value, filename = os.getenv(name), os.getenv(name + "_FILE")
    if filename and value:
        raise ValueError(f"Set only one of {name} and {name}_FILE")
    return (Path(filename).read_text() if filename else value or "").strip()


def session(key):
    client = requests.Session()
    client.trust_env = False
    if key:
        client.headers["Authorization"] = "Bearer " + key
    return client


def endpoint(name, default=""):
    value = os.getenv(name, default).rstrip("/")
    u = urlsplit(value)
    if (
        u.scheme not in ("http", "https")
        or not u.hostname
        or u.username
        or u.query
        or u.fragment
        or u.hostname.endswith(".invalid")
        or not u.path.endswith("/v1")
    ):
        raise ValueError(f"Configure {name} with an authorized /v1 endpoint")
    return value


def payload(row):
    prompt = row["prompt_en"].rstrip() + (
        " Direct first-person viewpoint, one continuous shot."
        " Keep the assistant off-camera and silent. No cuts or titles."
    )
    return dict(
        model=MODEL,
        task="t2va",
        quality=row["quality"],
        prompt=prompt,
        size="960x544",
        seconds=8,
        seed=row["seed"],
        num_inference_steps=50,
        extra_params={"audio_flow_shift": 3.0},
    )


class Gateway:
    def __init__(self, deadline, poll=5):
        self.base = endpoint("OMNI_VIDEO_BASE_URL")
        self.key = secret("PROAI_API_KEY")
        if not self.key:
            raise ValueError("PROAI_API_KEY or PROAI_API_KEY_FILE required")
        self.deadline, self.poll = deadline, poll
        self.lock = threading.Lock()
        self.cooldown = 0
        self.stop = threading.Event()

    def check(self):
        with session(self.key) as client:
            r = client.get(self.base + "/models", timeout=(5, 15), allow_redirects=False)
            r.raise_for_status()
            if MODEL not in {x["id"] for x in r.json()["data"]}:
                raise RuntimeError("H3 unavailable for this account")
            print("H3", MODEL, "available", flush=True)

    def wait(self, seconds):
        if time.monotonic() + seconds >= self.deadline or self.stop.wait(seconds):
            raise TimeoutError("Run stopped; keep receipts for resume")

    def limit(self, response):
        try:
            delay = max(1, int(response.headers.get("Retry-After", "30")))
        except ValueError:
            delay = 60
        with self.lock:
            self.cooldown = max(self.cooldown, time.monotonic() + delay)
        return delay

    def submit(self, client, path, row, state):
        for _ in range(6):
            self.wait(max(0, state.get("retry_at", 0) - time.time()))
            while self.cooldown > time.monotonic():
                self.wait(max(0, self.cooldown - time.monotonic()))
            state = dict(
                state="submitting", client_request_id=str(uuid.uuid4()), submitted_at=time.time()
            )
            save(path, state)  # crash before receiving id => quarantine, not a duplicate POST
            try:
                r = client.post(
                    self.base + "/videos",
                    json=payload(row),
                    timeout=(10, 60),
                    headers={"X-Request-Id": state["client_request_id"]},
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                self.stop.set()
                state.update(state="unknown_submission", reason=type(exc).__name__)
                save(path, state)
                raise
            state.update(
                http=r.status_code,
                request_id=r.headers.get("X-Omni-Request-Id"),
                tier=r.headers.get("X-Omni-Tier"),
                backend=r.headers.get("X-Omni-Backend"),
            )
            if r.status_code == 429:
                state.update(state="limited", retry_at=time.time() + self.limit(r))
                save(path, state)
                print("HTTP429", row["macro_scene"], row["id"], flush=True)
                continue
            try:
                data = r.json()
            except ValueError:
                data = {}
            if not isinstance(data, dict) or not data.get("id") or not 200 <= r.status_code < 300:
                reason = "terminal_error" if 400 <= r.status_code < 500 else "unknown_submission"
                state.update(state=reason)
                if isinstance(data, dict) and isinstance(data.get("error"), dict):
                    state["error_code"] = data["error"].get("code")
                save(path, state)
                if reason == "unknown_submission" or r.status_code in (400, 401, 403, 404, 422):
                    self.stop.set()
                raise RuntimeError(f"POST {r.status_code}: {reason}, check api_job.json")
            state.update(state="accepted", id=data["id"], accepted_at=time.time())
            save(path, state)
            print("ACCEPTED", row["macro_scene"], row["id"], state["tier"], flush=True)
            return state
        raise TimeoutError("Repeated 429; resume later")

    def poll_video(self, client, path, state, url):
        while True:
            self.wait(0)
            try:
                r = client.get(url, timeout=(8, 35), allow_redirects=False)
            except requests.RequestException:
                self.wait(self.poll)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                self.wait(self.limit(r) if r.status_code == 429 else self.poll)
                continue
            if r.status_code == 404 and time.time() - state["submitted_at"] < 7200:
                self.wait(max(10, self.poll))
                continue
            if r.status_code in (404, 410):
                state.update(state="terminal_error", http=r.status_code, reason="remote_missing")
                save(path, state)
            r.raise_for_status()
            status = r.json()["status"]
            if status in FAILED:
                state.update(state="terminal_error", reason=status)
                save(path, state)
                raise RuntimeError("Gateway reported " + status)
            if status in READY:
                state.setdefault("ready_seen", time.time())
                save(path, state)
                return
            if status in ("in_progress", "running", "processing") and "running_seen" not in state:
                state["running_seen"] = time.time()
                save(path, state)
            self.wait(self.poll)

    def render(self, directory, row):
        path = directory / "api_job.json"
        video = directory / "video.mp4"
        state = read(path) if path.exists() else {}
        if state.get("state") in HELD:
            raise ValueError("Protected receipt; reconcile before retry")
        with session(self.key) as client:
            if not state.get("id"):
                if video.exists() or (path.exists() and state.get("state") != "limited"):
                    raise ValueError("Inconsistent slot; refusing to submit")
                state = self.submit(client, path, row, state)
            if not isinstance(state["id"], str) or state["id"] in (".", ".."):
                raise ValueError("Invalid gateway receipt ID")
            url = self.base + "/videos/" + quote(state["id"], safe="")
            if not video.exists():
                if state.get("state") == "downloaded":
                    raise ValueError("Missing previously downloaded video")
                self.poll_video(client, path, state, url)
                temp = directory / ".video.part"
                with client.get(
                    url + "/content", stream=True, timeout=(10, 120), allow_redirects=False
                ) as r:
                    if r.status_code != 200:
                        raise RuntimeError(f"Content HTTP {r.status_code}")
                    with temp.open("wb") as stream:
                        for block in r.iter_content(1024 * 1024):
                            stream.write(block)
                        stream.flush()
                        os.fsync(stream.fileno())
                    if int(r.headers.get("Content-Length", temp.stat().st_size)) != temp.stat().st_size:
                        raise ValueError("Short download")
                state.update(media=media.validate(temp), sha256=sha(temp))
                save(path, state)
                temp.replace(video)
            if not state.get("sha256") or sha(video) != state["sha256"]:
                raise ValueError("Hash mismatch, keeping gateway copy")
            if state.get("state") != "downloaded":
                state.update(state="downloaded", downloaded_at=time.time())
                save(path, state)
            if "cleaned_at" not in state:
                for delay in (0, 3, 8):
                    self.wait(delay)
                    try:
                        r = client.delete(url, timeout=(5, 12), allow_redirects=False)
                    except requests.RequestException:
                        continue
                    state["cleanup_http"] = r.status_code
                    if r.status_code in (200, 202, 204, 404, 410):
                        state["cleaned_at"] = time.time()
                        break
                    if r.status_code == 429:
                        self.wait(self.limit(r))
                save(path, state)
                if "cleaned_at" not in state:
                    print("CLEANUP_PENDING", directory.name, flush=True)
        return state
