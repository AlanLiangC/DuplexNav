# DuplexNav 运行架构

[上手](../README.md) · [XVI NavBench 实例](#xvi-navbench-实例) · [部署与端口](operations.md#私有服务) · [运行效率](results/efficiency.md) · [交互实测](results/interactions.md)

**谁能让机器人动起来？** 工作台提交用户意图，模型提供候选，策略进程中的 `Runtime.commit` 决定是否提交。仿真驱动只接受一个受限动作或显式 `STOP`。下一张决策帧携带上一次动作的执行状态，策略据此更新记忆并继续。

[![DuplexNav 架构图。网关将指令交给策略进程，策略读写局内记忆、调用模型并经 XVI 驱动与 G1+ 交换动作和观测。](assets/architecture.svg)](assets/architecture.svg)

上图展示 Home10 链路，端口为默认值。绿色箭头表示请求，蓝色表示响应，紫色虚线表示落盘。浏览器和 CLI 共用运行器。图中包含可选功能，[三组正式对照](results/home10.md)只覆盖各自冻结的策略版本。点目标与商户入口导航使用下方的 [ABotN-Bench 执行链路](#abotn-bench-执行链路)。

## Go2 EDU 实机链路

现场操作见[部署和验收](go2.md)。[Mac 脚本](../deploy/go2/mac.sh)通过两段 SSH 让浏览器和 Orin 共用一个回环网关。Orin 的[采集器](../adapters/go2/agent.py)从 [SDK2](../adapters/go2/sensors.py) 读取相机和运动状态。可选的手柄按键和 Foxy [点云](../adapters/go2/lidar.py)的 36 个扇区距离仅用于网页显示和诊断。每个应答携带任务版本、运行许可和可选的源帧轨迹，采集器在下一次请求中带回处理状态。

[网关](../gateway/go2.py)管理单次配对、当前操作页和任务版本。[实机策略](../adapters/go2/policy.py)用相机帧和指令请求 LightNav，复用 Runtime、局内记忆、视觉提问和停止复核。异步推理与取流分离，前一个建议未确认时保留最新画面，避免积压预测。切换任务或暂停会使旧预测失效。存档和只读连接均无运动发布者。

用 `drive` 启动 Orin 采集器并在网页确认实机任务。[机载控制](../adapters/go2/control.py)核对运动状态、任务版本、源帧和位姿，按当前位姿修正前视点，再调用 `Move(vx, 0.0, vyaw)`。断链、过期和状态异常时撤销输出并请求停止。手柄释放、近处回波和点云缺失均不会触发自动停车。软件停止请求和真实制动效果须分开验证。

## 一条指令怎样变成动作

1. **确定本局输入。** [React 工作台](../web/src/App.tsx)通过 `POST /v1/turns/preview` 预览指令，再用 `POST /v1/runs` 提交 [RunSpec](../contracts/messages.py)。[网关](../gateway/manager.py)管理控制租约，[运行器](../evaluation/runner.py)保存配置、代码快照和任务清单，按分片启动工作进程。CLI 直接进入运行器。
2. **把可见信息交给策略。** [驱动](../adapters/xvi/driver.py)持有 SDK，按任务编号打开场景，通过本地套接字连接[独立策略进程](../adapters/xvi/worker.py)。重置时策略获得任务指令。`model_frame` 只放行观测 ID、步号、仿真时间、RGB、上一动作状态和头部俯仰角。目标区域、地图、真实位姿、深度真值与分数留在策略输入之外。
3. **记录观测，选择目标。** [DuplexPolicy](../adapters/xvi/duplex_policy.py)把进度帧和决策帧送到[局内记忆](../memory/episode.py)。只有决策帧能结算上一动作并建立新边界。首帧到达后，已确认的出发前指令先于首次预测应用。运行中，交互命令经 `commands.jsonl` 进入 [Feed](../runtime/controls.py)。预登记脚本也可按动作数、阶段或观察结果触发。
4. **预测并复核。** [LightNav](../nav/lightnav.py)通过 WebSocket 发送序号、JPEG 与当前指令。策略将局部轨迹[裁成可执行前缀](../nav/xvi_action.py)，默认路径上限为 0.55 m。[监督器](../nav/supervisor.py)按需同步检查停止候选。[后台观察](../brain/observer.py)可以并行做场景理解、回答问题或查找指定物体，结果带证据帧，无权提交运动。
5. **核对执行权。** [Runtime](../runtime/reducer.py)仅在 `RUNNING`、存在活动目标和决策边界、且没有在途动作时签发 `Ticket`。推理结束后，`commit` 在锁内重新比对局次、目标版本、导航会话、源观测、任务 ID 与指令。过期候选记为 `action.discarded`。停止候选可能只推进内部阶段或恢复上一个任务，此时策略可在同一帧再次预测。
6. **执行并闭环。** 驱动将运动交给 G1+，把 SDK 的接受回执发回策略。策略记录 `action.submitted`，在下一个决策边界记录 `action.completed`。显式终止、超时或跌倒都可能结束本局。原任务是否完成以 SDK 的 `metrics.json` 为准。

## XVI NavBench 实例

在 **Home10 #288 · Scene046** 中，[原始英文指令](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/summary.json)要求 G1+ 从浴室走到卧室，找到一条毛巾。

> 离开浴室，经过洗手池和餐桌。在沙发前左转，再右转经过磨砂玻璃门进入卧室。沿着床往窗边走，停在木架上的浅蓝色毛巾旁。

这次[工作台实测](http://127.0.0.1:7861/#n=288&run=20261227-082037-dcdb9f70)使用 `duplex_lab` 交互模式。用户出发前输入「顺便留意一下门边的开关」，收到汇报后又输入「过去看看」。**第一句话增加了观察任务，第二句话才改变机器人下一步往哪里走。** XVI SDK 始终按原来的毛巾任务评分。

### 第一段路怎么走

第 0 步，G1+ 返回[浴室里的第一张鱼眼图像](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00000000.jpg)。调度器保存起点画面，登记观察请求。LightNav 收到这张图和完整英文路线，指令里保留了「沙发前左转」「经过磨砂玻璃门」等先后关系。模型给出相对机身的 10 个预测位姿，每个包含前向位移、左向位移和朝向。

[路径适配器](../nav/xvi_action.py)沿预测折线截取前 0.55 m，保留前三个点并插值得到第四个点。`Runtime.commit` 确认目标和观测仍有效，将这四个点合成一个路径动作交给 G1+。行走中，进度帧持续更新记忆，后台观察器调用 Qwen3.8-27B 查找开关。第 195 步，驱动收到第一段执行完成的回执和新画面，LightNav 据此重新预测第二段路。

```mermaid
flowchart TB
    A["第 0 步 · 同一张首帧"] --> B["导航 · 按原路线走向卧室"]
    A --> C["观察 · 留意门边的开关"]
    B --> D["第 195 步 · 第一段完成，提交第二段"]
    C --> E["第 250 步 · 根据两张图汇报开关"]
    E --> F["第 280 步 · 用户说「过去看看」，保存原任务"]
    D -->|等第二段执行完| G["第 387 步 · 开始为开关选择动作"]
    F -->|切换目标| G
    G --> H["第 2179 步 · 复核开关，恢复毛巾任务"]
    H --> I["再次按原路线导航，靠近毛巾后提交 STOP"]
```

### 途中怎样改道再回来

下表的步号对应仿真画面。`seq` 是这次运行的[事件日志](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/events.jsonl)序号，可以用它区分同一画面上先后发生的多件事。

| 仿真步 | 观测与处理 | 当前导航目标 | `seq` |
|---|---|---|---|
| 250 | 后台视觉对照第 0 步和[第 75 步](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00000075.jpg)的画面，汇报门边有开关。此时第二段路仍在执行。 | 原路线，目标版本 1 | 19–21 |
| 280 | 「过去看看」指向刚才的汇报。调度器将原任务压栈，保存当前阶段和[中断画面](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00000280.jpg)，把开关设为临时目标。 | 开关，版本 2，等待上一动作结束 | 22–26 |
| 387 | 第二段结束时，视觉模型在[新画面](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00000387.jpg)中没找到原来的开关。[回访策略](../nav/revisit.py)通过图像配准估计刚才的位移，请求后退约 0.42 m。 | 开关，版本 2 | 28–36 |
| 1340 | 视觉模型判断开关重新出现。单目估距约 1.71 m，检测到遮挡。目标偏右，回访策略请求右转 35°。 | 开关，版本 2 | 40–48 |
| 2179 | 视觉模型将[当前画面](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00002179.jpg)与第 75 步比对，判断是同一个开关。单目估距约 0.56 m，满足不超过 1.10 m 且无遮挡的回访条件。 | 恢复毛巾任务，版本 3 | 54–65 |

**改道何时生效？** 第 280 步收到指令后，调度器用 **2.12 ms** 确认改道。目标版本一变，旧票据就无法再提交动作。G1+ 已接受的第二段路仍会执行完，距收到指令约 **2.21 s** 时才返回完成回执。此后回访策略才能提交第一个调整动作。

**开关看完后怎么继续？** 第 2179 步，回访策略提出的停止只结束临时任务。调度器从栈中取回原任务，视觉模型对照中断画面和当前画面，判断仍在同一处。LightNav 用原英文指令和当前画面开启新会话，在同一张决策帧上给出继续前往卧室的动作（`seq 66–70`）。

### 看见毛巾后，什么时候停

第 6620 步，LightNav 首次建议在毛巾旁停下。[监督器](../nav/supervisor.py)用当前画面检查目标和前方地面。视觉模型判断目标在近处、前方还有可走的空间，于是策略先提交向前 0.28 m 的短动作。第 7247 步，LightNav 再次建议停止，视觉复核确认[毛巾就在右侧木架上](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/attempts/0001/frames/00007247.jpg)。这次调度器把 `STOP` 交给 SDK，结束整局（`seq 190–208`）。

本局共 **24 次决策，23 个运动动作和 1 次最终停止**。[SDK 评分](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/metrics.json)记录的行程为 13.35 m，第 7211 步进入毛巾目标区域，最终在区域内停下，得 **1/1**。开关回访的匹配和距离属于系统自身的判断，未计入官方得分。这次交互实验单独归档，不计入 Home10 的 400 局正式对照。

看[录像](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/playback.mp4)时，可以对照[逐次决策](../artifacts/runs/duplex_lab/20261227-082037-dcdb9f70/episodes/0288/decisions.jsonl)里的 `frame_step` 和 `policy_s`。例如首帧决策耗时 0.31 s，第 6620 步加上两次同步视觉检查后耗时 6.48 s。录像按仿真时间播放，实际等待要看驱动计时。

## ABotN-Bench 执行链路

```mermaid
flowchart LR
    UI["工作台 ABotN"] --> API["网关 /v1/abotn"]
    API --> RUN["ABotN 运行器"]
    CLI["bench.sh abotn"] --> RUN
    RUN --> SDK["官方 PointGoal / PoiGoal 评测器"]
    SDK -->|执行位姿| GS["3DGS 渲染子进程"]
    GS -->|左、右、前三视图| SDK
    SDK -->|前视 RGB 和相对目标| P["PointPolicy · Runtime"]
    P -->|逐帧更新目标| N["LightNav PointNav"]
    N -->|局部轨迹或停止| P
    P -->|票据校验和动作转换| SDK
    SDK -->|原始结果| CHECK["分集复算与轨迹核验"]
    P -->|事件与决策| CHECK
    CHECK -->|发布后回放| UI
```

[网关](../gateway/abotn.py)和[命令行](../evaluation/abotn.py)使用同一份任务目录与批次格式。每局重置 LightNav 的历史、运行时和日志。官方评测器在运行器进程内加载标注和地图，[渲染器](../adapters/abotn/renderer.py)通过私有管道调用 AL_Walker 环境中的 3DGS 服务，按批次创建和回收。

[策略](../adapters/abotn/policy.py)只把前视 RGB 和相对目标送入模型。地图、世界坐标、参考路径和评分留在评测端。`Runtime.commit` 核验动作票据，将累计的前向、左向位置改写为上游接口实际读取的右向、前向位置，航向仍以余弦与正弦表示。PointBench 每步最多提交两个采样点，POIBench 最多三个。评测器可在较早的采样点判定到达，随后按实际位姿生成下一帧。

最终观测 `observation.terminal` 结算最后一个运动动作，不触发额外推理。完成评分、录像和复算后，工作台按帧显示实际轨迹。批次存入 `runs/abotn`，不经过 Home10 的交互控制或评分渠道。[输入口径与验证结果](results/abotn.md)

## 为什么“收到暂停”与“已经停下”有时相隔几秒

下面以运动中发送「等一下」，等暂停生效后再发「继续」为例。若当前没有在途动作且已有决策帧，调度器可直接进入 `HELD`。

```mermaid
sequenceDiagram
    participant U as 工作台
    participant G as 网关与 Feed
    participant R as Runtime
    participant S as 驱动与 G1+
    Note over R,S: 已提交一个运动动作
    U->>G: 等一下
    G->>R: hold
    R->>R: 保存中断帧，递增目标版本
    R-->>G: command.accepted / HOLD_PENDING
    G-->>U: 已收到，等待当前动作结束
    S-->>R: 上一动作状态与下一张决策帧
    R->>R: action.completed，进入 HELD
    R-->>G: motion.held
    G-->>U: 已暂停
    U->>G: 继续刚才的任务
    G->>R: resume
    R->>R: 恢复目标，重新取得票据并预测
    R->>S: 提交一个新动作
    S-->>R: SDK 接受回执
    R-->>G: action.submitted
    G-->>U: 新动作已提交
```

在 [#288 文字脚本](results/efficiency.md#文字交互)里，调度器用 **6.10 ms** 确认暂停，距收到请求 **2.67 s** 时到达动作边界。这里的暂停阻止后续提交，已发给执行器的动作仍可能继续。用户要求更短的中断距离时，可缩短动作前缀，参见[三种长度的配对实验](results/interactions.md)。

| 操作 | 对当前任务的影响 | 从时间线核对 |
|---|---|---|
| 提问、沿途观察 | 保留当前导航会话，必要时异步调用视觉 | 命令确认后再看回答和证据帧 |
| 追加 | 有活动任务时把新目标排到队尾 | 当前阶段结束后检查活动目标 |
| 暂停、继续 | 保存中断帧，暂停使旧预测失效，继续时可保留会话 | 分别查看 `motion.held` 和后续 `action.submitted` |
| 临时改道、恢复原任务 | 原任务入栈，保留阶段和起点。完成临时目标或明确恢复后出栈 | 检查提交票据中的任务 ID 与目标版本 |
| 更改目标 | 取消未完成任务，清理返回栈、队列和沿途观察 | 检查新目标是否先于下一次动作生效 |

## 输入通道与实验边界

- **文字优先。** [事件通道](../gateway/channel.py)使用 `/v1/runs/{run_id}/events`。命令由[意图规则](../brain/intents.py)解析，按事件 ID 去重。同一运行只有租约持有者可控制，其他浏览器可观察。交互控制端超时后网关请求暂停。视频优先 WebRTC，可回退到 `/frames` 的 JPEG 流。
- **语音可选。** `/audio` 对接 [AmphionLive](../brain/amphion.py) 和 Qwen3-ASR。复核转写后进入相同的命令处理流程。纯文字交互无需启动语音服务。
- **模型按策略选择。** `lightnav` 仅用决策帧。`lightnav_progress` 还把进度帧以空指令补送至 LightNav。默认 `duplex` 增加阶段管理、记忆和 Qwen3.8-27B 视觉复核。`duplex_spatial` 另用 [MoGe-2 单目几何](../nav/spatial.py)和相对重定位。[回访](../nav/revisit.py)要由用户明确发起，匹配旧画面与确认已靠近分别记录，详见[回访条件](operations.md#从汇报回到现场)。

| 入口 | 可用输入 | 如何解读结果 |
|---|---|---|
| `home10_eval` | 固定官方指令与允许观测，不读取交互命令 | 计入对应策略的完整评测 |
| `duplex_lab` | 同一起点，可在出发前改写或途中插话 | 单独核对命令效果与原 SDK 分数，后者仍对应原始指令 |
| `oracle_debug` | [独立诊断程序](../evaluation/oracle.py)可读地图、点选位置 | 仅用于检查数据，排除在模型评测之外 |
| 回放 | 已归档运行的只读视图 | 无运动通道，不创建新评测 |

## 从页面查到原始记录

每次尝试保存在 `artifacts/runs/<模式>/<运行 ID>/episodes/<四位局号>/attempts/<四位尝试号>/`。同一局的多次尝试分开保留，报告使用已发布的尝试。以下文件留在运行主机，Git 中保留[逐局摘要](results/episodes.csv)。

| 想核对的问题 | 优先查看 |
|---|---|
| 谁在何时改变了目标 | `commands.jsonl`（在线命令）、`events.jsonl`、`state.json`。预登记脚本和出发前命令也要查事件 |
| 回答引用了哪张图 | [日志与索引](../memory/journal.py)写出的 `episode.sqlite`、`frames/`，或工作台的[证据面板](../web/src/evidence.tsx) |
| 动作等了多久、有没有被接受 | `decisions.jsonl` 的 `frame_step`、`policy_s`，对照事件中的提交或拒绝及 `action_id` |
| 实际走了多远、最终得几分 | `trajectory.csv`、`metrics.json`、`playback.mp4`，另见[分项报告](results/home10.md) |

仿真步号用于对齐画面与动作，单调时钟用于计算等待，批次时间戳用于计算吞吐。50 Hz 物理步和 10 Hz 录像都不能直接换算成模型每秒决策次数。
