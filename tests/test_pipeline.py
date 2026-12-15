"""No accounts, external traffic, GPU or production assets required."""

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import requests

from proactive.files import CATALOG, SCENES, folder, load, plan, read, save
from proactive.gateway import MODEL, Gateway, payload
from proactive.runner import inspect, resolve, run
from tools.audit import audit


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/v1/models":
            self.reply({"data": [{"id": MODEL}, {"id": "Qwen3.8-27B-FP8"}]})
        elif self.path == "/v1/videos/example/content":
            self.reply(self.server.media)
        elif self.path == "/v1/videos/example":
            self.reply({"status": "completed"})
        else:
            self.reply({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/videos":
            self.server.submissions.append(body)
            self.reply({"id": "example"}, 202)
        else:
            fields = body["response_format"]["json_schema"]["schema"]["required"]
            if "caption_zh" in fields:
                self.server.images = body["messages"][1]["content"]
                if self.server.fail_caption:
                    self.reply({}, 503)
                    return
            result = json.dumps({field: "可见动作" for field in fields})
            self.reply({"choices": [{"message": {"content": result}}]})

    def do_DELETE(self):
        self.server.deletes.append(self.path)
        self.reply({})


class PipelineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "batch"
        env = patch.dict(
            os.environ,
            {
                "PROAI_API_KEY": "test-only",
                "OMNI_VIDEO_BASE_URL": "http://127.0.0.1:1/v1",
                "PROAI_API_KEY_FILE": "",
                "QWEN_API_KEY": "",
                "QWEN_API_KEY_FILE": "",
                "QWEN_MODEL": "Qwen3.8-27B-FP8",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def test_plan_and_snapshot(self):
        rows = plan(self.root, "pilot", SCENES, 500, 42, "fast")
        self.assertEqual(len(rows), 4000)
        self.assertEqual(len({x["scenario_id"] for x in rows}), 50)
        self.assertEqual(len({x["seed"] for x in rows}), 4000)
        self.assertEqual(sum(len(x["examples"]) for x in read(CATALOG).values()), 285)
        with self.assertRaises(FileExistsError):
            plan(self.root, "pilot", ["S1"], 1, 0, "fast")
        save(self.root / "scenes.json", {})
        with self.assertRaises(ValueError):
            load(self.root)

    def test_h3_contract(self):
        body = payload(dict(prompt_en="sample", seed=5, quality="fast"))
        self.assertEqual(body["task"], "t2va")
        self.assertEqual(body["model"], MODEL)
        self.assertEqual(body["extra_params"], {"audio_flow_shift": 3.0})
        self.assertEqual(
            (body["seconds"], body["num_inference_steps"], body["size"]), (8, 50, "960x544")
        )
        self.assertNotIn("negative_prompt", body)

    def test_unknown_never_reposted(self):
        x = plan(self.root, "pilot", ["S2"], 1, 0, "fast")[0]
        d = folder(self.root, x)
        save(d / "request.json", dict(x, prompt_en="sample"))
        gw = Gateway(time.monotonic() + 60)
        with patch("requests.Session.post", side_effect=requests.Timeout) as post:
            with self.assertRaises(requests.Timeout):
                gw.render(d, read(d / "request.json"))
            self.assertEqual(run(self.root, 1, 1, None), 2)
            self.assertEqual(post.call_count, 1)
        resolve(self.root, "S2", x["id"], "recovered", False)
        self.assertEqual(read(d / "api_job.json")["id"], "recovered")
        self.assertEqual(len(list(d.glob("receipt-*.json"))), 1)

    def test_rate_limit(self):
        gw = Gateway(time.monotonic() + 2)
        r = requests.Response()
        r.status_code = 429
        r.headers["Retry-After"] = "45"
        p = self.root / "api_job.json"
        with patch("requests.Session.post", return_value=r) as post:
            with self.assertRaises(TimeoutError):
                gw.render(
                    self.root, dict(id="a", macro_scene="S1", quality="fast", seed=1, prompt_en="test")
                )
            self.assertEqual(post.call_count, 1)
        self.assertEqual(read(p)["state"], "limited")
        self.assertGreater(read(p)["retry_at"], time.time() + 40)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_http_media_resume_and_audit(self):
        x = plan(self.root, "pilot", ["S4"], 1, 0, "fast")[0]
        d = folder(self.root, x)
        test_movie = self.root / "generated.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=blue:size=960x544:rate=24",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=32000:cl=stereo",
                "-t",
                "8",
                "-c:v",
                "mpeg4",
                "-c:a",
                "aac",
                str(test_movie),
            ],
            check=True,
        )
        http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(http.server_close)
        http.media = b"not a valid video"
        http.submissions = []
        http.deletes = []
        http.fail_caption = True
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        os.environ["QWEN_BASE_URL"] = os.environ["OMNI_VIDEO_BASE_URL"] = (
            f"http://127.0.0.1:{http.server_port}/v1"
        )
        self.assertEqual(run(self.root, 1, 1, None), 2)
        self.assertEqual(http.deletes, [])
        self.assertFalse((d / "video.mp4").exists())
        http.media = test_movie.read_bytes()
        self.assertEqual(run(self.root, 1, 1, None), 2)
        self.assertTrue((d / "video.mp4").exists())
        self.assertFalse((d / "caption.json").exists())
        self.assertEqual(http.deletes, ["/v1/videos/example"])
        http.fail_caption = False
        self.assertEqual(run(self.root, 1, 1, None), 0)
        self.assertEqual(run(self.root, 1, 1, None), 0)
        inspect(self.root, load(self.root), True)
        self.assertEqual(len(http.submissions), 1)
        self.assertEqual(len(http.images), 9)
        self.assertEqual(http.images[0]["text"], "{}")
        self.assertIn("3–8 s", http.submissions[0]["prompt"])
        self.assertEqual(len(audit([self.root], "pilot", ["S4"], 1, 1, 0)), 1)
        with self.assertRaises(ValueError):
            audit([self.root, self.root], "pilot", ["S4"], 1, 1, 0)
        (d / "video.mp4").write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            inspect(self.root, load(self.root), True)
