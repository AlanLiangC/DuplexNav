# DuplexNav

在 XVI NavBench Home10 中运行 G1+，通过浏览器观察第一视角，边走边问、暂停、改道、追加目标和恢复任务。每局保留指令、决策、控制回执、视觉证据、SDK 原始评分和录像。

[上手与重建](docs/operations.md) · [实验与局限](docs/results/README.md) · [产物索引](artifacts/README.md) · [设计动机](docs/tasks/motivation.md) · [实施记录](docs/tasks/code_plan.md)

## 打开这台服务器的工作台

在项目根目录运行。`status` 只探测，`up` 会按需启动缺少的服务。已运行的模型会复用。服务器只监听回环地址。文字交互只需导航、视觉与工作台，选择空间策略时需要加上 `depth`。

```bash
bash scripts/stack.sh status
bash scripts/stack.sh up nav vision console
bash scripts/console.sh url
```

将服务器 **TCP 7861** 转发到浏览器电脑的 **127.0.0.1:7861**。可以用 IDE 端口转发，也可以在浏览器电脑执行 `ssh -N -L 7861:127.0.0.1:7861 用户名@GPU主机`。打开终端打印的私有链接，登录后地址栏会移除密钥。请勿将链接、`.local/console.key` 或语音日志发给别人。只打开 [工作台](http://127.0.0.1:7861/) 也能进入手动登录页。

1. 打开「交互实验」，选择 **[#288](http://127.0.0.1:7861/#n=288)**。可直接点「开始导航」，也可先在对话框输入「等一下」并回车，预览后点「载入并暂停」。等系统收到 G1+ 首帧。此时尚未行走，最多等 75 秒。
2. 用文字问「记得我们从哪儿出发吗？」，再输入「顺便留意门边的开关」「继续刚才的任务」。全屏时按 `/` 打开输入框，`Enter` 发送，`Shift+Enter` 换行。观察任务图、画面和回执，点击回答下方的帧号查看证据。运动中的暂停先收到回执，到动作边界才真正暂停。
3. 在 **[#235](http://127.0.0.1:7861/#n=235)** 出发前输入「去电视机旁边，然后回到起点」。检查阶段再确认。可以手动指定提问、观察、追加、改道或更改目标。改动只在交互实验生效，原 SDK 仍按原任务评分。模型可能认错物体或无法返程。
4. 在 **[#341](http://127.0.0.1:7861/#n=341)** 途中试「等一下，先回门口」「继续刚才的任务」。在运行记录挑选同一题的对照与交互实验，查看任务图中的起点、中断点、阶段证据和逐局成绩。点击时间线跳转录像，进入「结果对比」同步回放两次运行。

整个流程可以只用键盘。语音为可选通道，`bash scripts/stack.sh up` 可以补齐全部服务。另一浏览器可只读观察，交互控制端失联后触发暂停，独立评测继续运行。

**停止项目并释放显存**。先用 `bash scripts/kill.sh --dry-run` 查看本项目进程和各卡占用，执行 `bash scripts/kill.sh` 停止服务、仿真、批跑及其子进程。进行中的任务也会中断。详见[停止与显存核对](docs/operations.md#停止与显存核对)。

登录后可直接[回放 #288 的文字改道](http://127.0.0.1:7861/#n=288&run=20261227-082037-dcdb9f70)。机器人收到「过去看看」，再次确认门边开关后恢复原任务，SDK 得分 1/1。在「任务图」点击帧号，选择「双帧对照」核对模型标记。复测靠近距离需要 `depth` 服务。

[出发前指令预览](artifacts/verification/web/opening.png) · [全屏文字交互](artifacts/verification/web/fullscreen-text.png) · [窄屏版](artifacts/verification/web/fullscreen-text-mobile.png) · [观察与近景对照](artifacts/verification/web/delivery/evidence-pair.png)

## 已完成的 Home10 对照

开放开发集 `home10_dev_20261222_reviewed400_v9`，官方本地 G1+ 执行器和评分器，种子 42，路径前缀 0.55 m。不同任务有不同的可得分单元数。

| 策略 | 完整成功 | 成功率 | 累计得分 |
|---|---:|---:|---:|
| LightNav 决策帧 | 15 / 400 | 3.75% | 76 / 570 |
| LightNav 加进度帧 | 28 / 400 | 7.00% | 69 / 570 |
| DuplexNav 监督与记忆 | 102 / 400 | 25.50% | 173 / 570 |

三组均有 400 条评分，原始结果在 `artifacts/runs/home10_eval/`。这组 DuplexNav 在回溯类完整成功 **0/24**。新增 `duplex_spatial` 用单目 RGB 估计相对运动和局部空间，单独记录实验。网页默认使用 `duplex`。开发集结果不能外推到隐藏测试或实机。

以上成绩来自三组冻结代码。附加的空间策略、停止条件和文字回访试验已停止，保留[逐次运行清单](artifacts/inventory.csv)。其中空间策略已评分 229/400，未纳入正式对照。复核原成绩请使用各运行的 `source/` 和 `manifest.json`。

## 运行与复核

```bash
# 同一起点的两种模式，运行目录自动分配唯一 ID
bash scripts/bench.sh run --profile duplex --episodes 288 --gpus 0
bash scripts/bench.sh run --mode duplex_lab --profile duplex --episodes 341 \
  --script configs/interventions/341.json --gpus 0

# 从原始记录独立复核三组结果，输出存入 verification
source scripts/env.sh
"$DUPLEX_LOCAL/envs/core/bin/python" -m evaluation.compare \
  artifacts/runs/home10_eval/h10-{lightnav,progress,duplex}-055-s42 \
  --out artifacts/verification/home10
```

当前工作空间已配置模型、数据与授权环境。新机器请先按[部署说明](docs/operations.md)配置驱动、项目空间与许可。下载、虚拟环境和缓存默认放入 `.local/`。数据、权重、授权文件和运行产物均不随 Git 分发。

## 代码入口

| 目录 | 职责 |
|---|---|
| [adapters/xvi](adapters/xvi) | 隔离策略进程，读取允许的 RGB 观测，提交受限动作，在 SDK 侧导出结果 |
| [runtime](runtime) · [contracts](contracts) | 单写者调度、目标版本、动作票据、暂停边界、脚本和请求校验 |
| [brain](brain) · [memory](memory) | 意图路由、AmphionLive、复核转写、视觉问答、条件观察、本局证据与日志 |
| [nav](nav) | LightNav 会话、路径适配、停止复核、可选单目几何与返程 |
| [evaluation](evaluation) | 分片、重试、结果校验、配对统计和仅供调试的网格诊断 |
| [gateway](gateway) · [web](web) | FastAPI、鉴权、控制租约、WebRTC、音频流、React 工作台 |
| [scripts](scripts) · [configs](configs) | 依赖和模型锁、数据校验、服务管理、实验及浏览器验收 |
| [tests](tests) · [web/tests](web/tests) | 并发、协议、故障注入和真实仿真回归 |
