# 运行与恢复手册

## 先判断是哪种任务

- **只核对已完成的 4,000 条**：跳到 [历史批次与抽检](BATCH.md)，不要创建新计划。
- **新生产**：确认目标数量、批次号、输出根、种子、权限与预算。试产和正式批次分开，独立目录；换批次要换 seed 基数，否则同场景同序号会复用旧种子。
- **续跑**：只接受本仓库生成的 `plan.json` 和 `scenes.json`。确认没有其他写进程，先 `status`，再对原根运行 `run`，不能重建计划。旧生产 worker 的回执禁止直接挪到新目录。

## 流程和目录

```text
场景库 → 轮转分配子场景、参考 prompt 与 seed → Qwen 中英改写 → reaction_v2
 → H3 异步提交与查询 → 本地临时文件 → 音视频规格、全解码和哈希
 → 持久卷 MP4 → 清理本人网关副本 → 8 帧盲看 caption → 每场景 JSONL → 核验、抽检

<root>/plan.json                  编号、场景、seed、参考 ID、配置快照摘要
       scenes.json                本批固定使用的场景快照
       S1/captions.jsonl          从完成记录汇总的索引，可重建
       S1/new_<batch>_0001/
          request.json            中英提示、线索与后续状态，重启时复用
          api_job.json            受理、追踪、时间戳、媒体校验与清理回执（内部）
          video.mp4               原始带声音成片
          caption.json            caption、相对视频路径、SHA-256、来源、filtered:false
```

`n` 从 1 起，子场景按排序循环，走完一轮再切换参考变体。`seed = 基数 + 场景数字 × 10000 + n`。相同 seed 不保证跨服务逐字节复现，应保留请求和回执。场景快照固定后，改仓库 `config/scenes.json` 只影响后续新计划。运行前记录 Git commit、模型别名和资源上限，续跑尽量沿用相同版本。

`reaction_v2`：0–1 秒建立关系，S4 最迟第 3 秒、其他场景最迟第 4 秒呈现线索，余下时间保持自然后续；安静负例不强造事件。生成视频不展示助手回答。**这是提示词目标，不是已验证时间戳。**

## 集群部署（按需）

1. 先读 `mcc --help` 和相关子命令 `--help`，用自己的团队身份交互登录，检查 `mcc whoami`、`mcc status`、`mcc projects`、`mcc options`、`mcc templates`、`mcc storage volumes`。确认镜像、额度、授权挂载和持久卷空间。不要复制历史账号、项目 ID 或任务 key。
2. 在干净提交上 `git archive --format=tar.gz -o /tmp/proactive-src.tar.gz HEAD`。只传这个代码包，例如 `mcc storage upload fast code/proactive-VERSION.tar.gz /tmp/proactive-src.tar.gz`，替换 VERSION 为唯一版本，并确认上传 ready。任务内解压至个人 `/workspace` 的空目录。在已装 Python、requests、FFmpeg 的镜像执行；本机 Qwen 另需 GPU 模型环境。
3. CLI 不会自动申请 GPU。走团队对话网关时客户端无需自己加载 Qwen 权重；本机 vLLM 方案需要批准的一张兼容 GPU。网关 H3 不占用客户端自部署 H3 的卡。任务命令应先启动本机 Qwen（如使用），等待 `/health` 成功或超时退出，再 `check`、`run`；使用退出陷阱只清理本任务启动的服务。密钥仅通过批准的运行期密钥机制提供，不打进代码包或任务 JSON。
4. manifest 填真实 `name/project_id/purpose/command` 和获批的模板或资源，设置合理 `max_runtime`，给落盘留余量。先 `mcc jobs submit --manifest job.json --dry-run`；它不代表已启动。确认获准后 `mcc jobs submit --manifest job.json --key "$SUBMIT_KEY"`。每个新任务固定唯一的 16–80 字符提交编号，私下记录编号与任务 ID。超时重试必须原内容、原编号。**集群提交编号不是模型 API Key，也不是 H3 任务 ID。**
5. `mcc jobs get "$JOB_ID"`、`mcc jobs logs "$JOB_ID"` 核对状态和日志。只取消获授权的指定任务。完成后确认实际终态和资源释放，不能只看提交成功。代码只写指定根，不会自动复制到旧共享目录。

