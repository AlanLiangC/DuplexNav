# DuplexNav · Go2 EDU 现场部署

适用设备为 Go2 EDU、Jetson Orin 和原生前视相机。Mac 同时连接机器人 Wi-Fi 和能 SSH 到 GPU 镜像的 VPN。推理保留在远程 Ubuntu 主机。ROS 2 Foxy 用于可选的原生雷达显示。G1 Pro 需要单独适配。

## Mac 网页入口

完成机载安装并启动 GPU 工作台后，在 Mac 上双击项目根目录的 [Go2.command](../Go2.command)，或运行 `bash scripts/go2_manual.sh`。脚本启动或重新打开 [本地连接页](http://127.0.0.1:7862/)。只在本机监听。新浏览器需要通过启动器获取本机授权。

1. 确认 GPU 与 Go2 的 SSH 地址。页面从 `deploy/go2/hosts.local` 读取初始值。可用已在 Mac 信任的 SSH 别名、密钥或密码。浏览器记住地址和转发方式，程序不会保存密码。
2. 选择「自动 · 独立 SSH」并点击「连接并进入导航」。连接页创建到目标 GPU 的 SSH 转发，供浏览器和 Orin 共用。若 7861 已被 VS Code 或其他程序占用，连接页选择临时回环端口，自动跳转到同一个 GPU 工作台。只有显式选择「复用现有转发」才让浏览器走外部 7861。连接页会核验所用网关的身份。Mac 通过 SSH 向 Orin 传入一次性配对码。不要同时运行第二个采集器。
3. 机身避障关闭时也能进入工作台查看实机画面和状态。进入页面不会更改开关。机载端在避障关闭或状态过期时锁定运动输出。若需主动开启，请在设备静止时单独展开「机身设置」操作。
4. 画面和状态有效时，页面进入 Go2 导航工作台，请沿用跳转后的地址。仅在此处输入指令并确认实机操作。连接、刷新或重连不会自动执行任务。保持独立接管和停车能力，核对机器人实际运动。结束任务并确认停稳后，可在工作台断开设备，或回到连接页点「断开」。
5. 从连接页配对的 Go2 出现轨迹拒绝或源帧过期时，运动保持锁定，工作台保留低帧率诊断画面，事件栏显示原因。确认现场停稳后手动断开并重新配对。诊断状态下连续 30 秒没有可见的工作台，网关会释放设备连接。

关闭浏览器标签页不会关闭 Mac 后台服务。连接页只释放它自己建立的 SSH 会话，保留外部端口转发。Mac 端使用系统 Python 3.9+ 和 OpenSSH。若已有安装早于本页功能，先按第 3 节更新机载端。GPU 端沿用原有 `go2.v1` 接口。

**终端方式**

**只读预览用 `shadow`，实机控制用 `drive`。** 两者共用同一套安装和配对流程，任选其一。相机和运动状态用于导航，雷达和手柄只供显示。无需雷达安装高度、高度范围、按键掩码或 `safety.json`。靠近障碍或松开按键不会触发 DuplexNav 停车，请保留独立停车手段。

已完成配对的旧版用户，先断开原会话并保留隧道。若 Mac 的 `origin` 指向 GPU 镜像，在项目根目录执行以下命令即可升级并进入实机配对。

```bash
git pull --ff-only &&
bash deploy/go2/mac.sh install &&
bash deploy/go2/mac.sh drive
```

在网页「Go2 实机」点「配对 Orin」，把新配对码粘贴到终端。确认实机任务后才会发送运动请求。详见第 6 节。

## 1　GPU 镜像

在已有的 DuplexNav 项目根目录运行。新镜像先按仓库 `docs/operations.md` 配置 core、infer、Web、权重和项目数据。当前工作台登录会加载 Home10 目录，实机推理期间无需启动仿真器。

```bash
bash scripts/go2.sh up
bash scripts/go2.sh status
bash scripts/go2.sh url
bash scripts/go2.sh clone root@localhost:2223
```

第一条构建 Web 并复用或启动 LightNav、Qwen 视觉和单进程控制台。默认在 GPU 7 启动导航，GPU 4、5 启动视觉，可通过 `NAV_GPU`、`VISION_GPUS` 和 `VISION_TP` 调整。只需导航时也可用 `bash scripts/stack.sh up nav console`，保持「视觉复核」关闭。以 `status` 显示 `go2.v1` 为准。如控制台运行的是更新前代码，请先结束所有实机和仿真任务，再执行 `bash scripts/stack.sh down console` 和 `bash scripts/go2.sh up`。

`url` 在镜像终端打印带私密密钥的登录链接。等 Mac 开启隧道后再用它登录，勿把链接发到聊天、工单或日志。登录后可直接访问 [Go2 实机](http://127.0.0.1:7861/#page=go2)。控制台和模型仅需要回环监听，不需要向公网开放端口。

**从镜像克隆到 Mac**。如果在 Mac 上用 `ssh root@localhost -p 2223` 登录镜像，最后一条命令可以直接运行，也可用 `bash scripts/go2.sh clone "ssh root@localhost -p 2223"`。使用其他连接时填入实际的 `用户名@主机:端口` 或已配置的 SSH 别名。脚本只打印一条 `git clone` 命令，在 Mac 上执行该输出即可。这样 Mac 的 `origin` 就指向 GPU 镜像里的项目仓库。只同步 Git 已提交的内容，不会复制模型、运行存档、控制台密钥或未提交的改动。Mac 无需安装 GPU 和 Web 开发环境，Orin 无需克隆整个仓库。

当 SSH 经过本地转发时，`localhost` 指 Mac。克隆、拉取和使用工作台期间须保持 2223 的转发进程开启。可先在 Mac 上执行 `ssh -p 2223 root@localhost` 确认连接。2223 是 SSH 登录端口，7861 是 Web 控制台端口，两者独立。

**后续对齐**。在镜像里提交需要同步的改动。Mac 在同一个克隆目录执行 `git pull --ff-only`。如果 Mac 的 `origin` 已经指向其他仓库，可从上面打印的命令取出 SSH 仓库地址，使用 `git remote add gpu <SSH仓库地址>` 和 `git pull --ff-only gpu master`，保留原有远端。更新网关代码后，在镜像空闲时重启控制台。更新机载代码后在 Mac 重跑 `bash deploy/go2/mac.sh install` 和 `check`。

通过 `git rev-parse --short=12 HEAD` 查看本地提交号。`bash scripts/go2.sh status` 和网页「部署链路 → 详情」可核对运行中的 GPU 网关和已配对 Orin 的源码版本。Mac 脚本也会打印版本。`-dirty` 表明存在未提交的已跟踪文件变更，`unknown` 表示无法识别版本。提交号用于排查版本差异，环境依赖仍需单独核对。

## 2　Mac 的双端网络

```text
Mac 浏览器 ────────► Mac 127.0.0.1:7861 ─── SSH -L 经 VPN ───► GPU 127.0.0.1:7861
                          ▲                                         │
                       SSH -R                                网关与导航调度器
                       经 Wi-Fi                                    ├─ LightNav 8050
                          │                                         └─ Qwen 8060
Go2 SDK2 / Foxy ◄──► Orin 127.0.0.1:17861
```

两段连接都由 Mac 发起。Orin 不需要登录云端，也无需运行 VPN 或把 DDS 暴露在无线网络。上图是命令行和连接页新建 7861 时的路径。已有外部 7861 时，Orin 的 17861 改接 Mac 上的临时回环端口。自动模式下浏览器使用相同的临时端口，后台标签页不接收图像。临时端口随会话关闭，浏览器仍需保持在线。Wi-Fi、VPN 或上游 SSH 中继异常仍会影响两条路径。

对应 [OpenSSH 的本地和远端转发](https://man.openbsd.org/ssh.1)。若管理员只允许特定端口转发，分别核对 GPU 端的本地转发和 Orin 端的远端转发权限，确认 Orin 的 sshd 没有强制对外绑定转发端口。

在 Mac 登录 VPN，同时保留 Wi-Fi。先分别 SSH 登录两台主机核对指纹和主机身份，确认 GPU 登录后确实位于运行网关的镜像网络空间。脚本直接支持指定端口。若使用跳板机、专用密钥或希望复用短别名，可在 Mac 的 `~/.ssh/config` 配置。只有定义了下方的 `Host gpu-nav`，才能使用 `gpu-nav` 代替地址。例子中的尖括号要替换为实际值。

```sshconfig
Host gpu-nav
    HostName localhost
    User root
    Port 2223

Host go2-orin
    HostName <Orin无线IPv4地址>
    User <已验证的Orin用户名>
```

在 Mac 终端 A 执行第 1 步生成的克隆命令，再从克隆所在的父目录开始执行下列命令。已有同版仓库时可直接进入项目根目录。

```bash
cd DuplexNav
bash deploy/go2/mac.sh setup
bash deploy/go2/mac.sh doctor
bash deploy/go2/mac.sh tunnel
```

- `setup` 先输入 GPU 地址（例如 `root@localhost:2223` 或 `ssh root@localhost -p 2223`），再输入 Orin 的 `用户名@无线地址`。两者均支持已定义的 SSH 别名和自定义端口。文件 `deploy/go2/hosts.local` 只保存这两行主机标识，Git 会忽略它。脚本也接受 `GPU_SSH` 和 `ORIN_SSH` 环境变量。
- `doctor` 分别检查两个 SSH 目标、网关未登录响应、机载系统、内部路由、SDK2、ROS 2 与候选话题。出现 `gateway 401` 是未登录探测的预期结果，还需要 `status` 核实网关版本。
- `tunnel` 在前台工作，保留终端 A。如果已经用 IDE 或 SSH 把同一镜像转发到 Mac 的 `127.0.0.1:7861`，跳过这条命令。不要重复绑定。休眠、关闭窗口或 VPN 断开会中断连接。

在 Mac 浏览器打开第 1 步的私密链接。可先点「存档演练」确认模型和页面，结束后点「断开演练」。仅当镜像存在所需的 ABotN 前视帧和 `trajectory.csv` 时提供此入口。演练只重放存档中的位姿与画面，模型预测不会改变录像，也没有手柄或实机雷达。

## 3　Orin 的安装和本机检查

在 Mac 终端 B 进入同一项目根目录运行。安装使用 SSH 和 tar，目标是 Orin 登录用户的 `~/.local/share/duplexnav-go2`，配置在 `~/.config/duplexnav-go2`。重复安装会更新采集器并保留已有设置。更新前先结束采集进程。

```bash
bash deploy/go2/mac.sh install && bash deploy/go2/mac.sh check
bash deploy/go2/mac.sh probe
```

`install` 不需要 sudo，不替换机载 Python、ROS 或 SDK。只传白名单中的文件。采集器使用 Python 3.8 及以上，通过独立的 [websockets 13.1 纯 Python wheel](https://pypi.org/project/websockets/13.1/#files) 建立连接。Mac 首次安装时下载依赖到 `deploy/go2/`，Git 会忽略该文件。离线环境可以提前把 `websockets-13.1-py3-none-any.whl` 放在该目录。Mac 和 Orin 均校验文件摘要。Orin 已具备 SDK2、NumPy 和 OpenCV 时不需要访问外网。

### 修复 Orin 缺少 unitree_sdk2py

`probe` 显示 `Orin -> Mac -> GPU -> Mac -> Orin OK` 后正常退出，说明 SSH 转发可用。它不加载 SDK2。若 `shadow` 报 `ModuleNotFoundError: No module named 'unitree_sdk2py'`，说明 Orin 上启动采集器的 Python 无法导入 SDK。旧版安装中途退出时还会显示 `Orin · DuplexNav unknown`。

先同步镜像仓库的最新提交。如果 Mac 的 `origin` 已指向镜像，执行 `git pull --ff-only`。如果指向其他远端，使用第 1 步生成的 SSH 仓库地址执行 `git pull --ff-only <SSH仓库地址> master`。随后在 **Mac 项目根目录**运行以下命令。保留转发窗口，先退出正在运行的采集器。

```bash
bash deploy/go2/mac.sh sdk &&
bash deploy/go2/mac.sh check &&
bash deploy/go2/mac.sh shadow
```

- `sdk` 包含同步和安装采集器的步骤。它先检查 `orin.env` 指定的解释器。使用默认值时，还检查 `~/.venvs/go2/bin/python`、当前 `python3`，再检查项目的私有依赖目录。如果 SDK 已安装在其他环境，可指定 `SDK_PYTHON` 的绝对路径后重跑 `install`，无需构建。Mac 的 Conda 环境不会改变 Orin 的解释器。
- Mac 将 [SDK2 源码](https://github.com/unitreerobotics/unitree_sdk2_python/tree/814556d15970dd2ecf1c9984e845ca02ab07e206)、[Cyclone DDS 0.10.5 原生库](https://github.com/eclipse-cyclonedds/cyclonedds/tree/abb064e35b6fbc79554c255ff8b371333e87b029)、[0.10.2 Python 绑定](https://pypi.org/project/cyclonedds/0.10.2/) 和构建依赖下载到 `deploy/go2/sdk-cache/`，依照 [sdk.lock](../deploy/go2/sdk.lock) 校验后通过 SSH 传输。Mac 无法访问下载站时可按清单中的文件名预填缓存。Orin 端再次校验，按需在本机编译，不依赖 Orin 联网。
- 依赖只装到 `~/.local/share/duplexnav-go2/sdk2/`，通过采集器进程的环境变量加载。普通终端直接运行 `python3 -c 'import unitree_sdk2py'` 可能仍找不到它。请用 `bash deploy/go2/mac.sh doctor` 验收。脚本保留现有配置，使用机载 OpenCV 和 NumPy，不改系统 Python、ROS 或 Foxy 的 DDS 库。
- 首次编译需要 C 编译器、make、CMake 3.16 及以上、对应 Python 的开发头文件。如果提示缺少工具或 `Python.h`，默认 Ubuntu 系统解释器可在有权限的 Orin 终端用 `sudo apt-get install build-essential cmake python3-dev` 补齐，再从 Mac 重试。若缺少 `cv2` 或 `numpy`，先核对 Jetson 预装包与解释器。缺少 `rclpy` 只影响点云显示。
- 看到 `SDK2 + OpenCV OK` 和 `Go2 collector ready` 表示安装完成并写入版本号。`ROS PointCloud2 OK` 为可选项。等终端提示输入配对码时再去网页生成，以免编译期间过期。

### 核对传感器所用网卡

Wi-Fi 地址只用于 SSH。采集器通过 `ip -j route get 192.168.123.161` 查找源地址为 `192.168.123.*` 的直连路由。这个地址仅用于选路查询，不会向它发送控制指令。路由不符合时采集器要求指定网卡。不要为此修改当前 SSH 使用的地址或路由。

在 **Orin** 的 SSH 终端里检查网卡和配置。仅排查雷达显示时需要后面的 ROS 命令。

```bash
ip -br -4 addr
ip route get 192.168.123.161
nano ~/.config/duplexnav-go2/orin.env

# 可选的点云诊断
source /opt/ros/foxy/setup.bash
source ~/.config/duplexnav-go2/orin.env
if [ -n "$UNITREE_SETUP" ]; then source "$UNITREE_SETUP"; fi
ros2 topic list -t | grep -Ei 'cloud|lidar|sportmode|wireless'
ros2 topic info "$CLOUD_TOPIC"
timeout 5 ros2 topic echo --no-arr "$CLOUD_TOPIC" | head -45
```

| 现场配置 | 如何选择 |
|---|---|
| `DDS_NIC` | 填连接机器狗内部网络的真实接口名。自动选路错误时手动指定。SDK2 使用 DDS domain 0。 |
| `UNITREE_SETUP` | 按需填写机载 ROS 工作区初始化脚本的绝对路径。脚本先加载 Foxy，再加载这里指定的设置。检查 Cyclone DDS 所绑定的网卡和 ROS domain。此文件会作为本地受信任的 shell 脚本加载。 |
| `CLOUD_TOPIC` | 默认尝试 `/utlidar/cloud`。显示雷达需要 `sensor_msgs/msg/PointCloud2` 和 float32 的 xyz。设为 `''` 可关闭点云读取。缺少点云或 ROS 时仍可运行 `check`、`shadow` 和 `drive`。 |
| `CAMERA` | 初始选择 `pinhole`，若确认视频流为鱼眼投影，可设为 `fisheye`。它是模型输入配置，不进行畸变矫正。运动前核对视频是否镜像、朝向和模型坐标。 |
| `SDK_PYTHON` | 能导入 `unitree_sdk2py`、`cv2`、`numpy` 的 Python 解释器绝对路径。 |
| `ROS_PYTHON` | 与已安装的 Foxy 匹配、可导入 `rclpy`、`sensor_msgs`、`numpy` 的解释器，默认 `/usr/bin/python3`。点云在独立进程读取。 |

原生相机通过 [SDK2 VideoClient](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/video/video_client.py) 拉取，运动状态订阅 `rt/sportmodestate` 和 `rt/lf/sportmodestate`，遥控器订阅 `rt/wirelesscontroller`。没有 ROS 图像话题不影响该相机通道。雷达依赖 [宇树 ROS 2 工作区和原生雷达话题](https://github.com/unitreerobotics/unitree_ros2)。如需启用原生雷达，请按本机型号和固件的厂商说明操作。

也可参考 [宇树 SDK2 Python 安装说明](https://github.com/unitreerobotics/unitree_sdk2_python) 管理自有环境。手动编译后将 `SDK_PYTHON` 指向该环境的 Python，按需要在 `orin.env` 中导出 `CYCLONEDDS_HOME`。

**验收读数**

- `check` 通过仅说明能采到相机与运动状态。另看 `Motion controller`、`SportModeState` 和可选的 `LiDAR source age at receipt`。MCF 固件的状态字段可能与通用 ROS 2 示例不同。点云源时龄与接收时龄只用于诊断和显示。
- 在 MCF 机身上，`check` 还尝试匹配只读模式查询的请求和回包。若回包与点云使用同一机身时钟，`LiDAR age estimate` 给出本次采样估计的时龄范围。此项只辅助排查两块板的时钟差，不修改时钟、点云时间戳或运动准入判断。
- 当 `rt/wirelesscontroller` 没有新数据时，只读页面可显示 `rt/lf/lowstate` 的 `wireless_remote` 按键值。该路径只识别本机实测的 40 字节、包头 `55 51` 格式。参见[宇树 SDK2 遥控器示例](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/wireless_controller/wireless_controller.py)。低层状态可能重复上一个无线包，按键值 0 仅表示包中没有按键。它不计入 `controller` 采样数，也不会使能运动。
- `check` 在 Orin 本地抽样 8 次，视频不落盘、不上传。相机和运动状态各至少 4 次合格即通过。`cloud=0`、`controller=0`、`calibrated=false` 都不影响结果。自检和只读模式会显示 `block=readonly`。
- `probe` 建立临时反向隧道，输出 8 次 HTTP 往返时间。它验证两段转发同时可用。真实带宽和推理负载以接入后的 JPEG 往返、帧率及过期回执为准。探测结束后临时端口释放。

## 4　只读实机接入

只读终端会显示源帧号、回执、速度估算和帧龄，按 Ctrl+C 退出。

保持终端 A 工作。在终端 B 运行以下命令。

```bash
bash deploy/go2/mac.sh shadow
```

1. 出现 `Paste single-use pairing code` 后，点击网页「配对 Orin」并复制配对码，粘贴到终端 B 后回车。输入不回显。每个码有效 180 秒，配对即失效。生成新码会替换旧码。
2. 等待页面显示「实机只读」。检查相机方向、里程计时龄、点云坐标、扇区数和链路往返。点击「运动输出已锁定」可展开详情。雷达、建议和轨迹分栏显示。未标定的回波只表示原始雷达坐标。轨迹是局部里程计记录，会漂移。
3. 选择是否启用「视觉复核」。输入清晰的导航指令，例如「沿走廊直行，在门前停下」。点击「开始推理」。建议页显示模型相对源帧的轨迹，控制器返回 `preview`。观察模型方向与实景是否相符。连续出现 `expired` 时优先排查画面时延和推理，保留只读模式。
4. 任务中可选择「提问」「沿途观察」「临时改道」「追加目标」「更改目标」。进度提问使用任务状态，看图问答与沿途观察依赖视觉服务。暂停时仍可看图提问。恢复、改道会废弃旧推理。结束任务保留取流。断开设备会释放当前连接。Go2 页使用文字指令，仿真页的语音入口独立。
5. 需要留档时，在结束前点击对话卡的下载图标，导出当前状态、最近 64 条链路事件、最近的对话、任务、局部轨迹及性能样本。JSON 不含图像或配对码，仍可能包含私密指令和位姿。工作台不会将实机取流写入历史录像库。上传的画面会在 GPU 进程和已登录浏览器中处理，只在获授权的场地启用。

## 5　链路原理与验收

| 检查点 | 预期结果 |
|---|---|
| 身份 | 控制台登录凭据留在浏览器。设备通过单次 Bearer 码访问 `/v1/go2/edge`。浏览器通过同源 `/v1/go2/watch` 查看状态，`/v1/go2/action` 发出有版本的操作。一次只接受一台设备。 |
| 传输 | 每次请求附一帧 JPEG、单调时钟、序号、遥测和上次回执，收到应答再发新帧。通常每 160 ms 采一帧。接到新轨迹后，下一帧可在已有执行回执时提前采集，间隔至少 90 ms。上一轮往返低于 120 ms 且还有上一帧的推理未完成时，网关最多等 35 ms 再检查结果和控制权。原生图像最大宽度 800，单帧不超过 166 KiB。雷达只发 36 个方向的最近水平距离。 |
| 推理 | 使用当前指令与相机图像请求 [LightNav VLN-CE](https://github.com/lightorigins/LightNav-0.5/blob/main/docs/DEPLOYMENT.md)。同时最多一次导航预测，不堆积视频帧。平台复用任务调度、记忆、观察和停止复核。真实位姿和点云不作为模型输入。 |
| 停止 | 模型 STOP 立即撤销后续运动。启用复核时，视觉回答肯定且置信度至少 0.7 才接受该阶段。无法确认时暂停。模型建议到达仍需人核实。 |
| 接管 | 当前控制页隐藏、断开、心跳超过 1.8 秒，或视频超过 750 ms 未更新，会暂停并撤销后续建议。其他已登录页面可以暂停或结束，恢复需重新满足条件。Web 暂停有链路延迟。 |
| 数据质量 | 先在只读状态进行断网、关页、暂停、恢复和新旧任务切换测试。确认画面过期有提示，断线后不自动续跑，切换任务后旧建议不能执行。真实现场的抖动、延迟和盲区需独立验收。 |

在镜像根目录可重复以下测试，不连接机器人。

```bash
bash scripts/go2.sh smoke
source scripts/env.sh
.local/envs/core/bin/python -m pytest -q tests/test_go2.py tests/test_velocity.py
```

`smoke` 使用独立网关和登录密钥、真实 LightNav 服务、采集器的回放源及 Home10 #288 存档。可用 `GO2_FRAMES` 指向其他含小尺寸 JPEG 的目录。测试预期首个预测给出可预览轨迹。它检查配对、上传、回执、隐藏、恢复和结束。浏览器回归可在没有实机或配对中的用户使用工作台时运行 `DUPLEX_GO2_DEMO=1 bash scripts/webcheck.sh go2`。需要 ABotN 演练存档及视觉服务。

## 6　实机控制

保持终端 A 的隧道开启。如果有只读会话，先在网页结束任务、断开设备。在 Mac 项目根目录执行以下命令。

```bash
bash deploy/go2/mac.sh drive
```

1. 看到 `Paste single-use pairing code` 后，在网页点「配对 Orin」，将新码粘贴到终端。无需输入 `GO2 LIVE` 或编辑配置。
2. 页面显示「实机控制」后，输入导航指令，点击「开始导航」并确认。配对本身不会发送运动请求。展开「运动与遥测」可以查看运动模式、请求速度和回执。
3. 确保场地平整、周围无人且无障碍，保留独立停车手段。可参考[宇树运动示例](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/example/go2/high_level/go2_sport_client.py)。网页暂停有网络延迟。**本程序不会根据雷达回波、手柄按键或摇杆状态停车。** 机器狗自身的遥控和固件行为取决于现场设备。

### 速度与停止

[SDK2 的 SportClient.Move](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/unitree_sdk2py/go2/sport/sport_client.py) 接收 `vx`、`vy`、`vyaw`。Orin 根据相机源帧和最新里程计跟踪模型轨迹，约 25 Hz 调用 `Move(vx, 0.0, vyaw)`。终端和 Mac 网页入口共用以下默认值，横向速度固定为 0。

| 动作 | 前进速度 | 转向角速度 |
|---|---:|---:|
| 直行或轻微调整方向 | 0.30 m/s | 按航向偏差计算，最高 ±0.30 rad/s |
| 行进转向达到限速，或剩余前视距离不足 18 cm | 0.25 m/s，接近末端继续减速 | 最高 ±0.30 rad/s |
| 原地转向 | 0 | 最高 ±0.50 rad/s |

前进和转向参数参考宇树的 [Python SDK2 示例](https://github.com/unitreerobotics/unitree_sdk2_python/blob/814556d15970dd2ecf1c9984e845ca02ab07e206/example/go2/high_level/go2_sport_client.py)和 [ROS 2 示例](https://github.com/unitreerobotics/unitree_ros2/blob/master/example/src/src/go2/go2_sport_client.cpp)。这些数值是程序请求值，实际响应请看网页「实测速度」和现场位移。

机器人接近中间点时，跟踪器沿当前预测轨迹向前选取约 18 cm 外的点。若只剩下较短的一段，跟踪末点。距末点不足 10 cm 时按距离减速，进入 4.5 cm 范围后停止前进。航向偏差超过约 24° 时优先原地对齐。先转后走的轨迹只执行起始转向，再根据新画面更新建议。程序不主动站起或切换控制器。

首次发送速度前先请求停止。暂停、断链、状态异常或轨迹过期时撤销输出，活动控制器调用 `StopMove()`。如果出现 `Local interlock latched`，查看终端和网页事件，处理故障后重新配对。`Move` 使用无回包请求，「已发速度请求」只表示调用成功。请现场确认实际运动和停车。

| 程序核对项 | 行为 |
|---|---|
| 连接与相机 | 应答和相机采集距今均小于 400 ms，源建议帧小于 850 ms。速度授权窗口为 140 ms。这些时间窗无法保证物理停车距离。 |
| 运动状态 | 使用最近 250 ms 内的状态和有效位姿。相对源位姿位移至多 0.20 m、偏航变化至多 0.40 rad。 |
| 固件差异 | 默认按[宇树 ROS 2 状态字段](https://github.com/unitreerobotics/unitree_ros2#state-acquisition)识别错误码为零的站立、平衡站立与行走模式（0、1、3）。若收到 `mode=0, error_code=100`，会额外执行只读 `CheckMode()`，仅在 400 ms 内确认 `form="0", name="mcf"` 时按[社区记录的 MCF FreeWalk 映射](https://legion1581.github.io/unitree_webrtc_sdk/go2/sport/#current-motion-mode)处理。 |

### 可选设置与旧版升级

在 Mac 更新项目后，先断开旧会话，再运行 `bash deploy/go2/mac.sh install`。查看输出中的「Go2 限速」，重新连接后生效。没有配置文件时直接使用上述默认值。

安装会保留 Orin 的 `~/.config/duplexnav-go2/safety.json`。如果输出仍为 0.08 m/s 和 0.18 rad/s，编辑文件中的 `safety.speed_m_s` 和 `safety.yaw_rad_s`，分别改为 0.30 和 0.50，或只删除这两个键以跟随默认值。保留其他现场设置，重启采集器即可。参见[精简样例](../deploy/go2/safety.example.json)。这两个值必须为正，分别不超过 0.30 m/s 和 0.50 rad/s。较低的自定义限速也会约束慢行和行进转向。可选的 `safety.controller` 和 `safety.mode` 仍然生效。

旧版文件中的 `stopping_tested`、`safety.deadman_mask`、`safety.clearance_m` 不再使用。已有完整雷达标定只影响网页坐标显示。缺失或未填完时按原始坐标显示，无需测量安装高度或填写高度范围。

## 7　退出和排查

现场先用独立方式确保机器狗已停稳。点击「结束」和「断开设备」，退出终端 B 采集器，再关闭终端 A 隧道。需要释放 GPU 时，在确认没有其他任务使用这些服务后运行 `bash scripts/stack.sh down nav vision console`。

| 现象 | 排查 |
|---|---|
| `Could not resolve hostname gpu-nav` | Mac 上没有可用的同名 SSH 别名。用实际地址重新生成克隆命令。如果已有仓库，确认 `git remote -v` 后用 `git remote set-url origin <正确的SSH仓库地址>` 修正地址。 |
| 开 VPN 后无法 SSH 到 Orin | 在 Mac 执行 `route -n get <Orin地址>`，检查局域网是否可达及子网是否与 VPN 冲突。由管理员确认允许的局域网访问方式。 |
| `Address already in use` | 在 Mac 用 `lsof -nP -iTCP:7861 -sTCP:LISTEN` 查已有转发。在 Orin 用 `ss -ltn` 检查 17861。仅关闭自己确认已结束的会话。 |
| `remote port forwarding failed` 或登录成功但 `probe` 失败 | 先确认终端 A 存活、镜像内 `status` 正常，排查跳板机、转发授权和端口绑定。能 SSH 登录只说明命令通道可用。 |
| 相机失败或状态为空 | 确认内部网卡、SDK 解释器、服务运行情况、固件和 DDS 设置，分别检查 JPEG 字节与运动状态。 |
| 没有点云、坐标不符或扇区缺失 | 仅影响雷达显示。按需检查雷达电源、话题、ROS 工作区、QoS 和点云时间。 |
| 无法开始、输出锁定或推理暂停 | 展开详情和事件，检查 nav 服务、画面时龄、权限、传感器与回执。排查后人工恢复或重新配对。不要调整超时来掩盖传感器或链路故障。 |
