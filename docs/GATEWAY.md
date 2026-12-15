# 个人 API Key、视频网关与 FP8 模型

## 1. 申请与撤销

按团队《LiteLLM 网关使用教程》：登录团队 GPU 门户 → 右上角用户菜单 **账号与会话** → **账号与客户端** → **模型 API** → **创建 API Key**。明文只展示一次，复制到个人秘密管理器，确认已保存。创建或撤销通常需要约 30 秒生效。离岗、丢失或可能泄漏时在同一面板撤销，轮换后更新运行环境。

每人自己申请；模型白名单由管理员配置。**能登录集群、能用对话模型、能用视频模型是三件事**。先确认 H3 视频入口的个人授权；LiteLLM Key 是否也能用 H3 以管理员说明和视频入口 `/v1/models` 为准。不要拿同事的 Key 或管理 Key。内部地址请向负责人索取 `TEAM.internal.md`，Git 仓库不含真实地址和凭据。

申请权限时可以直接发：

> 用于第一视角主动交互数据生产，申请 MiniMax/MiniMax-H3 的异步 T2VA、查询、下载和清理本人任务权限；若不用本机 Qwen，另申请 Qwen/Qwen3.8-27B-FP8 的多图与 JSON Schema 能力。预计先 1 条，正式共 ___ 条，计划并发 ___、运行窗口 ___。请确认服务地址、网络范围、授权类型、配额/计费、保留时间及失败任务处理方式。

## 2. 三种服务不要混用

| 用途 | 入口变量（含 `/v1`） | 模型名 | 凭据 |
|---|---|---|---|
| H3 视频生成，必需 | `OMNI_VIDEO_BASE_URL` | `MiniMax/MiniMax-H3` | `PROAI_API_KEY` 或 `PROAI_API_KEY_FILE` |
| Qwen 本机 vLLM，本轮实际使用 | `QWEN_BASE_URL=http://127.0.0.1:18312/v1` | `Qwen3.8-27B-FP8` | 默认不设，限环回地址 |
| Qwen 经 LiteLLM，可选替代 | `QWEN_BASE_URL` 改为对话网关 | `Qwen/Qwen3.8-27B-FP8` | `QWEN_API_KEY` 或 `QWEN_API_KEY_FILE` |

`cp .env.example .env.local` 后仅把服务地址和模型别名改成批准值。文件不会自动加载，先审查内容再 `source .env.local`。密钥尽量由任务平台挂载的只读文件注入（仅本人可读），或在 Bash 临时输入：

```bash
set +x
source .env.local
read -r -s -p 'H3 personal key: ' PROAI_API_KEY; printf '\n'; export PROAI_API_KEY
# 只有使用对话网关才单独执行下一行：
# read -r -s -p 'Qwen personal key: ' QWEN_API_KEY; printf '\n'; export QWEN_API_KEY
python -m proactive check
# 全部工作结束后：unset PROAI_API_KEY QWEN_API_KEY
```

每个服务二选一：环境变量或 `_FILE`，不能同时使用。严禁放到命令行实参、Git、聊天、`mcc` manifest、镜像或日志。客户端不自动继承代理或 `.netrc`、不跟随重定向；只用批准的服务地址，HTTP 只用于受控内网，禁止经公网明文转发。`check` 仅查询两个 `/v1/models`，看不到模型就先排查账号、别名和网络，不能据此认定多图、生成和下载都可用。

## 3. 视频网关：当前 SGLang 异步协议

`Authorization: Bearer <个人凭据>`；每次 POST 带独立 `X-Request-Id`，它是**追踪号，不保证幂等**。以下是最终生产 worker 的参数组合，见 `proactive/gateway.py:payload()`：

```json
{
  "model": "MiniMax/MiniMax-H3", "task": "t2va", "quality": "fast",
  "prompt": "<含时间段的英文画面描述 + 连续第一视角约束>",
  "size": "960x544", "seconds": 8, "seed": 120810001,
  "num_inference_steps": 50, "extra_params": {"audio_flow_shift": 3.0}
}
```

