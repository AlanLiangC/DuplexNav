# ABotN-Bench 闭环验证

[工作台入口](../../README.md#打开这台服务器的工作台) · [环境与启动](../operations.md#运行-abotn-bench) · [执行链路](../architecture.md#abotn-bench-执行链路) · [逐局 CSV](abotn-episodes.csv) · [本机运行目录](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/)

2026-12-28 使用 DuplexNav 的 `duplex_pointnav` 策略，按分集各取固定的第 1–3 条任务。每局从官方初始位姿出发，用实际渲染图像请求 LightNav，根据预测移动后再渲染，直到官方评测器终止并计分。另从浏览器提交了 POIBench 第 4 条任务，单独归档。

**验证范围**共 10 局、3 个场景。全部 628 条任务已核对标注、ID、起终点、POI 名称和地图及场景文件是否存在。下表只报告固定 9 局的实跑结果，每个分集只覆盖一个场景，不能据此估计全量成功率。

| 分集与本机官方汇总 | 可选任务 / 场景 | 本批成功 | 平均 SPL | 碰撞计数 | 决策 | 回放帧 | 单局耗时之和 |
|---|---:|---:|---:|---:|---:|---:|---:|
| [PointBench 室外](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/outdoor/eval_summary.json) | 225 / 15 | 3 / 3 | 80.52% | 0 | 142 | 145 | 58.18 s |
| [PointBench 室内](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/indoor/eval_summary.json) | 240 / 16 | 3 / 3 | 100.00% | 0 | 30 | 33 | 8.33 s |
| [POIBench](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/poi/eval_summary.json) | 163 / 11 | 3 / 3 | 100.00% | 0 | 53 | 56 | 20.41 s |

三个分集共享部分室外场景，共 38 个不同场景。目录内按 `场景名/traj_*.json` 的字典序从 1 编号，PointBench 的第 3 条在本批是 `traj_10`。查看任务身份时以 [manifest.json](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/manifest.json) 中的分集、场景、任务和标注摘要为准。

## 输入与计分

- **模型输入**为当前前视 RGB、当前机器人坐标系的目标位置和本局 LightNav 视觉历史。POIBench 沿用 AL_Walker 的目标条件，已知商户入口的相对坐标。商户名用于检索和核验。本次未测试仅凭店名寻找入口的能力。
- **执行**使用 LightNav 0.5 的 PointNav 提示，针孔相机，单次预测路径按弧长最多执行 0.55 m，每局最多 100 步。复用 DuplexNav 的动作票据、记忆和日志。全程无人工干预，未调用 Home10 的视觉监督、语音或 G1+ 物理仿真。
- **PointBench** 采用官方 `sr_new` 和 `spl_new`。终点误差需在 0.5 m 以内，室外路径碰撞少于 3 次，室内需零碰撞。地图膨胀分别为 0.5 m 和 0.2 m。即使原始 `success` 为真，超过碰撞预算仍计失败。
- **POIBench** 采用官方 `success_rate` 和 `spl`，地图膨胀 0.5 m，入口到达半径 2 m。`hard` 模式下区域外碰撞立即失败，区域内按官方规则豁免。本批 3 局的豁免次数也均为 0。
- **SPL** 衡量成功与路径效率。每局由对应的官方评测器计算，失败局计零。三个分集分别汇总，保留原始评分，未并入 Home10 对照。

## 用时与回放

固定 9 局共 225 次决策，行进 117.91 m。在 L40S 上用 GPU 0 串行渲染，GPU 7 的 LightNav 已就绪。按 [逐局记录](abotn-episodes.csv) 求和耗时 86.92 s，包含单局渲染、推理、日志与编码，未计入批次共享的进程启动、地图准备和最终复核。以下分位数对这 9 局的全部样本合并统计。

| 记录 | 样本数 | P50 | P95 |
|---|---:|---:|---:|
| `decisions.jsonl` 中的 LightNav 请求 `nav_ms` | 225 | 176.4 ms | 203.7 ms |
| `trajectory.csv` 中的三视图渲染与传输 `render_ms` | 234 | 86.5 ms | 209.0 ms |

**录像按 5 FPS 展示离散步骤**。每局保存起始帧及每次执行后的前视帧，9 段视频共解码出 234 帧。相邻帧固定间隔 0.2 s，推理和场景加载等待不会体现在画面里。实际等待请查上述日志。Home10 录像使用另一套时间基准。

登录本机工作台后，选择顶部「ABotN」并在右上方切换批次。可搜索商户、场景和编号，拖动进度条查看同步轨迹，下载影片、评分、轨迹、决策与事件记录。

| 样例 | 工作台 | 本机文件 |
|---|---|---|
| 室外第 3 条，92 步 | [同步轨迹](http://127.0.0.1:7861/#page=abotn&batch=abotn-pointnav-smoke-9&track=outdoor&case=3) | [MP4](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/outdoor/20260212160022/traj_10/playback.mp4) |
| 室内第 2 条，14 步 | [同步轨迹](http://127.0.0.1:7861/#page=abotn&batch=abotn-pointnav-smoke-9&track=indoor&case=2) | [MP4](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/indoor/0802_840243/traj_1/playback.mp4) |
| 麦当劳，16 步 | [同步轨迹](http://127.0.0.1:7861/#page=abotn&batch=abotn-pointnav-smoke-9&track=poi&case=1) | [MP4](../../artifacts/runs/abotn/abotn-pointnav-smoke-9/poi/20260212121852/traj_0/playback.mp4) |
| 浏览器另发起的 YESFASHION逸丝风尚，23 步 | [同步轨迹](http://127.0.0.1:7861/#page=abotn&batch=web-78a241195e34&track=poi&case=4) | [MP4](../../artifacts/runs/abotn/web-78a241195e34/poi/20260212121852/traj_3/playback.mp4) |

浏览器单局 [web-78a241195e34](../../artifacts/runs/abotn/web-78a241195e34/results.csv) 通过工作台提交并完成评分，终点距离 1.95 m、碰撞 0 次、SPL 76.39%，另存 24 帧。[桌面回放](../../artifacts/verification/web/abotn-poi.png) · [手机回放](../../artifacts/verification/web/abotn-mobile.png) · [单局结果](../../artifacts/verification/web/abotn-live.png)

## 复算与续跑

```bash
# 复算已完成的批次，无需 GPU 或在线模型
bash scripts/bench.sh abotn report --name abotn-pointnav-smoke-9
bash scripts/bench.sh abotn report --name web-78a241195e34

# 同一套本机归档的浏览器回放回归
bash scripts/webcheck.sh abotn
```

[运行器](../../evaluation/abotn.py)核对任务清单、冻结源码和本机上游评测器摘要，逐局解码视频，检查动作、终帧、事件序号和目标相对坐标。位移检查使用相机旋转矩阵的水平分量，保留初始俯仰和侧倾的影响。最后调用官方 `analyze_and_report` 并比对局数、成功率和 SPL。`report` 重建分集汇总、`analysis.json` 和 `results.csv`，不改写原始单局记录。

单局在 `attempts/` 下完成评分与录像编码后发布。`resume` 要求当前策略和评测源码与快照一致，会先核验已发布记录，仅重跑缺失任务。已对固定 9 局执行一次续跑及复算，前后 `results.csv`、渲染日志和 9 段 MP4 的 SHA-256 均保持一致。
