# 本机产物索引

[返回项目](../README.md) · [完整运行清单](inventory.csv) · [实验结论](../docs/results/README.md) · [逐项核验](../docs/results/home10.md) · [复现命令](../docs/operations.md)

这里的链接指向这台 GPU 主机的项目存储。除本说明外，运行数据、权重、预览、截图和原始记录均不随 Git 传输。`inventory.csv` 收录含有 DuplexNav `manifest.json` 的主运行、隔离测试、重建测试和复跑目录。`ended` 表示交互提前结束，仍可按目录检查原因。`running` 表示清单生成时尚未结束。请勿将不同模式、开发批次和重跑的成功数合并计算。

## ABotN-Bench

[固定 9 局](runs/abotn/abotn-pointnav-smoke-9/) · [逐局 CSV](runs/abotn/abotn-pointnav-smoke-9/results.csv) · [分集汇总](runs/abotn/abotn-pointnav-smoke-9/analysis.json) · [浏览器单局](runs/abotn/web-78a241195e34/) · [计分与复算](../docs/results/abotn.md)

每个 `runs/abotn/<运行 ID>/<分集>/<场景>/<任务>/` 目录保存官方 `result.json`、前视 `playback.mp4`、执行位姿 `trajectory.csv`、请求与动作 `decisions.jsonl` 和运行时事件 `events.jsonl`。视频按 5 FPS 编排，含起始帧和每步执行后的帧。仅核验通过的批次可从 ABotN 页面下载。

## Home10 主对照

| 运行 | 固定条件 | 产物 |
|---|---|---|
| [h10-lightnav-055-s42](runs/home10_eval/h10-lightnav-055-s42/) | LightNav，仅决策帧 | [报告](runs/home10_eval/h10-lightnav-055-s42/report.html) · [原始结果](runs/home10_eval/h10-lightnav-055-s42/results.csv) · [失败](runs/home10_eval/h10-lightnav-055-s42/failures.csv) |
| [h10-progress-055-s42](runs/home10_eval/h10-progress-055-s42/) | 加入空指令进度帧缓存 | [报告](runs/home10_eval/h10-progress-055-s42/report.html) · [原始结果](runs/home10_eval/h10-progress-055-s42/results.csv) · [失败](runs/home10_eval/h10-progress-055-s42/failures.csv) |
| [h10-duplex-055-s42](runs/home10_eval/h10-duplex-055-s42/) | 阶段、视觉复核、记忆与停滞处理 | [报告](runs/home10_eval/h10-duplex-055-s42/report.html) · [原始结果](runs/home10_eval/h10-duplex-055-s42/results.csv) · [失败](runs/home10_eval/h10-duplex-055-s42/failures.csv) |

附加实验已停止，未加入上表。清单中的 `aborted` 包括运行中断及尚未开始就取消的批次。完整结果和已结束任务不会被未完成尝试覆盖。

- [单目空间策略](runs/home10_eval/h10-spatial-055-s42/execution.csv)共选择 400 局，已评分 229 局，中断 11 局，未运行 160 局。
- 三组停止条件各选 108 局。整句、分阶段、复核分别已评分 58、54、38 局。题目覆盖不同，未比较成功率。
- [后续文字回访](verification/visit-trials-v26/trials.csv)已评分 5/14。门口探索的开发试验另见清单中 `spatial-rooms-*`。代码中的 `--room-search` 默认关闭。

每个运行根目录包括已冻结的 `source/`、`manifest.json`、`status.json` 和选择范围。`episodes/0235/attempts/0001/` 表示第 235 题的首次尝试。`current.json` 指明对外发布的尝试。可从工作台的「运行记录」检索运行名称、打开逐题结果及下载报告。设备端查看 HTML 受到浏览器文件读取限制时，请从已登录的工作台打开回放。