1. `POST /v1/videos` → 记录 `id`，同时保存服务端 `X-Omni-Request-Id`、`X-Omni-Tier`、`X-Omni-Backend`（如有）。已受理不等于成功。
2. `GET /v1/videos/{id}` → 轮询，结束状态 `completed/succeeded/ready/done` 才下载；`failed/cancelled/canceled/expired/error` 隔离。
3. `GET /v1/videos/{id}/content` → `.video.part`，校验长度、FFprobe 规格、完整解码、SHA-256 后原子改名。**下载目标必须是持久卷**。
4. 仅确认本批本地视频与哈希一致后 `DELETE /v1/videos/{id}` 释放网关缓存；不删除本地视频。此时 caption 可能还没写完，后续仅从本地视频补 caption。清理未确认的数量单独统计。

**旧接口陷阱**：早期自建 MiniMax-H3-FL2VA-FP8 是 vLLM-Omni，本地 `POST /v1/videos/sync` 用 multipart，支持参考帧、`negative_prompt`、`flow_shift` 等旧字段。当前客户端仅实现异步文生音视频，不要照搬旧同步参数、在网关模型名后拼 `-FP8` 或把 `quality=fast` 当作量化规格证明；网关实际精度以服务方为准。遇到 `400 unsupported_request_mode` 停止放量，核对接口版本，而非换 Key 重发。

## 4. Qwen3.8-27B-FP8 注意事项

- 两次文本调用：基于参考提示变体改写，再按 `reaction_v2` 生成六个中英文字段。第三次**只输入 8 张按时序排列的 JPEG 和空对象**，不传 prompt、预期动作或声音。严格 JSON Schema，`enable_thinking=false`，`top_p=0.9`，上限 1,800 tokens。温度依次为 0.8 / 0 / 0。下游要求非空 `caption_zh`。
- 在单独、已批准的 GPU 环境中启动本机服务：指定 `QWEN_WEIGHTS` 为可读的本地 FP8 权重目录；可用 `VLLM_PYTHON` 指定镜像里的解释器。`bash tools/start_qwen.sh` 在前台运行，另开同节点终端运行客户端。`requirements.txt` **不安装** GPU 驱动、vLLM 或权重。确认镜像支持该架构、FP8 和相应 CUDA 内核。
- 实测配置来源：单卡 TP=1、`--enforce-eager`、GDN prefill Triton、上下文 32,768、并发序列 16、每次最多 8 图/0 视频。服务端 16 条序列不等于生产并发建议。客户端 Qwen 最多 4 个并行请求；多图不按纯文本吞吐量估算。显存紧张先降并发，勿自行更换精度或增加卡数。
- 特定历史混合镜像的 vLLM warmup 会为 Qwen 加载 MiniMax MSA 内核。**只有复现同一错误且镜像负责人确认后**，才用 `tools/qwen_overlay.py` 创建个人兼容层：设置 `RUN_DIR` 为新建私有临时目录，`PYTHONPATH` 首项为该解释器的绝对 site-packages 路径，运行脚本后仅在 Qwen 服务子进程前置 `$RUN_DIR/qwen-runtime` 到 `PYTHONPATH`。原源码不匹配就停止；不要改共享安装，不给 H3 使用。正常镜像无需此步骤。
- LiteLLM 是替代方案，使用完整带组织前缀的别名。实现发送 base64 图片而非原始视频。切换后先验证 8 图、结构化输出和模板参数；不要把历史本机运行结果说成网关已验证。只允许向获批服务发送这些画面。

## 5. 典型故障

| 现象 | 处理 |
|---|---|
| 401 / 403 | 检查 Key 是否生效、权限和两个入口是否配错。先停止新提交，禁止输出凭据。 |
| 404 model / 404 job | 前者对照该入口 `/models`；后者保留回执，查任务归属、保留期和暂时不可见。旧 worker 的 2 小时观察窗不是服务 SLA。 |
| 429 | 遵守 `Retry-After`，降低并发。H3 POST 记录 `retry_at`，同进程暂停新提交；Qwen 受限时本轮停止新增，冷却后续跑。 |
| POST 超时、5xx、成功但没拿到 ID | 可能已经计费，按 `unknown_submission` 隔离。用追踪号联系管理员，见 [恢复流程](RUNBOOK.md)。 |
| 下载失败 / caption 失败 | 保留回执和已落盘 MP4，再次 `run` 不重复生成。先确认规格是否真的变化。 |
