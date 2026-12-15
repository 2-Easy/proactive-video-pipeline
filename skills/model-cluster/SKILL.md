---
name: model-cluster
description: 使用模型算力集群的 mcc CLI 进行团队账号登录、双盘文件与对象传输、镜像入库、开发机与认证连接、自定义任务、资源配额和用量查询。适用于用户要求通过模型算力集群入口执行工作；不用于操作其他集群或绕过账号权限。
---

# 模型算力集群

使用配套 `mcc`，服务地址由用户或管理员提供。先读 `mcc --help`，相关子命令也使用 `--help` 核对。需要安装说明时读客户端包根目录的 README；只使用本人团队账号。

## 账号与授权

`mcc login --server HTTPS入口 --username 团队用户名` 在交互终端提示密码，短期令牌保存到系统钥匙串。让用户自行输入密码；不要把密码、令牌写进聊天、manifest、源码或 shell 历史。自动化环境可由用户的秘密管理器注入 `GXC_SERVER`、`GXC_TOKEN`，不能打印它们。登录不代表授权任意任务或扩大 GPU 额度。

用 `mcc whoami`、`mcc status`、`mcc projects`、`mcc templates`、`mcc options` 确认身份、服务、业务分组及资源。只使用返回的真实 ID。用户已授权的普通重试无需重复询问；目标、数据、资源需求或费用范围发生实质变化时先澄清。

## 文件与任务

- 代码/数据用 `mcc storage upload fast code/train.py ./train.py`；目录用 `mcc storage upload-dir fast code ./code`。上传到个人工作区 `/workspace`；只上传本任务需要的文件，不上传凭据、整个用户目录或无关私有材料。
- 上传中断用 `mcc storage upload-status ID` 查询，按状态用 `mcc storage complete ID` 重试校验或用 `mcc storage abandon ID` 取消。共享目录只读或按授权写入。
- 创建 JSON manifest，包含 `name`、可选 `template_id`、`project_id`（本入口业务分组）、具体 `purpose`、`command`、`environment`。业务分组和用途必填，不杜撰用途。
- 先 `mcc jobs submit --manifest job.json --dry-run` 验证账号、模板、存储挂载和额度参数。此检查不启动任务，也不证明镜像兼容或代码能运行。
- 正式提交使用固定唯一 `--key`（16–80 字符），保存该 key 和响应任务 ID。网络超时或响应不确定时，只能使用相同内容和相同 key 重试；不要新建 key 重复启动。返回配置冲突时先核对。
- 任务和开发机共用 `/workspace`；公共数据在 `/share`。将结果写入 `/workspace` 或 `/share`，否则不会自动持久化。强制取消或超时前应尽快落盘，并明确报告未完成的产物。
- `mcc jobs get ID`、`logs ID`、`wait ID --timeout 3600` 获取状态、日志和监控。等待超时不会取消任务。只有实际终态及日志/成果可作为完成证据；调度成功不等于实验成功。
- 取消仅作用于用户指定任务：`mcc jobs cancel ID`，再读取状态确认。不要影响其他成员任务。

## 用量与审计

`mcc stats` 的 GPU 小时为观测区间估算，不是账单或利用率；缺失监控样本不等于零负载。审计用途、脚本、账号、来源 IP 和客户端标识纳入团队审计。不得帮助伪造这些记录、隐藏用途、转借账号或绕过额度。告警是人工核查线索，不推断违规结论。

`mcc sessions` 查看本人活跃会话；`mcc revoke-session ID` 撤销指定会话；`mcc logout` 注销当前令牌。CLI 等待只在命令进程存活期间运行，不声称存在额外后台监控。

## 自定义镜像与多卡