- 评分与覆盖见 `summary.json`、`results.csv`、`analysis.json`、`execution.csv`、`attempts.csv`、`failures.csv`、`timing.csv`。未运行、未评分、重试和已完成分别统计。
- 逐局示例 [#235](runs/home10_eval/h10-duplex-055-s42/episodes/0235/attempts/0001/) 内有 `events.jsonl`、`episode.sqlite`、`decisions.jsonl`、`metrics.json`、`trajectory.csv`、`playback.mp4`、`frames/`。事件使用仿真步、观测编号和单调时钟。地图与事后轨迹仅供离线诊断。
- [逐题对照](verification/home10/episodes.csv)和[配对置信区间](verification/home10/comparison.json)由 `evaluation.compare` 生成。[归档校验](verification/archive/integrity.json)和[逐文件散列](verification/archive/checksums.csv)来自 `evaluation.archive`，包含全部视频帧解码。[进度帧核验](verification/audit/)含每局采样空档与相邻物理位移。
- [原会话恢复](runs/home10_eval/h10-lightnav-055-s42/episodes/0029/attempts/0001/recovery.json)与两条终止边界记录 [#056](runs/home10_eval/h10-duplex-055-s42/episodes/0056/events.jsonl)、[#358](runs/home10_eval/h10-duplex-055-s42/episodes/0358/events.jsonl)均保留。`verification/integrity/` 是加入终止拒绝检查前的初检，最终核验在 `verification/archive/`。

## 任务、交互与扩展

| 内容 | 本机文件 |
|---|---|
| 数据和 SDK 检查 | [归档校验](verification/catalog.log) · [doctor](verification/doctor.log) · [官方任务列表](verification/tasks.csv) · [只读网格连通性](verification/connectivity.json) |
| 工厂直接接入 | [上游随机策略 10 局](verification/random10/) · [LightNav 单局](verification/sdk-lightnav-1/) |
| 网页手动复现 | [出发前换目标](runs/duplex_lab/20261227-073824-1972571c/) · [全屏文字](runs/duplex_lab/20261227-074326-9e395700/) · [报告后临时改道](runs/duplex_lab/20261227-075404-72c609bb/) · [移动与桌面截图](verification/web/) |
| 文字回访 | [双帧定位](verification/web/delivery/evidence-pair.png) · [#288 回放与评分](runs/duplex_lab/20261227-082037-dcdb9f70/) · [14 局脚本](verification/visit-trials-v25/trials.csv) |
| 同任务插话 | [按组结果](verification/interactions/results.json) · [逐条回执](verification/interactions/turns.csv) · [对照、文字、录音及浏览器各局](runs/duplex_lab/) |
| 路径与恢复 | [42 局汇总](verification/lab-sweep-s42/results.json) · [逐局](verification/lab-sweep-s42/trials.csv) · [每次暂停](verification/lab-sweep-s42/holds.csv) |
| 观察策略 | [六个固定样本的敏感度](verification/sensitivity/comparison.json) |
| 停止验证 | [三套停止条件与 108 题清单](verification/stopping-s42/plan.json) · [整句](runs/home10_eval/stop-direct-s42/) · [分阶段](runs/home10_eval/stop-staged-s42/) · [视觉复核](runs/home10_eval/stop-verified-s42/) |
| 单目空间导航 | [调试划分](verification/spatial/panels.json) · [小组成绩](verification/spatial/panels.csv) · [多帧重定位误差](verification/relocalization-s42/frames.csv) |
| 文本追加返程 | [P6 与 P7 的六个起点](verification/return-trials-s42/trials.csv) · [P12 完成返程 4/6](verification/return-trials-p12/trials.csv) |
| 机器与模型 | [设备](verification/hardware.csv) · [权重检查](verification/model-hashes.json) · [导航探针](verification/probe-nav.json) · [视觉探针](verification/probe-vision.json) |
| 可选音频 | [原生桥测试](verification/amphion_bridge.log) · [中文离线复核](verification/mandarin-s42/results.json) · [连续输入](verification/conversation-adaptive.json) · [共载指标](verification/soak-immediate/summary.json) · [逐次送达](verification/voice-delivery/delivery.json) |
| 独立环境 | [同机重建](verification/rebuild/) · [三局 SDK 复跑](verification/rebuild/runs/home10_eval/rebuild-composite/) · [冻结条件复跑](verification/repeat/home10_eval/repeat-duplex/) · [故障隔离网关](verification/isolated/) |

## 更新本机清单

在仓库根目录执行。清单记录每次运行的位置、状态、已评分分母、配置摘要与清单文件散列，不会复制视频或对话。真实性和完整性检查需另外运行 `evaluation.archive`。

```bash
source scripts/env.sh
"$DUPLEX_LOCAL/envs/core/bin/python" scripts/inventory.py
```