## 正式生产示例

以下示例以**已经通过独立单条试产且用户批准 4,000 条**为前提。先建计划后按限额分段执行，示例值不是新的授权。

```bash
RUN=/workspace/runs/batch02
python -m proactive plan "$RUN" --batch batch02 --per-scene 500 --seed 220000000
python -m proactive status "$RUN"
python -m proactive check
# 首段：每类一条。若尚未全部完成，run 返回 2，这是有意的，先核对进度。
python -m proactive run "$RUN" --workers 1 --max-slots 8 --minutes 90 --execute
python -m proactive status "$RUN"
# 看完首段并再次确认后，继续同一计划，以下只是一个限时窗口。
python -m proactive run "$RUN" --workers 4 --minutes 180 --execute
```

`--max-slots` 是本次尝试处理的编号上限，含续跑项，不是精确计费上限。`--minutes` 是调度软截止，已发 HTTP、解码和文件写入可能延长退出时间。默认并发 1，逐步调到 4；旧生产最终上限 16，交接版也不允许大于 16，不能把它当作账号保证额度。严禁多进程对同一根目录写入。退出码 0=本批本地记录齐，2=部分完成或待核对，1=命令失败；完成后还要核实清理欠账与哈希。

## 断点和异常

`python -m proactive status "$RUN"` 是本地只读快照。`done` 已有媒体和有效 caption；`resume` 已有远端 ID 或已下载；`pending` 待规划/待提交/限流；`held` 必须先对账，不会被自动重发。`cleanup_pending` 是已完成中的清理欠账，不另加到目标数。没有可处理编号时退出，不空转占 GPU。

| 状态 | 证据和动作 |
|---|---|
| 只有 `request.json` | 继续用同一 prompt，下一次 `run` 正常提交。 |
| 有服务端 ID | 优先轮询原 ID，下载失败也不新 POST；已有 MP4 先比对哈希，再补 caption。 |
| `submitting` / `unknown_submission` | 先检查本地是否有片、归档是否已有记录，再用回执中的追踪号联系网关。不能只因隔了一段时间就重发。 |
| `terminal_error` | 查错误、检查权限和参数。确认旧请求无可恢复结果、允许额外计费后再处理。 |
| `CLEANUP_PENDING` | `verify` 后获授权再 `python -m proactive cleanup "$RUN" --execute`。仅处理本批已验证记录。 |
| 索引滞后 | 运行中每场景每 10 条或退出时刷新；停写后 `python -m proactive reindex "$RUN"`，再 `verify`。 |

人工对账后，只对指定 `held` 编号二选一。`resolve` 备份原回执，只改本地状态，不会立即访问远端。**核对 ID 属于本人的同一请求；错绑 ID 会下载并清理错误的远端文件。**

```bash
# 找到了原视频任务 ID：
python -m proactive resolve "$RUN" S2 new_batch02_0001 --remote-id "$RECOVERED_VIDEO_ID"
# 或已确认旧请求无可恢复任务，本人同意重新计费：
# python -m proactive resolve "$RUN" S2 new_batch02_0001 --confirmed-no-live-job
```

## 验收和交付

```bash
python -m proactive verify "$RUN"
python tools/audit.py "$RUN" --batch batch02 --per-scene 500 --sample 10 --out runs/selected.json
```

`verify` 检查完成数、本地视频 SHA-256、记录字段和索引一致性；重复哈希单独显示，需调查但不自动丢弃。`audit` 读索引，不会重复下载所有片子。生产目录作为内部检查点保留；如需归档到授权共享位置，用新命名空间，复制后在目标端复核哈希和相对路径，再交付索引，绝不覆盖历史目录。对外另做脱敏导出；勿把原始运行目录直接设为网站根目录。