- `mcc options` 返回可用的镜像版本、单机规格及个人/团队额度。manifest 可增加 `image_id`、`resource_id`，使用真实返回值；省略时沿用模板。1/2/4/8 卡是单机规格，申请多卡不会自动把单进程脚本变成分布式程序。按用户代码需求显式使用 torchrun 等启动器，不擅自提高卡数。
- 用户授权上传的镜像需先在自己的开发环境构建，然后 `docker save -o image.tar 镜像:版本`；支持单个 linux/amd64 Docker/OCI TAR，不支持 Dockerfile、docker export 或多架构索引。不能在算力入口主机运行上传镜像或构建任意 Dockerfile。
- `mcc images upload image.tar --name my-image --tag v1 --project 业务分组ID --purpose 具体用途`，最大 50 GiB，分块大小以服务端通告为准（当前 8 MiB）。失败后用同样参数及 `--resume 上传ID` 续传；校验和或元数据不匹配须停止核查。
- `mcc images get ID` / `mcc images wait ID --timeout 3600` 查询入库状态。上传完成不等于镜像可用；只有 `ready` 后才能把该 ID 填入任务的 `image_id`。失败先读状态，按需 `images retry ID`；不用的未完成上传 `images abandon ID`。等待超时不会取消入库。镜像默认本人及管理员可见。


## 持久卷、开发机与原版任务配置

先 `mcc storage volumes` 查看存储，`mcc storage ls fast` / `capacity` 浏览个人工作区。
`mcc storage upload fast code/train.py ./train.py` 上传文件；目录用 `mcc storage upload-dir fast my-project ./my-project`。
下载为 `mcc storage download capacity results/out.json ./out.json`。个人工作区挂载到任务和开发机的 `/workspace`（`team-gateway/tasks/<成员ID>/workspace`），可选 fast/capacity；公共数据在 `/share`（当前读写）。上传不覆盖同名文件，先重命名或使用新目录。

模板可省略，改用 `queue_id`、`image_id`、`resource_id` 或 `roles`。角色列表每项为 `name`、`resource_id`、`replicas`；`framework` 可用 custom/pytorch/tensorflow/mpi/ray。GPU 合计所有角色与副本。挂载 `mounts` 每项包含 `volume`（fast/capacity）、`path`、`container_path`、`access`（rw/ro），共享增加返回的 `grant_id`。空列表表示不挂载；省略时挂载个人工作区和公共数据（全部 rw）。`/workspace` 的 `volume` 决定个人工作区用高速还是容量卷，并作为 HOME 和默认启动目录。

高级字段：`max_runtime`、`rdma`、`auto_retries`（0–3）、`preflight_command`（argv 数组）、`preflight_timeout`、`hang_timeout`、`hang_grace`。自动重试也消耗额度与运行预算，只有用户接受重试预算后才设置。不要自行扩大时限或卡数。

开发机与任务共用额度。`machines get/list/start/stop/restart/rootfs/auto-shutdown` 负责状态和生命周期。删除须 `--confirm-name` 精确名称，会清空系统盘；不要把停止与删除混淆。

`mcc machines exec ID --command "pwd" --timeout 60` 执行短命令；命令只在该开发机运行，会记录脚本。批量实验优先任务接口。
`machines ports ID` 返回已登记应用端口，`machines tunnel ID --port 8080 --local-port 8080` 建立仅绑定127.0.0.1的认证隧道。最多同时两个连接；关闭CLI关闭隧道，不代表停止应用。

对象存储：`mcc objects buckets/list`、`objects upload file --bucket ID`、`objects download ID local-path`；上传支持 --name、--resume，独立版本，不会自动同步项目卷。下载验证SHA256。

启用 MFA 后用 `mcc login ... --mfa`，验证码或恢复码由用户交互输入。不得替用户启用、停用或重置身份凭据。

大于 32 MiB 的持久卷文件上传在 complete 后可能返回 verifying。用 `mcc storage upload-status 上传编号` 查询，ready 后才可提交依赖它的任务；状态退回 uploading 时用 `mcc storage complete 上传编号` 重试校验。
归档日志支持 `mcc jobs logs ID --source archive --keyword 关键词`，下一页使用返回的 next_cursor 作为 `--cursor`，保持同一实例。

使用 `mcc resource-limits` 核对 CPU/内存/月卡时。目录共享默认 ro；只有用户明确要求协作写入时才用 `mcc storage share ... --access rw`。共享写操作均需 `--share`，不得通过路径构造访问未授权子树。

`mcc whoami` 返回数字 member_id 和个人工作区；`storage ls fast` 即个人工作区，容器内挂载为 `/workspace`。公共数据使用固定授权编号 `shared-root`（当前读写）；任务和开发机共用 `team-gateway/tasks/<成员ID>/workspace`。
