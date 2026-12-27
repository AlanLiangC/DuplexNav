# DuplexNav | 全双工具身导航系统 Code Plan

**工程设计与实施记录 · 2026-12-27 · 已运行 Home10 与浏览器闭环**

配套阅读[研究动机](motivation.md)、[运行说明](../operations.md)、[实测与局限](../results/README.md)和[本机产物索引](../../artifacts/README.md)。第 5 节保留上游安装参考。当前仓库采用独立虚拟环境、固定版本和项目内缓存，实际复现请按运行说明操作。

### 根据接入结果做的调整

- 官方策略工厂和交互 driver 共用同一份决策逻辑。driver 处理 SDK 进度帧、租约、物理步、视频与原始评分。每个实验冻结代码和配置，批跑可查到每条任务及未评分原因。
- AmphionLive 负责流式语音与确认播报。原生转写探针出现漏停，故用 Qwen3-ASR 对语音段复核，再走与文字相同的意图规则。控制权归调度器，播报取自确认过的回执。没有接入任意工具执行。跟随、Go2 实机和跨 episode 物理连续导航不在本轮实测内。
- 同一局保存起点、暂停与阶段证据。新增可选的 `duplex_spatial`，使用 RGB、单目深度、视觉里程计及多帧重定位，详细实验另列。真值位姿只供离线误差分析。浏览器中回放沿用原运行 ID，打开只读视图。
- WebRTC 提供单向视频。SSH 转发无法协商媒体时，自动经同一端口用 WebSocket 发送 JPEG。麦克风和助手音频走独立的双向 WebSocket，控制通道单独保留。录屏和合成麦克风已实测，物理声场需在使用者设备验证。

## 1. 最终交付要求

