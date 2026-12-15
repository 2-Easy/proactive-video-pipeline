"""Qwen is called twice to plan, then once with images only to caption."""

import base64
import json
import os
import tempfile
import threading
from pathlib import Path

from .gateway import MODEL, endpoint, secret, session
from .media import frames

REWRITE = """Write an original, concrete eight-second video generation prompt in English and matching Chinese.
Preserve the supplied first-person scenario, event or deliberately quiet non-event, spatial role and time order.
Vary context-appropriate visual details such as the subject, surroundings, lighting or staging. Use three
chronological beats and a single uncut shot. Describe what appears in the video. Do not show or narrate the
future assistant response. Preserve the core scenario."""
CAPTION = (
    "按顺序观察这些视频截帧，写一段独立、自然的中文视频描述。说明看得见的场所、人物、物品和动作随时间的变化。"
    "若是静态画面，直接描述状态。仅据画面描述，不推断声音、隐含目的或机器人应当采取的行动。"
)
VISUAL = (
    "以固定建筑结构作远近参照",
    "构图保留动作前后的同一背景",
    "突出人与物体之间的空间关系",
    "用场内自然光清楚照亮主要动作",
    "在一个连贯视野中同时容纳主体与背景",
)


class Qwen:
    def __init__(self):
        self.base = endpoint("QWEN_BASE_URL", "http://127.0.0.1:18312/v1")
        self.model = os.getenv("QWEN_MODEL", "Qwen3.8-27B-FP8")
        self.key = secret("QWEN_API_KEY")
        self.limit = threading.BoundedSemaphore(4)

    def check(self):
        with session(self.key) as client:
            r = client.get(self.base + "/models", timeout=(5, 15), allow_redirects=False)
            r.raise_for_status()
            if self.model not in {x["id"] for x in r.json()["data"]}:
                raise RuntimeError("Qwen model unavailable; check model alias and permissions")
            print("Qwen", self.model, "available", flush=True)

    def ask(self, instruction, data, fields, images=(), temp=0):
        content = [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]
        for path in images:
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            content.append(
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + encoded}}
            )
        schema = {
            "type": "object",
            "properties": {f: {"type": "string"} for f in fields},
            "required": list(fields),
            "additionalProperties": False,
        }
        body = dict(
            model=self.model,
            messages=[{"role": "system", "content": instruction}, {"role": "user", "content": content}],
            temperature=temp,
            top_p=0.9,
            max_tokens=1800,
            chat_template_kwargs={"enable_thinking": False},
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "visual_fields", "strict": True, "schema": schema},
            },
        )
        with self.limit, session(self.key) as client:
            r = client.post(
                self.base + "/chat/completions", json=body, timeout=(10, 240), allow_redirects=False
            )
            r.raise_for_status()
            obj = json.loads(r.json()["choices"][0]["message"]["content"])
        if set(obj) != set(fields) or any(
            not isinstance(x, str) or not x.strip() for x in obj.values()
        ):
            raise ValueError("Invalid Qwen structured output")
        return {k: v.strip() for k, v in obj.items()}

    def prompt(self, slot, scene):
        v = slot["variant"]
        ref = scene["examples"][(v - 1) % len(scene["examples"])]
        first = self.ask(
            REWRITE,
            dict(
                scene=scene["name"],
                source_en=ref["prompt_en"],
                source_zh=ref["prompt_zh"],
                variation=v,
                visual_direction=VISUAL[(v - 1) % 5],
            ),
            ("prompt_en", "prompt_zh"),
            temp=0.8,
        )
        t = 3 if slot["macro_scene"] == "S4" else 4
        instruction = f"""Rewrite the given video as three concrete beats for an eight-second first-person uncut shot.
Preserve the original setting, people and event. First establish the scene. By second {t}, make the subscenario
 decision cue visible. During the remaining seconds show natural observable aftermath. If quiet, continue ordinary
activity. Show no assistant response. Return matching English and Chinese visual descriptions in each corresponding
field. Omit timestamps; the program adds them."""
        beats = self.ask(
            instruction,
            dict(scenario_id=slot["scenario_id"], sub_scenario_name=scene["name"], **first),
            ("setup_en", "cue_en", "after_en", "setup_zh", "cue_zh", "after_zh"),
        )

        def render(lang):
            return " ".join(
                f"{label}: {beats[k + '_' + lang]}"
                for label, k in [("0–1 s", "setup"), (f"1–{t} s", "cue"), (f"{t}–8 s", "after")]
            )

        return dict(
            **slot,
            sub_scenario_name=scene["name"],
            video_model=MODEL,
            video_backend="h3_gateway",
            prompt_model=self.model,
            prompt_strategy="reaction_v2",
            cue_second=str(t),
            visible_cue=beats["cue_zh"],
            final_state=beats["after_zh"],
            prompt_en=render("en"),
            prompt_zh=render("zh"),
        )

    def caption(self, video):
        with tempfile.TemporaryDirectory() as tmp:
            return self.ask(CAPTION, {}, ("caption_zh",), images=frames(video, Path(tmp)))["caption_zh"]
