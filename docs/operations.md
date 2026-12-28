# 部署与复现

**Go2 EDU 用户**请先看[现场部署与验收](go2.md)。已有镜像可直接执行 `bash scripts/go2.sh status`，通过 `bash scripts/go2.sh clone root@localhost:2223` 生成 Mac 端的克隆命令。请按实际 SSH 地址和端口替换示例。Mac 和镜像共用同一仓库，Orin 只需接收采集器。只读联调使用网关、导航及可选的视觉服务，不需要启动 Isaac Sim 或语音服务。

命令从项目根目录执行，示例按 Bash 编写。已有工作空间只需[打开工作台](../README.md#打开这台服务器的工作台)。重新部署使用新的 `DUPLEX_LOCAL`，无需改系统 Python 或全局缓存。

[架构图与控制时序](architecture.md) · [运行效率与显存采样](results/efficiency.md) · [离线重算运行效率](#离线重算运行效率)

## 环境和授权

实测环境为 Linux x86_64、驱动 595.71.05、8 张 L40S，每张 46,068 MiB。机器提供 `git`、`curl`、`tar`、`unzip`、`tmux`、`nvidia-smi`、Vulkan 驱动、`uv` 0.13.0、Node 26.13.1 和 npm 11.20.0。保留共享 GPU 和磁盘余量。启动时模型按配置选择物理 GPU，编号见后表。缺少设备时可以只启动所需组件。

- 依据 [NVIDIA Isaac Sim 安装与许可说明](https://docs.isaacsim.omniverse.nvidia.com/5.1.0/installation/install_python.html#running-isaac-sim) 自行核对授权。本工作空间使用者已明确授权本项目，标志保存在权限 600 的 `.local/license.env`。新部署应由使用者自行确认并设置 `ACCEPT_EULA=Y` 和 `OMNI_KIT_ACCEPT_EULA=YES`，也可放入仅本人可读的本地文件并在每行前加 `export`。脚本不会替新用户接受条款。
- 代码和模型以 [XVI NavBench](https://github.com/xvirobotics/xvinavbench)、[Home10](https://huggingface.co/datasets/xvirobotics/xvinavbench_home10)、[LightNav](https://github.com/lightorigins/LightNav-0.5)、[AmphionLive](https://github.com/AmphionTeam/AmphionLive)、[Qwen3.8-27B](https://huggingface.co/Qwen/Qwen3.8-27B)、[Qwen3-ASR](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) 各自的许可为准。空间实验依赖 [MoGe](https://github.com/microsoft/MoGe) 和 [MoGe-2 权重](https://huggingface.co/Ruicheng/moge-2-vitl-normal)，该权重标注 CC BY-NC-SA 4.0。本项目用于研究。请分别查看代码和权重的使用条件。
- 所有部署路径建议使用绝对路径。`scripts/env.sh` 将 Python、uv、pip、HF、torch、triton、CUDA、npm、Playwright 和临时文件指向项目。仿真及模型进程另设局部 HOME。vLLM 的进程通信使用 `/dev/shm`。默认复用只读公共目录 `/inspire/hdd/global_public/public_models/Qwen` 的视觉及合成语音模型。缺失时模型下载到 `$DUPLEX_LOCAL/models`。`DUPLEX_RUNS` 可指向父空间的独立运行目录。
- 所有数据、下载文件和分发工具均应保留在项目空间或父空间。为兼容首次部署使 `XVI_HOME` 保持默认值。检查当前存储可用量可以用 `df -h "$PWD"`。归档全量录像和多个实验需要额外预留空间。

## 新环境

```bash
# 在新的 shell 中执行，默认目录是项目内的 .local
export DUPLEX_LOCAL="$PWD/.local"
source scripts/env.sh
bash scripts/bootstrap.sh all
bash scripts/bootstrap.sh chromium
bash scripts/stack.sh up
bash scripts/console.sh url
```

`all` 依次准备以下内容，任何一段都可单独重跑。

| 命令参数 | 准备的项目 |
|---|---|
| `core` | Python 3.11.17、XVI 客户端和服务端 wheel 0.1.1、网关与测试依赖 |
| `data` | 校验并展开 Home10 三个压缩包，索引与资产版本固定 |
| `sim` | Isaac Sim 5.1.0 standalone、Isaac Lab 2.3.2、SDK 的额外依赖。缺少 FFmpeg 或 FFprobe 时安装锁定的本地二进制 |
| `infer` | 独立的 LightNav 与 vLLM 环境，PyTorch 2.10.0、CUDA 12.8 依赖 |
| `geometry` | 单目深度模型与 utils3d 源码及专用依赖 |
| `voice` | AmphionLive、Talker 配套依赖、dots.tts 和固定的 NeMo Speech 源码 |
| `recognizer` | 独立的 Qwen3-ASR、Silero VAD 环境 |
| `stimuli` | 生成复现用中文语音的 Qwen3-TTS 环境 |
| `models` | 用锁定清单校验权重、配置、tokenizer 等文件。完整验证读取约 101 GB |
| `web` | `npm ci`、TypeScript 类型检查和 Vite 生产构建 |
| `doctor` | 执行 SDK doctor、list，对齐 400 条任务，记录环境、校验结果和数据指纹 |

初始机器对几何、语音、识别和合成环境复用了只读的 CUDA 12.6 PyTorch，推理环境使用已有 CUDA 依赖。**仅在已使用这套主机依赖的原目录**更新时使用 `DUPLEX_TORCH_MODE=host DUPLEX_SYSTEM_CUDA=1 bash scripts/bootstrap.sh infer geometry voice recognizer stimuli`。新环境默认每组独立安装锁定的 CUDA/PyTorch 轮子。不要在一个现有 venv 内混用两种方案。

版本记录在 [configs/locks](../configs/locks)。[sources.py](../scripts/sources.py) 校验上游 commit 或归档， [fetch.py](../scripts/fetch.py) 校验分片，[verify_models.py](../scripts/verify_models.py) 按 SHA-256 或 Git blob 核验。`scripts/freeze.sh` 用于维护者更新锁，部署不需要执行。`DUPLEX_OFFLINE=1` 可复核已经缓存的下载文件，首次从网络取包仍需连接上游。`doctor` 通过后再启动正式任务。

## 私有服务

| 组件 | 地址 | 默认 GPU | 启动与参数 |
|---|---|---|---|
| 控制台 | `127.0.0.1:7861` | 仿真 0 | `bash scripts/console.sh`，`DUPLEX_SIM_GPUS`、`DUPLEX_PORT` |
| 导航 | `127.0.0.1:8050` | 7 | `bash scripts/model.sh nav`，`NAV_GPU`、`NAV_MEMORY`、`NAV_PORT` |
| 视觉 | `127.0.0.1:8060/v1` | 4 和 5 | `bash scripts/model.sh vision`，`VISION_GPUS`、`VISION_TP`、`VISION_PORT` |
| 单目几何 | `127.0.0.1:8094` | 1 | `bash scripts/geometry.sh`，单独启动用 `CUDA_VISIBLE_DEVICES`，服务组用 `DEPTH_GPU` |
| 双工模型 | `127.0.0.1:8765` | 6 | `bash scripts/voice.sh`，`VOICE_GPU`、`VOICE_PORT` |
| 转写复核 | `127.0.0.1:8766` | 7 | `bash scripts/recognizer.sh`，`RECOGNIZER_GPU`、`RECOGNIZER_PORT` |

```bash
bash scripts/stack.sh status
# 只使用文字和 RGB 导航
bash scripts/stack.sh up nav vision console
# 补齐语音、深度等服务，等待各自的真实握手
bash scripts/stack.sh up
# 再确认控制台自身看到的 GPU、数据、执行器和模型状态
source scripts/env.sh
"$DUPLEX_LOCAL/envs/core/bin/python" -m gateway.local_client status
# 交互实验和独立批跑全部结束后可关闭本脚本拥有的服务
bash scripts/stack.sh down
```

启动脚本只接管有当前工作空间登记信息且 tmux 会话标识匹配的进程。`external` 表示已验证可复用的独立服务，`down` 会保留。例如本机实测时已有 `duplex-console`、`duplex-nav` 等独立 tmux 会话。遇到非本项目服务占用端口会报错。更改端口后要在同一环境下执行状态检查、启动与登录命令。首次载入 AmphionLive 可能需要数分钟，显存峰值接近整张 L40S。单个模型实例的语音容量为一条连接。语音被占用时可用文字。缺少导航、视觉或所选策略依赖的深度服务时会禁用真实启动按钮。

远程优先转发控制台一个端口。使用受信任的 HTTPS 反代时，将 `DUPLEX_PUBLIC_ORIGIN` 设为唯一外部源，保持 Host、HTTPS scheme 和 WebSocket Upgrade，确保代理支持视频 Range 请求。凭据经片段传递，CLI 会在发出登录请求前先校验服务的随机挑战应答。登录会话默认 8 小时。浏览器麦克风要求安全上下文。视频首选 WebRTC，UDP 不通时自动使用经授权的 JPEG 通道。浏览器音频用独立的同源 WebSocket 和 AudioWorklet。不要向公网映射推理端口。

网页启动的真实任务持有唯一控制租约。交互运行失联约 12 秒后发出暂停请求，已有动作可继续至下一个合法边界。`HELD` 或空闲持续 75 秒后执行器结束本次实验。恢复要重新取得控制权。语音转写、控制事件及截图可能含有敏感内容，请按本地实验数据保管。默认不存真实麦克风的原始波形。测试语料和合成音频按复现脚本显式保存。

### 停止与显存核对

只需关闭由 `stack.sh up` 管理的服务时可用 `bash scripts/stack.sh down`。需要释放当前项目使用的 GPU 时，`kill.sh` 也会处理单独启动的模型服务、Web、评测、仿真和派生进程。**执行停止会中断进行中的任务和浏览器连接**。下表的四种用法按需选择。

| 命令 | 行为 |
|---|---|
| `bash scripts/kill.sh --dry-run` | 只读预览 PID、父进程、匹配来源、GPU 编号和显存 |
| `bash scripts/kill.sh` | 先向任务和服务发送 SIGTERM，等待其清理子进程，30 秒后用 SIGKILL 结束残留进程 |
| `bash scripts/kill.sh --timeout 60` | 将正常退出的等待时间调到 60 秒，适合正在归档的仿真 |
| `bash scripts/kill.sh --force` | 立即强制结束。当前尝试可能来不及更新运行状态或写完录像 |

脚本使用 Linux `/proc` 和 Python 3 标准库，按当前用户、脚本所在项目路径、启动入口和父子关系识别进程。新启动的服务会传递 `DUPLEX_JOB_ROOT`，方便识别更名或独立运行的子进程。脚本不会按端口、tmux 名称或显卡编号批量杀进程，也不会重置显卡或删除模型和历史结果。

进程退出后，脚本通过 `nvidia-smi` 复查目标 PID 的计算显存。仍有残留时会打印 PID 并返回非零退出码。若驱动工具不可用，只能核对进程。其他用户、其他项目或宿主机上当前 PID 命名空间不可见的占用会保留。可再次运行 `--dry-run` 检查，重新启动用 `bash scripts/stack.sh up`。

## 运行 ABotN-Bench

本机沿用 `Projects/Code_World/AL_Walker/abotn_bench` 的分集配置与评测方式，直接读取其 `.eden` 环境中的 ABot-Navigation 上游 `ABotN-Bench` 分支，实测提交 `2a0aefb56f1e2d315bba924239e9e8ad9dca9d92`。项目核心环境负责评测和录像，3DGS 子进程复用 AL_Walker 的 Python 3.12、已编译 CUDA 扩展和场景。只需启动 LightNav。浏览器另需控制台，回放无需模型。此链路不启动 Isaac Sim、视觉问答或语音服务。

```bash
# 查看三组各自的前 3 条任务，检查全量地图和场景文件
bash scripts/bench.sh abotn list --episodes 1-3
bash scripts/bench.sh abotn run --all --dry-run

# 启动模型和工作台，打印本机私有登录地址
bash scripts/stack.sh up nav console
bash scripts/console.sh url

# 跑三个分集各前三条，省略 --name 则自动创建唯一 ID
bash scripts/bench.sh abotn run --split all --episodes 1-3 --gpu 0
```

`--split` 可选 `outdoor`、`indoor`、`poi` 和 `all`。`--episodes 1,3-5` 在每个所选分集内按编号取任务。`run` 默认只跑每组第一条，`--all` 才会遍历所选分集。`--gpu` 选择一张物理渲染卡，默认 0，LightNav 默认使用 GPU 7。单个批次按场景串行执行，完成后自动释放渲染卡。

```bash
# 示例单局，运行名需唯一
bash scripts/bench.sh abotn run --split poi --episodes 4 --name poi-check
# 如果中途退出，在相同代码与资源环境下继续
bash scripts/bench.sh abotn resume --name poi-check --gpu 0
# 从本机已有的固定 9 局归档重新核验和汇总
bash scripts/bench.sh abotn report --name abotn-pointnav-smoke-9
```

在 [ABotN 页面](http://127.0.0.1:7861/#page=abotn) 切换分集、选择任务并点击「评测此任务」。网页每次创建独立单局，CLI 批次也可以在此回放。`bash scripts/webcheck.sh abotn` 验证已归档的回放和窄屏布局。`bash scripts/webcheck.sh abotn-live` 会另外启动一次真实 POI 第 4 局。[闭环验证、录像与计分方式](results/abotn.md)

### 更换 ABotN 资源路径

同一目录结构可直接使用默认值。移动目录时，在运行命令和启动控制台前设置对应的绝对路径。`bootstrap.sh core` 安装 DuplexNav 核心依赖。AL_Walker 的外部渲染环境、地图和场景需另行准备，项目不会复制它们。

| 环境变量 | 默认位置或用途 |
|---|---|
| `AL_WALKER_ROOT` | 与 `Active_Navigation` 同级的 `Code_World/AL_Walker`，需保留 `.eden/site-packages` 和 `.eden/abotn_bench/render-site` |
| `ABOTN_REPO` | `$AL_WALKER_ROOT/.eden/abotn_bench/ABot-Navigation`，含 `abotn_evaluator` 与 `render_server` |
| `ABOTN_DATASET_ROOT` | `Projects` 同级的 `Datasets/ABotN-PointBench/datasets`，含 `ABotN-PointBench/{Outdoor,Indoor}` 与 `ABotN-POIBench` |
| `ABOTN_SCENES_ROOT` | `$AL_WALKER_ROOT/.eden/abotn_bench/scenes_unified`，每个场景需有 `gs/*/*.ply` |
| `ABOTN_PYTHON` | AL_Walker 的 `.eden/python` 下与 CUDA 扩展匹配的 CPython 3.12.13 解释器 |
| `ABOTN_GPU` | 选择渲染卡，网页未设置时使用 `DUPLEX_SIM_GPUS` 中的首卡 |

评测输出位于 `$DUPLEX_RUNS/abotn/<运行 ID>/`。`status.json` 标明进度或失败原因，`evaluation.log` 和 `renderer.log` 分别记录评测器与渲染过程。渲染、模型连接或录像错误会中止批次，保留未发布尝试。排除故障后用 `resume` 继续。若已换用其他策略代码，请使用新的运行 ID。

## 复跑 Home10

以下代码块共用一个 Bash 会话。`scripts/official.sh` 切到锁定的上游仓库再启动官方 CLI，所以自定义策略和输出目录要写绝对路径。`policy.py:create` 是上游随机策略。上游 CLI 适合核验环境。多进程批跑和 Web 使用同一版本的本地执行器与评分器，通过 `adapters/xvi/driver.py` 接入交互、遥测、归档和分片。

```bash
source scripts/env.sh
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
export XVI_MODEL_PYTHON="$DUPLEX_LOCAL/envs/core/bin/python"
export HOME="$DUPLEX_LOCAL/model-home"
mkdir -p "$HOME"
TAG=$(date -u +r%Y%m%d-%H%M%S)
V="$PWD/artifacts/verification"
H="$DUPLEX_RUNS/home10_eval"

bash scripts/doctor.sh
bash scripts/official.sh --policy policy.py:create --limit 10 --out "$V/random10-$TAG"
DUPLEX_PROFILE=lightnav bash scripts/official.sh \
  --policy "$PWD/adapters/xvi/duplex_policy.py:create" --episode 1 --out "$V/direct-$TAG"
bash scripts/bench.sh run --profile lightnav --gpus 0 --episodes 1,235,288,341,365,370 \
  --name "six-$TAG" --third
```

| `--profile` | 观测和模型 |
|---|---|
| `lightnav` | 只传决策帧给 LightNav，使用模型 STOP |
| `lightnav_progress` | 同一模型，补充进度帧，记录观测间隔与缺帧 |
| `duplex` | 进度帧、任务分解、视觉复核、局内记忆、主动观察 |
| `duplex_spatial` | 在监督模式上增加单目几何、物体指向、位置估计和视觉返程，需要深度服务 |

```bash
# 新建四组，建议先用 0 或 0,1 小规模确认显存余量和模型延迟
GPUS=0,1,2,3
for p in lightnav lightnav_progress duplex duplex_spatial; do
  bash scripts/bench.sh run --name "$p-$TAG" --episodes 1-400 \
    --seed 42 --arc 0.55 --profile "$p" --gpus "$GPUS" || break
done

# 所有运行完成后归并，同一题只取该组发布的尝试
python -m evaluation.compare "$H"/{lightnav,lightnav_progress,duplex,duplex_spatial}-"$TAG" \
  --out "$V/home10-$TAG"
python -m evaluation.frame_audit "$H"/{lightnav_progress,duplex,duplex_spatial}-"$TAG" \
  --out "$V/frames-$TAG"
python -m gateway.previews "$H/lightnav-$TAG" "$H/lightnav_progress-$TAG"
```

每一个 GPU 编号对应一个执行器进程。仿真渲染、加载环境和导出录像都会产生资源峰值。只在有足够余量时重复编号以增加并发。启动多个独立导航服务后，可以在运行前设置 `export DUPLEX_NAV_URLS=ws://127.0.0.1:8050,ws://127.0.0.1:8051`，进程按序轮转，单局内不切换服务。新增副本可以用 `NAV_PORT=8051 NAV_GPU=3 NAV_MEMORY=0.40 bash scripts/model.sh nav`。网页和单副本运行使用 `LIGHTNAV_URL`，其他后端可设 `DUPLEX_VISION_URL`、`DUPLEX_DEPTH_URL`。避免在显存不足时新建模型。原三组运行占用约 20.4 GiB 的项目存储。

### 中断、复核和版本

```bash
# 只在确实中断的目录运行 resume，在确认没有仍在写入的进程后重建派生报告
bash scripts/bench.sh resume "$H/lightnav-$TAG" --gpus 0,1
bash scripts/bench.sh report "$H/lightnav-$TAG"

# 在当前工作空间复跑冻结版本的某一题，新建运行目录，保留原有结果
bash scripts/bench.sh repeat "$H/h10-duplex-055-s42" \
  --episodes 235 --name "repeat-$TAG" --gpus 0
```

- 每次运行先冻结 `manifest.json` 和最小 `source/`，校验 SDK、数据、配置、源码和已记录模型版本。`repeat` 复用同一配置，可取原选择的子集。`resume` 跳过 `completed`，其余生成新尝试，保留原有尝试。不要执行来自陌生人的运行目录，里面有可执行 Python 和 shell 代码。
- 执行器结果在 `episodes/四位编号/attempts/四位尝试号/`。`current.json` 选中发布尝试。`summary.json`、`results.csv`、`report.html`、`failures.csv`、`attempts.csv`、`timing.csv` 等是可重建报告。缺分、终止和基准失败分开记录。不要用网页“终止实验”模拟任务 STOP。
- `python -m evaluation.oracle` 只读取公开真值，生成 `artifacts/verification/connectivity.json`。交互式网格可在网页选择「真值调试」。`python -m evaluation.odometry --root "$H/spatial-p4" --refine --out "$V/odom-$TAG"` 在已结束的局上对照轨迹分析相对运动。两类分析均无控制通道。`gateway.previews` 只从两次相同起点的观测构建显示用首帧缓存。
- `python scripts/probe.py nav` 与 `python scripts/probe.py vision` 用六题的静态图测服务延迟，未执行动作，不计分。`python scripts/sweep.py --tag "$TAG" --gpus 0,1` 生成六个预设观察方式与弧长条件。`--observer off` 关闭后台观察，监督模式的 STOP 复核仍会请求视觉服务。


## 文字交互与脚本

工作台的「交互实验」接受中文与英文文字，不需要加载语音模型。右侧输入框可在出发前按回车预览指令与阶段，也可在导航中发送。自动识别有误时，从输入框下方选择指令类型。首次点击「确认并出发」才会创建实验。`/` 在全屏中打开文字输入，桌面、窄屏和全屏共用草稿。选择其他任务或切换模式时会清空草稿。

| 意图 | 输入示例 | 预期行为 |
|---|---|---|
| 提问 | 记得我们从哪儿出发吗？ | 引用当前实验最早的观测，保留目标与会话 |
| 查看进度 | 现在要去哪儿？ | 返回活动目标和阶段 |
| 暂停 | 等一下 | 在动作边界暂停。作为出发前指令时在第 0 步暂停 |
| 恢复 | 继续刚才的任务 | 原地续用会话，临时改道后恢复原阶段 |
| 沿途观察 | 顺便留意门边的开关 | 有效期内检查关键帧，保留两帧支持后汇报 |
| 根据汇报改道 | 过去看看 | 引用本阶段的观察汇报，暂挂当前目标。局部复核结束后恢复原阶段 |
| 追加任务 | 完成后回到起点 | 加入队列，不抢占当前目标 |
| 临时插入 | 先去厨房看看 | 保存当前进度与锚点，进入临时任务 |
| 更改目标 | 改去电视机旁边 | 替换当前目标，清理旧依赖 |

点击预览调用登录后的 `POST /v1/turns/preview?policy_profile=duplex`。它只解析文字。确认后的显式命令随 `POST /v1/runs` 的 `opening` 字段写入清单。worker 先保存首帧，再提交第一条命令，处理载入期间的待办控制，最后尝试取得导航票据。原始英文和评分依据保存在本局清单中。`home10_eval`、`oracle_debug` 拒绝 `opening`。实验限定 75 秒暂停，避免长时间占用仿真资源。到达判定可能不准确，取消或终止请检查回执。

```bash
# 从 #235 的起点直接执行中文目标，命令行运行的实验不会获得浏览器控制租约
bash scripts/bench.sh run --mode duplex_lab --profile duplex --episodes 235 \
  --gpus 0 --opening replace --text '去电视机旁边'

# 脚本在指定动作提交后逐条干预
bash scripts/bench.sh run --mode duplex_lab --profile duplex --episodes 341 \
  --script configs/interventions/341.json --gpus 0
```

### 从汇报回到现场

在 #288 出发前输入「顺便留意一下门边的开关」。收到汇报后，点击下面的「过去看看」或在文字框输入同一句。临时分支会保存本局起点、原阶段和改道位置。单击帧号打开证据窗，点「双帧对照」并排核对两张图。完成后可从任一画面定位录像。浏览证据时导航继续，若要停住请先请求暂停，等到已暂停的回执。

只有两张不同的观测支持目标、原任务和阶段仍有效、可以从命令提取唯一物体时才接受指代。多个汇报或中间出现其他引用画面的回答时，请从对应的汇报选择。相机采集快于视觉服务时，观察器优先检查首张证据之后约 1.5 秒的另一视角。记录引用的图像时间与事件抵达时间可能不同。

局部复查先比对旧画面，再独立定位当前画面中的目标。选择 `duplex` 时，正常行走与问答只需导航及视觉服务。要核实靠近距离，请另启 `bash scripts/stack.sh up depth`。没有该服务时不根据行走请求推断到达。距离采用单目估计，局部标准为不超过 1.1 m 且没有明显前景遮挡。视认、距离复核、原阶段恢复和 SDK 成功分别记录。整个复查最多 5 个局部动作。只允许在静态仿真、刚刚完成的步行段有双向图像配准支持时做一次最多 0.42 m 的后退微调。可随时输入「恢复原任务」放弃临时分支。在途动作仍会执行到边界。

```bash
# 同一套指令，固定六个任务的两种条件，另加两个干扰项
python -m scripts.visit_trials --tag "$TAG" --devices 0:8050,1:8050 --plan-only
python -m scripts.visit_trials --tag "$TAG" --devices 0:8050,1:8050
python -m evaluation.visits "$V/visit-trials-$TAG"
```

实验脚本中，`opening` 触发第一次观察。`after_action` 统计已提交的动作，`after_walk` 只统计步行，`min_stage` 按调度器的阶段从 1 开始。`when_reported: true` 在当前阶段确实汇报后才开始 `offset_ms` 墙钟延时，期间如果目标已变更则拒绝过期输入。观察器自身不能触发改道。没有收到汇报的试验仍计入计划分母。

## 配对干预与可选语音复验

语音、识别、导航和视觉先用 `stack.sh status` 确认。测试会实际占用模型和仿真服务，一次只跑一条实时语音流。以下示例延用上节的 `V`、`TAG`、`PATH` 和模型缓存。预注册脚本见 [interventions](../configs/interventions)。为避免覆盖历史证据，新的运行用新标签和新输出目录。

```bash
# 五局无插话、同起点普通提问一局、五局文字脚本
bash scripts/interventions.sh all 0 "$TAG"
python -m evaluation.interactions --tag "$TAG" --out "$V/interactions-$TAG"

# 42 局动作长度、插话策略与恢复策略实验。先只检查计划可以加 --plan-only
python scripts/lab_sweep.py --tag "$TAG" --devices 0:8050,1:8050
python -m evaluation.lab_sweep "$V/lab-sweep-$TAG"
```

`lab_sweep.py --resume` 只重新调度未取得 SDK 结果的项目。运行过程中用 `python -m evaluation.lab_sweep "$V/lab-sweep-$TAG" --partial` 查看未完成清单。`--devices` 格式为「仿真 GPU 编号:本机导航端口」。同一实验的环境、脚本、比较方法和分母见 [lab-sweep.json](../configs/lab-sweep.json)。

### 生成复验音频

工作空间中已有下列四套文件。新环境中才需要生成。合成语音仅用作输入刺激，线上机器人由 AmphionLive 发声。`CUDA_VISIBLE_DEVICES` 可指定一块空闲显卡。下列命令会写入默认语料目录。

```bash
TTS="$DUPLEX_LOCAL/envs/stimuli/bin/python"
CUDA_VISIBLE_DEVICES=0 "$TTS" scripts/stimuli.py --speaker Ryan
CUDA_VISIBLE_DEVICES=0 "$TTS" scripts/stimuli.py --interventions --speaker Vivian
CUDA_VISIBLE_DEVICES=0 "$TTS" scripts/stimuli.py --interventions --speaker Ryan --out "$V/paired_live_pcm"
CUDA_VISIBLE_DEVICES=0 "$TTS" scripts/stimuli.py --contrasts --speaker Serena

# 离线起一个独立复核器，测试四种帧偏移与模拟噪声
ASR="$DUPLEX_LOCAL/envs/recognizer/bin/python"
CUDA_VISIBLE_DEVICES=0 "$ASR" scripts/asr_robustness.py --methods consensus --out "$V/asr-$TAG.json"
CUDA_VISIBLE_DEVICES=0 "$ASR" scripts/asr_robustness.py --methods consensus --noise --out "$V/asr-noise-$TAG.json"
python scripts/probe_sequences.py --out "$V/continuous-$TAG.json"
```

### 在线语音

```bash
# 录音按脚本时刻送入测试台的音频通道，服务端无法替人确认已听到
python scripts/speech_lab.py --out "$V/voice-$TAG"

# 浏览器主动捕获测试流，经 Web Audio 与真实网页网关双向传输
PAIRED_OUT="$V/browser-$TAG" bash scripts/webcheck.sh paired
python -m evaluation.interactions --tag "$TAG" --out "$V/interactions-$TAG" \
  --audio "replay=$V/voice-$TAG" --audio "browser=$V/browser-$TAG"

# 30 分钟服务共载，使用静态观测与连续 PCM，不提交运动
python scripts/soak.py --seconds 1800 --path "$V/soak-$TAG"
python scripts/soak.py --path "$V/soak-$TAG" --report
```

浏览器和脚本测试用已知内容的波形，可以复测端点检测、转写、音频撤销、回执和动作。声场、口音、设备缓冲、声学回授请在实际使用的浏览器电脑上检查。

1. 转发 `7861` 后，用桌面浏览器登录。在顶部「服务状态」打开本地试音，确认所选设备、权限、输入电平和回放。先用耳机，避免外放回声。
2. 选择交互实验，启动 #288。等出现实时帧后开麦，说「现在要去哪儿」。对照自己的话、最终转写、回答、决策号和时间线。预计当前目标不变。
3. 在答复中说「等一下」，观察播放中断、命令回执、当前动作完成和已暂停的先后顺序。相机静止前有残余运动。若语音未识别，可用「暂停」。界面的静音不会暂停机器人。
4. 说「继续刚才的任务」，检查目标、阶段和起点是否仍正确。用 #341 测试「顺便留意门边的开关」「等一下，先回门口」和恢复。将运行 ID、设备和现场条件记录在实验记录中。不要根据合成测试推断实际房间的成功率。
5. 首次验证后再用外放和第二台电脑复测。同一时间只有一名控制者，其余连接只读。网络中断时核对失联暂停，重新取得控制后显式恢复。

## 自动化回归与排查

```bash
source scripts/env.sh
export PATH="$DUPLEX_LOCAL/envs/core/bin:$PATH"
ruff check .
ruff format --check .
pytest -q
python scripts/contracts_ts.py --check
(cd web && npm run check && npm run build)
bash scripts/webcheck.sh console
bash scripts/webcheck.sh isolated
bash scripts/webcheck.sh device-check
bash scripts/webcheck.sh preview

# 下面会逐局启动真实仿真。请先确认当前没有其他浏览器正在进行交互实验
bash scripts/webcheck.sh focus
bash scripts/webcheck.sh opening
bash scripts/webcheck.sh typing
bash scripts/webcheck.sh visit
VISIT_TYPED=1 VISIT_AUTO=1 bash scripts/webcheck.sh visit
```

| 浏览器套件 | 需要的资源，产生的副作用 |
|---|---|
| `console`、`device-check` | 运行中的网关，页面导航、模拟权限和本地试音 |
| `archives`、`capture` | 当前工作空间的归档运行，回放、A/B、CSV、桌面和移动尺寸截图 |
| `isolated` | 单独的 `7862` 临时网关，导航服务指向未监听的本地端口，验证故障与网格交互 |
| `live` | 新建 6 局真实运行，覆盖 WebRTC、下载、任务图、双浏览器和延迟控制 |
| `spatial` | 新建一局 #235，在运动中引用起点和当前帧，按空间估计回放 |
| `preview`、`opening` | 出发前意图预览、草稿撤回。`opening` 还会新建 #235 并核验首帧上的目标替换 |
| `focus`、`typing` | 真实 #288，窄屏、全屏、键盘输入、暂停与有依据的回复 |
| `visit` | 等待 #288 的观察汇报，默认点击改道后手动恢复。`VISIT_TYPED=1` 用文字，`VISIT_AUTO=1` 等待自动恢复 |
| `evidence` | `DUPLEX_EVIDENCE_RUN=运行ID` 指向已确认近景的 #288 归档，测试双帧选择、窄屏和录像定位 |
| `speech`、`paired` | 麦克风输入与扬声器调度采用测试波形，需要准备上一节语料 |
| `disconnect` | 新建 #288，模拟媒体和控制连接中断 |
| `rejoin` | 对仍在等待的 #288 运行设置 `DUPLEX_REJOIN=运行ID`，检验接管恢复 |

- 页面一直等待就绪时先查看 `bash scripts/stack.sh status` 与 `python -m gateway.local_client status`。核对实际转发端口和启动环境。如果私有链接命令拒绝返回密钥，不要把密钥试投到其他端口。
- 模型无法加载时检查 `nvidia-smi` 和 `$DUPLEX_LOCAL/logs`。逐个核对权重、CUDA 依赖、显卡编号和端口占用。缩短网关队列和减少并发可以缓解显存和推理压力。优先按失败运行的 `worker-*.log`、`status.json` 和 `attempts.csv` 定位具体错误。
- 使用包含 `XVI_HOME` 的数据环境时，仅执行受信任的项目源码。进程协议隔离不构成针对恶意本机程序的沙箱。正式运行不使用图示地图或事后轨迹，浏览器身份验证也不约束这台机器上的其他本地进程。


## 独立复核与空间实验

下面沿用「复跑 Home10」的 Bash 会话。所有运行目录均需保留自己的 `manifest.json` 和 `source`。正式对照在相同任务号、SDK、数据清单、评分单位和种子之间计算。各次实验独立使用自己的模型会话，时延与 GPU 的并发情况有关。

### 核对发布的每一次尝试

```bash
# 解码正式运行的每一帧 H.264，并检查连续轨迹、事件表、动作与 SDK 记录
python -m evaluation.archive "$H"/h10-{lightnav,progress,duplex}-055-s42 \
  --workers 12 --out "$V/archive-$TAG"

# 对照已保存的同一场景首帧，重建仅用于展示的起点缩略图
python -m gateway.previews "$H"/h10-{lightnav,progress}-055-s42
```

`checksums.csv` 每行保留当前发布尝试的校验信息，`integrity.json` 区分硬错误和终止边界警告。`--metadata-only` 跳过全量视频解码，适合快速排查。若 SDK 已结束而进程没有导出结果，先保留目录，使用 `python -m evaluation.recover --help` 核对指定会话并重建导出。绝不能拼接不同会话的结果。浏览器按运行、局号、尝试下载原始结果，已校验的回放不能说明重跑必然产生相同的动作。

### 单目寻路、视觉返程

`configs/spatial-eval.json` 固定试验场景、12 局冒烟样本、30 局分层抽样以及配对参考。将环境变量 `FINAL` 设为覆盖全部任务的空间策略运行 ID。`--dev` 接收一个或多个仅含调试场景的运行 ID，不能传入含对照场景的试验。只复核开发过程时可省略 `--final`。本段示例引用当前工作空间的冻结运行。

```bash
python -m evaluation.spatial --dev spatial-p{1..6} spatial-screen-p{3..6} \
  spatial-returns-p{7,8} spatial-frontier-p{9,10} spatial-returns-p{11,12} spatial-panel-p12 \
  --final "$FINAL" --out "$V/panels-$TAG"

# 使用两份已冻结的策略，在相同 6 个交互任务上追加返程
python scripts/return_trials.py spatial-p6 spatial-returns-p7 spatial-panel-p12 \
  --tag "$TAG" --devices 0:8050,1:8050 --plan-only
python scripts/return_trials.py spatial-p6 spatial-returns-p7 spatial-panel-p12 \
  --tag "$TAG" --devices 0:8050,1:8050
python -m evaluation.returns "$V/return-trials-$TAG"
```

返程实验只用当前局 RGB、头部姿态和已提交动作估计相对位姿。模型无法读取 `trajectory.csv`。结束后才计算返回距离，要求已进入返程、确认到达并主动停止，且离出发点不超过 0.50 m。这个条件只用于追加目标的交互诊断，原任务全部由 SDK 评分。视觉配准通过后才允许在已走过的一小段路上短距离后退。前视摄像头看不到身后动态物体，不能将该控制器接到实体机器人上。

### 分阶段停止与报告

`configs/stopping.json` 预先选定公开集的全部多目标、回溯与全区域任务。执行三组实验时使用相同的冻结源码、种子、观察方式和动作上限。每个位置填写一组仿真 GPU 编号。如果多个进程共用一张卡，请先检查空闲显存和已有负载。

```bash
bash scripts/stopping.sh "$TAG" 0 1 2
python -m evaluation.archive "$H"/stop-{direct,staged,verified}-"$TAG" \
  --workers 8 --out "$V/archive-stop-$TAG"

# 从工作空间现有的完整对照和解码校验表再生成一份便携摘要
python scripts/report.py --out "$V/report-$TAG"
python scripts/inventory.py
```

`evaluation.stopping` 分开记录解码到的 STOP、切换到下一阶段的候选、提交给 SDK 的终止动作、停止但失败和停滞超时。任务完整成功率和累计得分都取自 SDK。`scripts/inventory.py` 只更新 `artifacts/inventory.csv`。冻结运行及原始报告保留在各自目录。

### 离线重算运行效率

在保有最初三组批跑、校验表、文字脚本和共载日志的工作空间执行。只读取记录，输出放在项目临时目录。无需开启模型、浏览器或 Isaac Sim。

```bash
source scripts/env.sh
"$DUPLEX_LOCAL/envs/core/bin/python" -m scripts.efficiency > "$DUPLEX_LOCAL/tmp/efficiency.json"
diff -u docs/results/efficiency.json "$DUPLEX_LOCAL/tmp/efficiency.json"
```

无差异表示与[已发布快照](results/efficiency.json)一致。更换数据目录时，用 `--runs` 指向 `home10_eval`，用 `--verification` 指向对应的复核目录。[统计口径和原始输入](results/efficiency.md#如何复核)列出所需文件。脚本按这批无重试记录设计，遇到缺局、重复尝试、文件校验或步号不一致时会报错。

### 复核语音回执

`scripts/voice.sh` 默认将调度器已确认的回执交给 Talker，使用 `--no-hold-result-until-turn-answered`。要复现原生等待行为，在独立启动的服务上调用 `bash scripts/voice.sh --hold-result-until-turn-answered`。一次只运行一组，确认没有占用中的语音会话，再更换配置。使用相同的合成波形及排程分别运行 `scripts/soak.py`，给每组使用不同输出目录。

```bash
python -m evaluation.voice_audit "$V"/soak{,-adaptive,-immediate} \
  --out "$V/voice-delivery-$TAG"
bash scripts/webcheck.sh speech
```

`delivery.json` 分别计数识别正确、生成了匹配回执首包、在下一次起声前生成了首包的轮数。连续语音探针只检查服务端。同一段探针回执被多次使用，跨轮归属存在不确定性。`turns.csv` 中的工具暂留和打断按派发时间窗关联，不能单独证明因果。浏览器的 `audio.playback.drained`、`audio.playback.flushed` 另外记录播放队列的完成或撤销。软件回执不能证明人耳实际听清。

