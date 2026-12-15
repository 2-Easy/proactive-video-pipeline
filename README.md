# 主动交互视频数据生产 Pipeline

## TL;DR

- **做什么**：生成机器人第一视角的 8 秒视频，保留触发线索之后的反应时间，再让视觉模型只看实际画面写中文 caption。覆盖 S1–S8 共 50 个子场景。**不做语义过滤。**
- **模型分工**：Qwen3.8-27B-FP8 写双语 prompt、看图写 caption；MiniMax/MiniMax-H3 通过视频网关异步生成带声音的 MP4。两个服务的 URL、模型名和密钥配置不能混用。
- **接手旧批次**：`20261208` 已完成 **4,000 条（8 × 500）**，不要重跑。旧数据分两个归档根目录，读两套 `captions.jsonl`，按 `(macro_scene,id)` 核对。历史 1,375 条另算。见 [批次记录](docs/BATCH.md)。
- **开新批次**：先离线测试 → 申请个人 Key → `check` → 单条试产并看视频 → 确认预算后放量 → `verify` → 抽检。`run --execute` 会调用付费或占用额度的服务，并在视频落盘、校验成功后清理对应远端副本。
- **交给 AI**：直接复制 [新对话交接提示](AGENTS.md#新对话直接复制)。真实地址和归档路径由项目负责人通过内部渠道给出，**不收发明文密钥**。

## 五分钟离线上手

在仓库根目录操作。Linux/macOS、Python 3.11+（本次测 3.12），需要 `ffmpeg` / `ffprobe`；Windows 请用 WSL。仅客户端依赖 requests；自建模型用团队的独立 GPU 镜像。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
ffmpeg -version && ffprobe -version
python -m unittest discover -s tests -v
python -m proactive plan runs/demo --batch demo --scenes S1 S4 --per-scene 1
python -m proactive status runs/demo
```

预期：测试通过，生成 2 个待处理编号，**不调用外网、不消耗 GPU**。测试会故意模拟无效视频、503、429 和 POST 超时，看到 `PENDING` 属预期；没有 FFmpeg 时媒体集成测试会跳过。`plan` 要求全新目录，续跑不要再 `plan`。

## 集群 Skill

使用模型算力集群时，让 AI 先读 [model-cluster/SKILL.md](skills/model-cluster/SKILL.md)，再按 [运行手册](docs/RUNBOOK.md) 操作。仓库包含 Skill 说明，不包含 `mcc` 客户端或登录凭据。请按团队指引安装 `mcc`，用本人账号登录。

## 首次真实试产

阅读 [网关、Key 和 FP8](docs/GATEWAY.md) 后，在**能访问内网的授权计算环境**配置服务。`RUN` 应位于有足够空间、支持文件锁和原子重命名的持久卷；不要把生产目录设在笔记本临时盘。示例命令只在获得调用授权后执行：

```bash
python -m proactive check                 # 两个 /v1/models，只读，不能证明生成成功
RUN=/workspace/runs/pilot01
python -m proactive plan "$RUN" --batch pilot01 --scenes S4 --per-scene 1
python -m proactive run "$RUN" --workers 1 --max-slots 1 --minutes 30 --execute
python -m proactive verify "$RUN"
```

看 `S4/new_pilot01_0001/{request.json,video.mp4,caption.json}`：是否为第一视角、约第 3 秒出现关键动作、片尾还有可判断的后续状态、caption 是否符合实际画面。试产不计入正式批次。正式流程见 [运行与故障恢复](docs/RUNBOOK.md)。

## 团队交接与 Git

拿到离线 Git 包可执行 `git clone proactive-video-pipeline.bundle proactive-video-pipeline`，进入仓库后按上面步骤安装依赖。bundle 克隆出的 `origin` 是本地文件，不是 GitHub。内部成员另向负责人索取 `docs/TEAM.internal.md`，只在本地存放；它没有被 Git 跟踪。请勿直接压缩整个工作目录。

发布前检查 `git status`、`git log --oneline`、`git ls-files`、`git remote -v`，确认提交身份、提示词分享权限及仓库可见性。默认建议团队私有仓库。获得明确授权后才添加 GitHub 远端（若已有同名远端先核对），推送 `main`。不要用 `git add -f` 上传内部材料。

## 从哪里改

| 需求 | 入口 |
|---|---|
| 调整场景、中文名称、参考示例 | [config/scenes.json](config/scenes.json) · 50 条定义、285 条参考；计划时快照 |
| 编号、轮转、种子、原子写盘 | [proactive/files.py](proactive/files.py) |
| 改 `reaction_v2`、盲看 caption、结构化输出 | [proactive/qwen.py](proactive/qwen.py) |
| H3 请求、轮询、退避、回执和清理 | [proactive/gateway.py](proactive/gateway.py) |
| 解码、音视频规格与抽帧 | [proactive/media.py](proactive/media.py) |
| 命令、并发、断点恢复 | [命令入口](proactive/__main__.py) · [调度](proactive/runner.py) |
| 合并归档、分层抽检、离线联动看板 | [抽检与复盘](docs/BATCH.md) · [audit.py](tools/audit.py) · [review.py](tools/review.py) |

这是从原生产脚本提炼的**新批次客户端**，不是历史运行目录的拷贝。旧批次只读核对；不直接接管旧分片、不自动提交集群作业、不公开上传视频。重构版通过了本地模拟服务与媒体测试，真实网关仍需在接手环境做单条验收。