> 最终我需要系统在 [XVI NavBench](https://xvinavbench.xvirobotics.com/) 中 Local Deployment 开放的数据中进行测试。给我一个 Web，方便我在线测试。

据此将以下两项列为项目完成的必要条件。

1. **基准闭环**。在 [Local Deployment](https://xvinavbench.xvirobotics.com/develop/) 开放的 XVI-Home10 中，使用官方 G1+ 仿真执行器和本地评分器，运行完整系统及基线。交付 400 条任务的执行清单、原始结果、失败原因、可回放轨迹与分组报告。未执行和未评分必须显式标记。
2. **在线测试**。开发浏览器中的 Web 测试台。用户能连接自己的 GPU 服务器，选场景和任务，启动真实推理，观看第一视角及执行状态，边走边说话、插入任务、修改目标、暂停、恢复与终止，事后回放事件。登录后的浏览器可在另一台电脑使用，无需在浏览器电脑上装 Isaac Sim。正式基准、交互实验和真值辅助调试分别运行。

目标系统采用一个交互大脑、一个导航器、一套共享记忆和一个确定性调度器。首个完整发行版应同时包含全双工语音、主动认知、跨任务记忆、异常恢复及上述两项验收。下面的迭代顺序用于定位故障，各阶段不能替代最终验收。

## 2. 先固定上游边界

| 组件 | 选择 | 本项目需要实现 |
|---|---|---|
| 交互大脑 | [AmphionLive](https://github.com/AmphionTeam/AmphionLive) 1.0-9B、配套 Talker 和流式 ASR | 中文打断测试、工具委托、事件回传、音频缓冲撤销 |
| 导航器 | [LightNav-0.5](https://github.com/lightorigins/LightNav-0.5) 4B，vlnce 服务 | Session 生命周期、观测抽样、轨迹适配、停止验证 |
| 视觉工具 | [Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B) | 关键帧选择、视觉问答、证据引用、条件监测 |
| 评测 | [xvinavbench](https://github.com/xvirobotics/xvinavbench) 客户端及服务端 0.1.1 | BasePolicy、只读遥测、批次调度和原始产物归档 |
| 数据 | [xvinavbench_home10](https://huggingface.co/datasets/xvirobotics/xvinavbench_home10) | 校验、任务索引、只读调试资源、版本锁定 |
| 执行器 | Isaac Sim 5.1、Isaac Lab 2.3.2、G1+ | 适配器仅提交允许的动作，Go2 使用独立后端 |
| Web | React + TypeScript、FastAPI、WebSocket、WebRTC | 会话、权限、实时媒体、控制回执、报告回放 |
| 存储 | SQLite WAL、JSONL、文件系统 | 统一时间线、局内记忆、模型版本与产物索引 |

公共模型不要求重新训练。下载时记录仓库 commit、权重 revision、镜像摘要、依赖锁和配置散列。复核 LightNav 自定义许可、XVI 数据与代码的 Apache-2.0 + NO CLAUDE 条款，以及 NVIDIA 运行环境许可。不要在公共镜像或前端仓库包含数据包、密钥和权重。全双工语音参考 [AmphionLive 具身示例](https://github.com/AmphionTeam/AmphionLive/tree/main/examples/embodied_fast_rua)，只复用其委托和回执机制，不要求安装 Fast-RUA、LIBERO 或机械臂控制栈。

## 3. 运行模式与数据隔离

| 模式 | 输入 | 运动控制 | 输出 |
|---|---|---|---|
| `home10_eval` | SDK 任务指令和允许观测 | 仅策略进程，可中止整次运行 | 本地官方评分器原始结果 |
| `duplex_lab` | 同一任务起点，加用户音频、文字或定时干预 | 任务管理器在合法动作边界更新 | 独立交互指标及回放 |
| `oracle_debug` | 公开起点、目标区域、占据图 | 可选网格检查、手动点选 | 数据诊断记录，不计模型分数 |
| `replay` | 已归档运行目录 | 只读，无执行通道 | 同步视频、动作与事件复盘 |

评测 worker 可读取仿真资产，策略进程仅通过经过白名单过滤的观测接口通信。Web 控制面不得把专家路径、终点、地图、目标标注、阶段答案、分数或下一步参考动作注入策略。独立运行目录和数据库命名空间按 mode/run_id/episode_id/attempt_id 划分。自动测试加入伪造隐藏字段，验证模型请求中不会出现该字段。已启动的基准运行不允许切换到交互模式，需新建实验。

Home10 以 G1+ 为主。产品架构预留 Go2、城市环境、跟随与室外导航，但不将这些额外能力计入 Home10 覆盖率。同一环境内多目标连续执行可以测试。跨 episode 无重置场景需另行验证模拟器支持，不能把若干 reset 后的样本拼接成连续物理实验。

## 4. 仓库与进程设计

单仓库维护契约与运行逻辑。模型服务使用独立环境。

| 路径 | 核心职责 | 主要测试 |
|---|---|---|
| `contracts/` | Pydantic 事件定义、动作与协议版本、生成 TS 类型 | 字段缺失、单位、旧版本拒绝 |
| `runtime/reducer.py` | 单写者事件循环、任务图、优先级、幂等 | 重复提交、乱序、抢占 |
| `runtime/controls.py`、`runtime/reducer.py` | 控制输入、导航会话与过期检查 | 切目标、迟到回复、断线 |
| `brain/amphion.py` | 音频、工具委托、文本事件、进度回注 | 附和、插话、话说一半 |
| `brain/observer.py` | 场景变化、无进展触发、证据验证 | 冷却、过期事件、重复报告 |
| `nav/lightnav.py` | WebSocket、帧缓冲、轨迹解码 | 重连、时间间隔、错误码 |
| `nav/xvi_action.py` | 位姿序列转 B.path 或原语 | 坐标轴、弧长、纯转、倒退 |
| `memory/` | 实例、关键帧、路线、历史、锚点与检索 | 跨局隔离、重复实例、回溯 |
| `nav/spatial.py`、`nav/relocalization.py` | 单目空间推断与相对重定位 | 几何异常、回环证据、局部路径 |
| `adapters/xvi/duplex_policy.py`、`adapters/xvi/driver.py` | 官方 BasePolicy 工厂与交互驱动 | 首帧、动作结束、STOP |
| `adapters/go2/` | 独立速度门控和 ROS 2 发布适配器 | 离线断连、轨迹时效、独立停车 |
| `gateway/` | 身份验证、运行队列、控制 WebSocket、媒体服务 | 抢占权限、慢客户端 |
| `web/` | 在线控制台、实验对比、时间线回放 | 双浏览器、网络中断、移动端 |
| `evaluation/` | 批量任务、干预脚本、配对分析、失败分类 | 分母核对、重复局、异常重试 |
| `tests/fixtures/` | 合成 SDK 消息和故障脚本 | 无需模型的 CI |

```mermaid
flowchart TB
  W["Web 测试台"] <-->|音频与事件| G["Gateway"]
  G <-->|用户流| B["AmphionLive"]
  B <-->|委托与回执| R["Runtime"]
  R <--> M["任务与证据记忆"]
  M <--> V["视觉工具"]
  R --> N["LightNav"]
  N --> A["动作适配器"]
  A --> X["XVI Local Server"]
  X -->|可用观测| N
  X -->|进度及状态| R
  X -->|只读媒体| G
```

部署建议先隔离仿真渲染、导航推理、语音交互和按需视觉四类负载。记录空闲显存、峰值、冷启动、单请求和四服务并发 P50/P95。根据实测决定是否共卡。只有视觉问答允许主动降频或降低分辨率，不得静默把 LightNav 换成随机策略。模型和仿真依赖分别锁定，避免 Isaac Python 与模型 CUDA 包互相覆盖。

## 5. 安装与数据验证计划

### 5.1 上游命令：准备官方基准

在 Linux x86_64 GPU 主机上配置兼容驱动、Conda、Isaac Sim 5.1 和 Isaac Lab 2.3.2。先确认 headless 场景可以渲染。以下命令参照 [官方部署文档](https://xvinavbench.xvirobotics.com/docs/?section=start)，路径按机器调整。

```bash
git clone https://github.com/xvirobotics/xvinavbench.git
cd xvinavbench
git rev-parse HEAD
bash install.sh
conda activate xvinavbench
export XVI_REPO="$PWD"
export XVI_HOME="$PWD/XVI-Home10"
export ISAAC_SIM_PATH=/isaac-sim
export ISAACLAB_PATH=/workspace/isaaclab
hf download xvirobotics/xvinavbench_home10 --repo-type dataset \
  --exclude "media/*" --local-dir "$XVI_HOME"
(cd "$XVI_HOME" && sha256sum -c SHA256SUMS)
```

三个核心归档合计约 1.93 GiB，不含可选预览媒体。预留解压、渲染缓存、录像与模型空间。使用者阅读并接受 NVIDIA 条款后，按官方说明配置 `ACCEPT_EULA=Y`。安装程序不得代用户同意条款。

```bash
xvinavbench-server --home "$XVI_HOME" doctor
xvinavbench-server --home "$XVI_HOME" list --csv tasks.csv
xvinavbench-server --home "$XVI_HOME" run \
  --policy ./policy.py:create --limit 10 --out ./runs/random10
```

RandomPolicy 只负责检查模拟器、策略往返、录像与报告链路。失败时先保存 doctor 输出、驱动版本和第一条完整异常。不要把随机动作成绩作为模型基线。

### 5.2 数据契约

| 文件 | 读取内容 | 可见范围 |
|---|---|---|
| `release.json`、`SHA256SUMS` | 六类计数、场景清单、文件版本 | 安装器、实验索引 |
| `home10_annotations_data.zip` | 任务、起点预览、几何标注 | 离线检查器、调试界面 |
| `home10_development_assets.zip` | 每场景 render.usdz、collision.usda、collision.npz、occ.npz | 仿真端及隔离调试端 |
| `home10_runtime_assets.tar.gz` | 运行时资源和正式本地任务顺序 | 官方本地服务 |

读取 `dataset/releases/home10/episodes.jsonl` 建立调试索引，核对 runtime 中的顶层 episodes.jsonl 和 SDK list。保存一基序号、发布记录 id、原始 episode_id、SDK 实际 ID 和 scene 映射，禁止把它们当作同一字段。每条匹配指令和版本，差异停止批跑。当前发布快照的六类分组可按 `instruction_family` 优先、`task_type` 回退，`route_guided` 归入 `instruction_following`。仅按 task_type 会压缩成三组。断言结果为 234、53、53、24、5、31，分别对应单目标、多目标、指令跟随、回溯、需求驱动、全区域。

标注中 359 条预览匹配当前起点，29 条存在历史预览但位姿不匹配，12 条无预览。UI 必须区分静态图与实时画面。调试地图通过各自 origin、spacing 和 shape 在世界 XY 下对齐，行优先，绘制时翻转 Y。0.10 m 标注格与 0.05 m 占据格不可直接复用索引。目标物体标记点不能作为到达区域，评分交给官方运行时。

### 5.3 上游命令：独立启动导航器

另开 Python 3.11 环境，按 [LightNav 仓库](https://github.com/lightorigins/LightNav-0.5) 的依赖矩阵确认 CUDA 与 vLLM。不要混装独立插件路线和仓库默认 vLLM extra。

```bash
git clone https://github.com/lightorigins/LightNav-0.5.git
cd LightNav-0.5
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[vllm,video]"
hf download LightOriginsHQ/LightNav-0.5 --local-dir checkpoints/LightNav-0.5
PORT=8050 lightnav-serve --task vlnce --model_path checkpoints/LightNav-0.5
```

检查配置、processor、eval_config.json 和 action_tokenizer 目录，使用 [官方协议](https://github.com/lightorigins/LightNav-0.5/blob/main/docs/PROTOCOL.md) 的握手样例验证单帧。确认 checkpoint 支持鱼眼输入；若失败，用标定参数离线验证去畸变方案后单独登记为新实验。跟踪服务仅用于独立扩展任务。

### 5.4 全双工语音与视觉

依 [AmphionLive 仓库](https://github.com/AmphionTeam/AmphionLive) 的 Native Server 路线部署 9B、配套 Talker 和流式识别。先运行上游具身桥单元测试，验证 delegation 模式、部分转写、任务回执、进度和结果注入。将机械臂操作替换为本项目受限工具。中文测例至少含“先别停”“停一下”“嗯继续”“不是，回去”和长句中途改口。单独测音频回授、远场噪声和用户插话，避免把助手自己的话再次当成命令。

视觉服务只接受允许的关键帧及查询。返回 answer、evidence_frame_ids、uncertainty 和 observed_at。工具超时返回未知，不能阻塞下一次导航。部署完成后进行连续 30 分钟压力测试，记录排队长度、显存、音频丢帧与指令响应分位数。

## 6. 实现闭环的关键代码约定

### 6.1 两条时钟、三个版本

区分单调墙钟、仿真 timestamp_s 和物理 step_id。音频到控制延迟用单调墙钟，任务进展用仿真时钟。跨主机先测时钟偏差，无法同步时仅计算同一进程的耗时。

每个候选动作附带 episode_epoch、goal_version 和 session_id。任何一项失效，或 source_observation_id 与当前决策帧不符，都不可提交。普通问答只改变 dialogue_revision，避免因人说话而重置导航。用 event_id 去重，重复消息原样返回首次处理的回执。

```json
{
  "protocol": "duplex.v1",
  "seq": 42,
  "event_id": "evt-042",
  "run_id": "lab-007",
  "episode_epoch": 4,
  "goal_version": 3,
  "session_id": "nav-19",
  "source_observation_id": "obs-example",
  "kind": "task.replace",
  "payload": {"instruction": "Go back to the entrance."},
  "sim_time_s": 18.4,
  "step_id": 920,
  "wall_time_ms": 1798336800123,
  "wall_monotonic_ns": 83929183002
}
```

以上是内部协议。外部模型只接收上游支持的字段。单写者在提交动作的同一临界区内完成版本比较与发出请求，避免检查通过后目标又被改写。GPU 推理不得持有这把锁。

### 6.2 观测、策略与轨迹

依据 [XVI 观测和动作说明](https://xvinavbench.xvirobotics.com/docs/?section=api) 实现以下流程。

1. 继承上游 BasePolicy。`reset(task)` 调用父类，读原始 instruction，创建新 epoch，关闭前一连接，清理局内证据。导出零参数 `create()` 工厂。项目策略文件命名为 `duplex_policy.py`，避免与上游 policy.py 同名。
2. `act(obs)` 使用 decode_rgb_bytes 解码 SDK JPEG。保留 observation_id、step_id、head.pitch_deg 和可用时间戳。头部相机为 640×480、OpenCV 鱼眼、标称视场 110°×80°、初始下倾 25°。不假设存在深度、绝对位姿或完整地图。
3. 每个 WebSocket 连接对应一个导航会话。发送 login，检查 rc、task、waypoint_dt_s。reset 指定相机，机体参数须满足 checkpoint 支持范围；不能照搬 Go2 半径和速度。若用模型默认参数，写入报告。
4. `next` 携带 seq、base64 JPEG 和完整 instruction。检查 rc、seq、stop、actions.actions。VLN 中指令保持稳定。改目标发起新 Session。仅在拥有合法相对位姿时才使用逐帧更新坐标的 PointNav。
5. 先跑决策帧版本。若 SDK 获取 progress 帧，单独实现帧订阅，用空指令 next 仅缓存进度帧，决策帧恰好送一次带指令请求。按模型 dt 与仿真时间抽样，记录缺帧，禁止将决策帧直接宣称为 10 Hz。验证上游 BasePolicy 是否真正暴露进度帧，必要时使用 SDK 的 next_frames 接口另建本地 driver。
6. LightNav 每行是相对于源帧的累积 [x,y,yaw]，单位米和弧度。XVI 的 source_base_yaw 同样前正、左正、逆时针正。用相邻点的差计算弧长，不重复累加坐标。丢弃非有限值，插值截取前 0.55 m 作为起始配置，比较 0.25 和 0.90 m。限制在 1–256 点、单段不超 1 m。
7. 平动返回 `B.path(points, reverse=...)`，正反切换处截断。原地转向用 `B.turn`，非零 5° 倍数，范围 ±90°。大转向默认先转后重新观察。头部俯仰是绝对角度，限制在 −36° 至 +25°。多点路径不放进动作组。转向角插值需处理 ±π 跨越。
8. 检查模型 stop 是阶段候选还是全局终止。多目标中上游 stop 只表示当前会话意图，不能访问隐藏阶段真值。依据指令解析、图像证据及已确认阶段选择下一段或结束。首个纯 LightNav 基线直接透传模型 stop，供消融。禁止用任意空轨迹替代 STOP。

```python
# 设计伪代码，调用方负责将结果交给官方 SDK
def decide(obs, snapshot):
    ticket = runtime.ticket(snapshot, obs["observation_id"])
    proposal = navigator.predict(obs, ticket)
    if not runtime.is_current(ticket):
        return retry_at_valid_boundary(obs)
    if proposal.stop:
        return supervisor.verify_stage_or_finish(obs, ticket)
    action = adapter.fit_prefix(proposal.waypoints, arc_limit_m=0.55)
    return runtime.commit_if_current(ticket, action)
```

执行器未提供动作中途抢占时，暂停先进入 HOLD_PENDING，抵达决策边界后才标记 HELD。若 SDK 没有合法等待动作，交互 driver 在可控期限内等待并明确显示倒计时；超过期限结束该交互实验并记录原因。不得用 STOP 表示可恢复的暂停，也不要反复发送零动作消耗预算。原始评测禁用人工暂停。每次推理的官方 300 秒超时不能当作正常等待窗口。

### 6.3 意图与阶段管理

| 事件 | 状态变化 | 导航会话处理 |
|---|---|---|
| QUERY / ACK | 对话更新，附上证据 | 保留 |
| MONITOR | 新增后台谓词和有效期 | 保留 |
| APPEND | 放入依赖队列 | 保留 |
| HOLD | 撤销未来提交，保存恢复锚点 | 短暂停留可保留 |
| INTERRUPT | 当前任务入挂起栈，创建临时任务 | 切换并更新版本 |
| REPLACE | 撤销旧目标和依赖 | 新建 |
| RESUME | 比较地点、已完成阶段和缺失证据 | 原地续用或重建 |
| CANCEL / END | 取消任务或结束整局，分别确认 | 清除相应范围 |

有歧义的“等一下”先请求暂停，再澄清。交互工具限制为 navigate、follow、observe、recall、monitor、control、status。模型不得执行任意 shell 命令。已接收、已提交、执行完成是三个回执，语音播报使用最近确认状态。用户插话时丢弃未播放音频，保留真实已播放文本，不能把未说完的内容当作用户已听到的信息。

### 6.4 主动认知与记忆

每次观测更新环形缓冲区，依据视角变化、图像相似度、任务边界和用户指代选取关键帧。数据表至少包含 observations、entities、route_edges、tasks、events、actions 和 attempts。每个实体保存 first_seen、last_seen、confidence、evidence_ids、可选位姿及其来源。保留原点、阶段完成点和中断点三个不同引用。

先筛选触发，再请求视觉推理。每种事件使用去重键、冷却时间和有效期。同一时刻最多一个主动视觉请求在途，旧请求在返回时校验版本。后台观察节点只允许记录和汇报，不得自行改变运动目标。比较事件驱动、定期抽样和二者结合三种策略。没有证据时允许回答“不确定”。

## 7. Web 在线测试台开发任务

### 7.1 页面与交互

| 页面区域 | 必须实现的行为 |
|---|---|
| 场景与任务浏览 | 场景、六类任务、关键词、ID、上一条和下一条。显示原始英文与可选中文翻译，翻译不覆盖评测输入 |
| 实时观测 | 第一视角、帧序号、仿真时间、最近决策帧、预测局部轨迹。无实时信号时显示最后帧时间和断连提示 |
| BEV | 清晰区分估计轨迹、模型预测与调试真值。没有可靠位姿时退化为机器人局部坐标图 |
| 全双工对话 | 麦克风开关、回声消除、部分和最终转写、助手语音、文字插话。允许对方播放期间持续采集 |
| 任务图 | 正在执行、已暂停、后续、后台监测。显示 goal_version、Session、恢复锚点与最近回执 |
| 控制区 | 开始、请求暂停、恢复、替换、追加、取消、结束本局。停止播放语音与停止运动分开 |
| 时间线 | 查看语音开始、意图确认、轨迹推理、提交、执行完成和丢弃原因，按事件跳转录像 |
| 实验结果 | 显示已跑、未跑、未评分、重试与失败。导出原始报告、事件 JSONL、CSV 和可用视频 |

网页能在同一任务上新建无干预对照与有干预试验。每条结果显示模式、数据版本、模型服务、自定义参数与运行 ID。若服务未连接，必须禁用真实运行按钮并显示失败组件，不得自动回退到网格动画。

### 7.2 前后端契约

| 方法与路由 | 语义 |
|---|---|
| `POST /v1/login`、`POST /v1/logout` | 创建与撤销本机访问会话 |
| `GET /v1/health` | 返回 SDK、GPU、模型就绪状态及协议版本 |
| `GET /v1/episodes?scene=Scene046&family=backtracking` | 查询可选任务，默认不返回目标标签 |
| `GET /v1/episodes/{n}/preview` | 明确标记来源的起点预览 |
| `GET /v1/runs`、`GET /v1/comparisons` | 历史记录和配对结果 |
| `POST /v1/turns/preview` | 预览出发前的文字意图与阶段。确认前不创建实验、不发出动作 |
| `POST /v1/runs` | 接收 mode、episode_ids、policy_profile、seed、request_id，返回 202 和 run_id |
| `GET /v1/runs/{id}` | 当前进度、有效动作、最新回执与失败原因 |
| `GET /v1/runs/{id}/results`、`GET /v1/runs/{id}/frame` | 结果与指定证据帧 |
| `WS /v1/runs/{id}/events` | 双向文本控制与有序状态事件，支持 last_event_seq 重连 |
| `POST /v1/runs/{id}/media`、`WS /v1/runs/{id}/frames` | 协商 WebRTC 视频和 JPEG 备用通道，支持只读观察者 |
| `WS /v1/runs/{id}/audio` | 租约持有者的双向 PCM 和音频回执 |
| `POST /v1/runs/{id}/abort` | 终止实验进程，标为中止，与模型 STOP 分离 |
| `GET /v1/runs/{id}/artifacts` | 只读枚举此运行可下载的报告、视频和日志 |
| `GET /v1/runs/{id}/files/{file}` | 白名单内的文件下载与视频分段读取 |
| `GET /v1/runs/{id}/grid` | 仅在真值调试模式开放 |

后端仅允许预注册策略 profile，参数使用强类型白名单。命令参数以数组传入进程，不拼接用户文本。每次运行分配唯一控制租约，其余浏览器只读。异地访问使用 HTTPS、WSS、身份验证与短期媒体授权，禁止把推理端口直接暴露公网。默认不保存麦克风原始音频。浏览器断开时，交互实验按租约失效策略请求暂停，独立批跑继续执行。慢客户端只丢旧视频帧，保留控制回执和终止事件。

### 7.3 第一组 Web 验收脚本

1. 在 #001 启动基线。检查 SDK 真实帧、原始指令和动作序列。进程结束可查看 summary 与逐局视频。
2. 新建 #235 交互实验，问“现在要去哪儿”。目标版本不变。再说“完成后回到起点”，只追加节点。观察大脑回答期间是否继续产生导航决策。
3. 运行 #288，在路口前插入“等一下”，显示待暂停、已到边界、已暂停三种事件，再恢复。核实原路线不会从第一句重新计数。
4. 运行 #341，在去程临时改道，再恢复原任务。检查返程终点仍是最早锚点。使用录制事件重放相同插话，比较基线。
5. 运行 #365，检查视觉工具能引用可见证据并定位符合需求的清洁用品。#370 验证同一实例不会重复计数。
6. 关闭导航服务、制造迟到响应、断开浏览器再连接。确认新目标不会收到旧轨迹，界面不虚报任务完成，日志可复盘。

## 8. 最终评测与验收

### 8.1 运行顺序

1. 数据校验、doctor 和官方随机策略 10 局。保存基准版本和环境报告。
2. LightNav 直连，检查坐标、方向、停止和预算。下列示例从本项目根目录执行，先确认 `bash scripts/stack.sh status` 的服务状态。
3. 相同策略按固定种子运行 Home10 全量，保存每个尝试的状态。比较决策帧与增加进度帧缓存两个版本。
4. 完整无人工干预模式加入任务监督、记忆、视觉工具和主动认知，保持评测输入集相同。单列新增推理成本。
5. 在独立模式运行文本干预、录音干预和实时麦克风三轮。对每个干预使用相同 episode 的无干预轨迹作对照。开放目标修改后不再将原任务分数作为唯一成功定义。

```bash
# 官方工厂直连和本地分片运行，输出目录需唯一
bash scripts/official.sh --policy "$PWD/adapters/xvi/duplex_policy.py:create" \
  --episode 341 --out "$PWD/artifacts/verification/direct-341-$(date +%s)"
bash scripts/bench.sh run --profile lightnav --episodes 1,235,288,341,365,370 --gpus 0
bash scripts/bench.sh run --profile duplex --episodes 1-400 --gpus 0
```

### 8.2 评分规则与报告

以 [官方协议](https://xvinavbench.xvirobotics.com/docs/?section=protocol) 和固定版本本地评分器为准。多阶段按规定次序访问，最终一份得分依赖完整访问与合法 STOP。全区域任务覆盖所有要求的实体后，可在任一要求区域 STOP。不要按终点欧氏距离自制成功判据。若运行包中的任务支持标志与页面不同，先核对实际评分器结果，任何未评分条目单列。

在 0.3 m 半径内基础停滞预算为 10 次决策，每新覆盖 30° 身体朝向增加一次，最多 22 次。纯头部动作另计上限 10。总物理控制步上限 250,000。超时后从起点重试的尝试保留在清单中，不挑选最佳成绩。

输出 `summary.json`、`results.csv`、`report.html`、逐局 metrics、summary 及可用视频。项目追加 `manifest.json`、`events.jsonl`、`timing.csv`、`failures.csv`。每条失败记录包含场景、任务、版本、最后成功阶段、终止原因与录像时间戳。分别报告微平均、按六类宏平均、各场景表现、有效样本数与失败重试次数。交互指标独立报告误停、漏停、旧轨迹提交、恢复成功、无证据回答、插话至生效延迟，以及问答对运动的影响。

### 8.3 交付检查表

- [ ] 异机净装。已在本机隔离目录重建 Python 环境、独立安装前端并实跑 G1+。复用了驱动、已校验的二进制文件、权重与缓存，尚未换物理主机净装。
- [x] 六类 400 条均有唯一任务记录，尝试、完成、重试、未运行和未评分可追溯。
- [x] 独立浏览器会话可连接 GPU 服务、旁观、重连、运行真实推理和下载结果。
- [x] 浏览器虚拟麦克风与音频输出并行，可在播报中插话，界面区分已收到与已生效。
- [ ] 异机真实麦克风和扬声器的声学回授、远场和网络路径联测。
- [x] 运行中支持单任务、连续任务、指令跟随、临时改道、恢复、后台监测与主动汇报。任务结果按实际评分归档。
- [x] 注入迟到回复、重复命令及跨局回调，检查失效票据和残余运动。
- [x] 基准策略输入经过白名单校验。交互、网格诊断与真实评分在界面、存储和导出中均可辨识。
- [x] Web 源码、服务配置、GPU 实测报告、失败案例、复现脚本和运行产物索引。

程序回归、识别率、回执送达、动作执行和原任务完成分别核验。复现命令和运行边界见[部署与验证](../operations.md)。

