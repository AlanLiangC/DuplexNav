"""Publish small aggregate tables from audited, completed runs. No raw data or secrets."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path

from evaluation.reports import csv_file

PROFILES = {
    "lightnav": "LightNav",
    "lightnav_progress": "加进度帧",
    "duplex": "DuplexNav",
    "duplex_spatial": "空间策略",
}
FAMILIES = dict(
    single="单目标",
    multi="多目标",
    instruction_following="指令跟随",
    backtracking="回溯",
    abstract="需求驱动",
    all_region="全区域",
)
REASONS = dict(
    stall_timeout="停滞超时",
    model_stop_outside_final_region="停在终点区域外",
    ordered_stages_incomplete="阶段未按序完成",
    missing_required_objects="覆盖不足",
    fall_fail_roll_pitch="横滚或俯仰跌倒",
    fall_fail_root_z_drop="高度跌落",
    head_only_timeout="仅动头超时",
    step_timeout="控制步超时",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def table(headers, rows):
    def line(cells):
        if len(cells) != len(headers):
            raise ValueError("wrong column count")
        return "| " + " | ".join(str(x).replace("|", r"\|") for x in cells) + " |"

    return "\n".join(
        [line(headers), line(["---", *(["---:"] * (len(headers) - 1))]), *(line(x) for x in rows)]
    )


def percent(x):
    return f"{x:.2%}" if x is not None else "N/A"


def delta(x):
    return f"{x * 100:+.2f}" if x is not None else "N/A"


def interval(x):
    return " ～ ".join(delta(y) for y in x) if x else "N/A"


def fmt(x):
    return f"{x:.2f}" if x is not None else "N/A"


def latency(d):
    if not d.get("n"):
        return "—"
    return f"{d['p50']:.1f} / {d['p95']:.1f}"


def write(out, file, text):
    out.mkdir(parents=True, exist_ok=True)
    (out / file).write_text("\n\n".join(text).strip() + "\n", encoding="utf-8")


def ensure(condition, message):
    if not condition:
        raise ValueError(message)


def verified(root, comparison, archive_dirs, *, stopping=None):
    """Refuse partial, inconsistent or mixed-up inputs before generating a headline."""
    expected = sorted(stopping["ids"]) if stopping else list(range(1, 401))
    n_tasks = len(expected)
    ensure(n_tasks and n_tasks == len(set(expected)), "unexpected trial IDs")
    result = read(comparison / "comparison.json")
    rows = csv_rows(comparison / "episodes.csv")
    runs = result["runs"]
    selected = {r["run"] for r in rows}
    ensure(selected == set(runs), "episode tables and comparisons differ")
    checks, verified_rows, sessions = {}, {}, set()
    for archive in archive_dirs:
        for name, info in read(archive / "integrity.json").items():
            if name not in runs:
                continue
            ensure(
                name not in checks
                and info["decode"]
                and not info["errors"]
                and info["verified"] == n_tasks,
                f"incomplete archive for {name}",
            )
            checks[name] = info
        for row in csv_rows(archive / "checksums.csv"):
            if row["run"] not in runs:
                continue
            k = (row["run"], int(row["number"]))
            ensure(
                k not in verified_rows and row["ok"] == "True" and row["session"] not in sessions,
                f"missing, duplicate or invalid session {k}",
            )
            sessions.add(row["session"])
            verified_rows[k] = row
    ensure(set(checks) == selected and len(verified_rows) == n_tasks * len(selected), "missing archive")
    profiles, tasks = {}, {}
    for name, info in runs.items():
        arm = info["stop_rule"] if stopping else info["profile"]
        ensure(arm not in profiles and info["profile"] in PROFILES, "duplicate/unknown profile")
        profiles[arm] = name
        m = root / name / "manifest.json"
        ensure(
            hashlib.sha256(m.read_bytes()).hexdigest() == checks[name]["manifest_sha256"],
            f"{name} manifest changed",
        )
        manifest = read(m)
        s = manifest["spec"]
        if stopping:
            ensure(
                arm in stopping["runs"]
                and s.get("stop_rule", "verified") == arm
                and info["profile"] == "duplex"
                and stopping["runs"][arm]
                == dict(config=manifest["config_sha256"], source=manifest["source_sha256"], run_id=name),
                "mismatched stop policy",
            )
        ensure(
            s["mode"] == "home10_eval"
            and not s["interventions"]
            and not s.get("opening")
            and s["seed"] == info["seed"]
            and s["policy_profile"] == info["profile"]
            and sorted(s["episode_ids"]) == expected
            and info["source_sha256"] == manifest["source_sha256"] == checks[name]["source_sha256"]
            and info["status"] == "completed"
            and info["micro"]["scored"] == n_tasks,
            f"invalid benchmark {name}",
        )
        ensure(
            info["checks"]["command_events"] == 0 and info["checks"]["replay_match"] == n_tasks,
            f"{name} has commands or mismatched replay",
        )
        batch = [r for r in rows if r["run"] == name]
        ensure(sorted(int(r["number"]) for r in batch) == expected, "missing or duplicated tasks")
        for r in batch:
            n = int(r["number"])
            key = (r["scene"], r["family"], r["sdk_id"], r["possible"])
            ensure(tasks.setdefault(n, key) == key, f"mismatching identity #{n}")
            original = verified_rows[name, n]
            ensure(
                r["status"] == "completed"
                and r["replay_match"] == "True"
                and r["steps"] == original["steps"]
                and r["actions"] == original["submitted"]
                and r["attempts"] == original["attempt"],
                f"mismatching receipts for {name} #{n}",
            )
            r["archive_warning"] = original["warning"]
        for field, col in [("successful", "success"), ("earned", "earned"), ("possible", "possible")]:
            ensure(sum(int(row[col]) for row in batch) == info["micro"][field], f"incorrect {field}")
    if stopping:
        ensure(set(profiles) == set(stopping["runs"]), "missing stop arm")
    return result, checks, rows


def home10(root, v, out, comparison, archives):
    result, checks, rows = verified(root, comparison, archives)
    runs = result["runs"]
    labels = {name: PROFILES[info["profile"]] for name, info in runs.items()}
    refs = list(runs.values())
    ensure(
        len({(r["seed"], r["arc_limit_m"], r["release"], r["dataset"], r["sdk"]) for r in refs}) == 1,
        "incompatible setups",
    )
    first = refs[0]
    for r in refs:
        ensure(
            set(r["by_family"]) == set(FAMILIES) and set(r["by_scene"]) == set(first["by_scene"]),
            "missing family or scene",
        )
    lines = [
        "# Home10 逐项核验",
        f"`{first['release']}`，本地 SDK `{first['sdk']}`，种子 {first['seed']}，轨迹上限 {first['arc_limit_m']} m。"
        "四舍五入保留两位小数。点击运行名称可查看本机原始目录。逐局数据见 [episodes.csv](episodes.csv)。",
        "## 覆盖与得分",
        table(
            ["方案", "有效 / 选择", "完整成功", "微平均 SR", "六类宏平均 SR", "得分", "得分率", "重试"],
            [
                [
                    f"[{labels[k]}](../../artifacts/runs/home10_eval/{k}/)",
                    f"{m['scored']} / {m['selected']}",
                    m["successful"],
                    percent(m["sr"]),
                    percent(t["macro_sr"]),
                    f"{m['earned']} / {m['possible']}",
                    percent(m["score_fraction"]),
                    t["retries"],
                ]
                for k, t in runs.items()
                for m in [t["micro"]]
            ],
        ),
        "微平均按局计数，宏平均等权平均六类成功率。累计得分允许部分完成，不能替代完整成功。单局得分和失败原因均取自 SDK。",
    ]
    for field, items, title in [
        ("family", FAMILIES, "任务类型"),
        ("scene", {k: k for k in sorted(first["by_scene"])}, "场景"),
    ]:

        def describe(m):
            return f"{m['successful']} · {percent(m['sr'])} · {m['earned']} 分"

        lines += [
            "## 分" + title + "结果",
            "各方案列按「成功局数 · 成功率 · 累计得分」排列。",
            table(
                [title, "局数", "满分", *labels.values()],
                [
                    [
                        label,
                        base["scored"],
                        base["possible"],
                        *(describe(r["by_" + field][item]) for r in refs),
                    ]
                    for item, label in items.items()
                    for base in [first["by_" + field][item]]
                ],
            ),
        ]
    lines += [
        "## 同任务配对",
        f"对同一局计算后者减前者。按 {len(first['by_scene'])} 个场景有放回配对重采样 {result['scene_resamples']:,} 次，"
        f"种子 {result['bootstrap_seed']}，区间取 2.5% 与 97.5% 分位数。差值及区间的单位均为百分点。"
        "场景数少且使用公开开发数据，区间反映本次抽样敏感度。",
        table(
            ["比较", "有效配对", "新增成功", "新增失败", "SR 差", "95% 区间", "得分率差", "95% 区间"],
            [
                [
                    labels[x["a"]] + " → " + labels[x["b"]],
                    x["scored_pairs"],
                    x["gained"],
                    x["lost"],
                    delta(x["delta_sr"]),
                    interval(x["delta_sr_ci95"]),
                    delta(x["delta_score_fraction"]),
                    interval(x["delta_score_ci95"]),
                ]
                for x in result["comparisons"]
            ],
        ),
        "## 终止原因",
        table(
            ["SDK 失败原因", *labels.values()],
            [
                [
                    REASONS.get(c, c),
                    *(f"{counts.get(c, 0)}" for counts in [r["failure_reasons"] for r in refs]),
                ]
                for c in sorted(set().union(*(r["failure_reasons"] for r in refs)))
            ],
        ),
        "## 实测开销",
        "另见[运行效率](efficiency.md)，对照整批吞吐、单局用时、驱动等待和同步视觉检查。"
        "[系统架构](../architecture.md)说明模型请求、决策与动作提交之间的关系。",
        "P50 / P95 按每次请求或每局分别计算。导航为模型客户端计时，视觉为工具记录的时延，几何包含图像处理和深度估计。"
        "策略时长截取首尾事件间隔，不含全部进程启动和归档。模型并发与 GPU 负载不同，不能从这些时延直接推断单请求加速比。",
        table(
            [
                "方案",
                "提交动作",
                "导航调用",
                "导航 ms",
                "视觉调用",
                "视觉 ms",
                "几何调用",
                "几何 ms",
                "策略会话 s",
            ],
            [
                [
                    labels[k],
                    r["checks"]["actions"],
                    t["nav_ms"]["n"],
                    latency(t["nav_ms"]),
                    t["vision_ms"]["n"],
                    latency(t["vision_ms"]),
                    t["geometry_ms"]["n"],
                    latency(t["geometry_ms"]),
                    latency(t["policy_session_s"]),
                ]
                for k, r in runs.items()
                for t in [r["latency_and_metrics"]]
            ],
        ),
        "## 归档",
        table(
            ["运行 ID", "源码摘要前 12 位", "有效回放", "解码帧", "物理步", "事件", "警告", "校验错误"],
            [
                [
                    f"`{name}`",
                    f"`{r['source_sha256'][:12]}`",
                    r["verified"],
                    f"{r['frames']:,}",
                    f"{r['steps']:,}",
                    f"{r['events']:,}",
                    sum(r["warnings"].values()),
                    sum(r["errors"].values()),
                ]
                for name, r in checks.items()
            ],
        ),
        "逐局的 `archive_warning` 列保留最后一次动作缺确认、执行器已结束等警告。"
        "完整视频与轨迹按各组 `episodes/NNNN/attempts/AAAA` 保存。校验通过表示导出记录相符。",
    ]
    gaps = [
        read(v / "audit" / name / "frames.json")
        for name in runs
        if (v / "audit" / name / "frames.json").exists()
    ]
    if gaps:
        lines += [
            "## 进度帧",
            "按相邻观测中的 0.10 秒间隔计数。等待模型响应时仿真也可能推进，空档不能一律算作链路丢包。"
            "只有进度帧基线将缓存补送给 LightNav。其余策略可在局内记忆中使用观测。",
            table(
                [
                    "方案",
                    "已收观测",
                    "决策",
                    "补送缓存",
                    "缺少间隔",
                    "紧随决策",
                    "紧邻下次决策",
                    "进度帧间",
                    "位移 ≤ 5 cm",
                ],
                [
                    [
                        labels[x["run"]],
                        *(
                            f"{x[k]:,}"
                            for k in (
                                "observations",
                                "decisions",
                                "buffered",
                                "missing_intervals",
                                "after_decision",
                                "before_decision",
                                "between_progress",
                                "within_5cm",
                            )
                        ),
                    ]
                    for x in gaps
                ],
            ),
        ]
    write(out, "home10.md", lines)
    if "duplex_spatial" in {r["profile"] for r in refs}:
        spatial(v, out, runs)
    fields = "run number scene family attempts status success earned possible reason steps replay_match rgb_count actions nav_calls vision_calls geometry_calls depth_requests anchor_matches landmark_matches return_checks policy_session_s archive_warning".split()
    csv_file(out / "episodes.csv", sorted(rows, key=lambda r: (r["run"], int(r["number"]))), fields)


GROUPS = dict(
    control="无插话",
    question="仅问起点",
    text="文本",
    first="录音初版",
    v2="录音二版",
    browser="浏览器初版",
    v3="录音三版",
    final="浏览器复测",
)


def lab(v, out):
    details = read(v / "interactions/results.json")
    totals = details["totals"]
    groups = details["groups"]
    names = {g: GROUPS.get(g, g) for g in totals}
    active = {k: r for k, r in totals.items() if r["expected"]}
    lines = [
        "# 交互与语音复核",
        "## 同任务脚本",
        "完整组使用 #235、#288、#341、#365 和 #370，合计 12 条插话。另设 #341 只问起点的一局。"
        "控制组不插话。文字直接进调度器，录音组由脚本按实时速度送入服务，浏览器组用合成 MediaStream 经过网页音频处理。",
        "正确指意图与登记脚本一致。生效要求暂停到达动作边界、恢复或改道后已有新动作提交，"
        "查询、附和、沿途观察和追加目标被接受且没有改写当前运动会话。"
        "恢复成功还要求最终完成原 SDK 目标。改道或追加目标会改变任务，原评分只作附加诊断。",
        table(
            [
                "组别",
                "原目标成功 / 已评分",
                "未评分",
                "插话数",
                "正确",
                "生效",
                "误停 / 非命令",
                "漏停 / 暂停",
                "原目标恢复成功 / 要求",
            ],
            [
                [
                    names[k],
                    f"{s['successful']} / {s['scored']}",
                    s["selected"] - s["scored"],
                    r["expected"],
                    r["classified"],
                    r["applied"],
                    division(r["false_stops"], r["noncommands"]),
                    division(r["missed_holds"], r["holds"]),
                    division(r["original_success_after_resume"], r["requested_resumes"]),
                ]
                for k, r in totals.items()
                for s in [r["original_score"]]
            ],
        ),
        table(
            [
                "组别",
                "过期提交 / 已失效候选",
                "无证据视觉回复 / 视觉回复",
                "过期问题",
                "起点变化",
                "重复客户端回执",
                "播放确认",
                "撤销播放",
            ],
            [
                [
                    names[k],
                    division(r["stale_commits"], r["invalid_candidates"]),
                    division(r["unsupported_visual"], r["visual_replies"]),
                    r["stale_questions"],
                    r["home_anchor_violations"],
                    r["duplicate_client_receipts"],
                    r["playback_drained"],
                    r["playback_cut"],
                ]
                for k, r in active.items()
            ],
        ),
        "没有对应样本的比率用 — 表示。收到旧动作候选的组才计算旧动作提交率。"
        "证据存在只说明回复引用了观测，不能保证回答正确。播放确认与撤销按队列事件计数，一轮可能有多个事件。",
        "### 墙钟耗时",
        "参见[暂停与恢复时序](../architecture.md)及[文字交互逐条计时](efficiency.md#文字交互)，"
        "区分命令确认、暂停生效与新动作提交。",
        "每格为 P50 / P95，单位毫秒。起声从服务端检测到的语音片段开始算。端点指识别器发出语音结束事件的时刻。"
        "效果列按脚本的动作边界或接受事件定义，包含不同种类的请求。缺记录的事件不参与时延分位数。",
        table(
            ["组别", "起声至派发", "端点至派发", "收到至确认", "收到至生效", "起声至生效", "生效样本"],
            [
                [
                    names[k],
                    *(
                        latency(t[key])
                        for key in (
                            "vad_onset_to_dispatch_ms",
                            "vad_end_to_dispatch_ms",
                            "accept_ms",
                            "receipt_to_effect_ms",
                            "vad_onset_to_effect_ms",
                        )
                    ),
                    t["receipt_to_effect_ms"]["n"],
                ]
                for k, r in active.items()
                for t in [r["latency"]]
            ],
        ),
        "### #341 逐次查看",
        "问答组只问「你还记得我们从哪儿出发吗？」。完整脚本依次查询起点、增加观察、临时改道和恢复。"
        "决策和耗时随仿真时序变化。单局差异不构成问答代价的总体估计。",
        table(
            ["组别", "原得分", "决策", "导航往返 P95 ms", "视觉调用", "仿真 s", "起点保留", "运行 ID"],
            [
                [
                    names[k],
                    division(g["official"].get("earned"), g["official"].get("possible")),
                    m.get("decisions", 0),
                    fmt(m.get("nav_roundtrip_ms_p95")),
                    m.get("vision_calls", 0),
                    fmt(g["sim_duration_s"]),
                    "是" if g["original_anchor_preserved"] else "否",
                    "`" + g["run_id"] + "`",
                ]
                for k, arr in groups.items()
                for g in arr
                if g["number"] == 341
                for m in [g["metrics"]]
            ],
        ),
    ]
    sweep = read(v / "lab-sweep-s42/results.json")
    ensure(not sweep["pending"], "incomplete lab sweep")
    arms = sweep["arms"]
    lines += [
        "## 动作边界与恢复",
        "七个条件各 6 局。路径长度实验在第一、第三个步行动作之后各请求一次暂停。"
        "未走到触发点的计划保留。剩余位移为请求至生效时的水平位置差，按已生效暂停统计。",
        table(
            [
                "单次路径上限",
                "生效 / 计划",
                "暂停墙钟 P50 / P95 ms",
                "仿真 P95 s",
                "剩余位移 P95 m",
                "决策调用均值",
                "原目标成功",
            ],
            [
                [
                    f"{cap / 100:.2f} m",
                    division(r["holds_applied"], r["holds_planned"]),
                    latency(r["hold_ms"]),
                    fmt(r["hold_sim_s"]["p95"]),
                    f"{r['residual_displacement_m']['p95']:.3f}",
                    fmt(r["navigation_queries"] / r["original"]["selected"]),
                    division(r["original"]["successful"], r["original"]["selected"]),
                ]
                for cap in (25, 55, 90)
                for r in [arms[f"arc{cap:03d}"]]
            ],
        ),
        table(
            ["非命令策略", "误停 / 非命令", "真暂停生效 / 计划", "原目标成功"],
            [
                [
                    name,
                    division(r["injected_false_holds"], r["noncommands"]),
                    division(r["holds_applied"], r["holds_planned"]),
                    division(r["original"]["successful"], r["original"]["selected"]),
                ]
                for k, name in (("pauseall", "先暂停再处理"), ("classify", "先判断意图"))
                for r in [arms[k]]
            ],
        ),
        table(
            ["恢复方法", "抵达第 2 阶段", "从第 2 阶段恢复", "从第 1 阶段重发", "最终完成原任务 / 选择"],
            [
                [
                    name,
                    r["stage_two_reached"],
                    r["restored_at_second"],
                    r["reissued_at_first"],
                    division(r["recovered"], r["original"]["selected"]),
                ]
                for k, name in (("remember", "保留阶段"), ("resend", "重发全文"))
                for r in [arms[k]]
            ],
        ),
    ]
    match = next(r for r in sweep["matched"] if r["before"] == "resend" and r["after"] == "remember")
    d = match["delta"]
    lines.append(
        f"仅比较两种方法都触发干预的 {match['n']} 局，保留阶段相对重发全文平均墙钟变化 {d['wall_s']['mean']:+.2f} 秒，"
        f"轨迹长度变化 {d['travel_m']['mean']:+.2f} 米，导航调用变化 {d['navigation_queries']['mean']:+.2f} 次。"
        "没有观察到原任务完成数改善。"
    )
    voice = read(v / "voice-delivery/delivery.json")
    runs = {k: read(v / k / "summary.json") for k in voice}
    lines.extend(
        [
            "## 三次 30 分钟语音共载",
            "每次重复 12 条已知内容的中文合成短句共 120 轮，同时发送固定预览图到导航与视觉服务。"
            "这里没有实际机器人运动。三轮共用相同音频排程，先核对派发和文本，再匹配相应 PCM 首包。"
            "合成输出采用固定回执，跨轮匹配可能有歧义，另列下次用户起声之前的匹配数。",
            table(
                [
                    "条件",
                    "送入音频包",
                    "正确派发",
                    "匹配首包",
                    "下次起声前",
                    "缺首包且有暂留",
                    "缺首包且有打断",
                    "上下文续接",
                ],
                [
                    [
                        f"`{k}`",
                        s["sent_packets"],
                        division(r["correct"], r["planned"]),
                        r["matched_pcm"],
                        r["before_next"],
                        r["missed_with_hold"],
                        r["missed_with_yield"],
                        s["events"].get("session.continued", 0),
                    ]
                    for k, r in voice.items()
                    for s in [runs[k]]
                ],
            ),
            table(
                ["条件", "句尾至派发 ms", "句尾至匹配首包 ms", "导航往返 ms", "视觉往返 ms", "积压帧峰值"],
                [
                    [
                        f"`{k}`",
                        latency(r["dispatch_ms"]),
                        latency(r["audio_ms"]),
                        latency(s["nav_round_trip_ms"]),
                        latency(s["vision_round_trip_ms"]),
                        s["audio_backlog_frames"]["maximum"],
                    ]
                    for k, r in voice.items()
                    for s in [runs[k]]
                ],
            ),
            "时延为 P50 / P95，句尾由合成波形的已知时长确定。暂留和打断按派发时间窗口关联。"
            "最后一组改为直接请求播报已经确认的调度器回执，独立复核输入与播报文本。"
            "服务端产生首包、浏览器播放完毕和使用者听清三者须分别测量。这里没有物理麦克风、扬声器或真实房间声场结果。",
            "## 六条固定样本的观察策略",
            "每个条件只跑六局。关闭主动观察时仍有停止验证等按需调用。调用量按日志中的视觉工具结果计数。",
            table(
                ["观察", "路径上限 m", "原目标成功", "得分", "视觉调用", "导航往返 P95 ms", "会话中位 s"],
                [
                    [
                        r["observer"],
                        fmt(r["arc_limit_m"]),
                        division(r["micro"]["successful"], r["micro"]["scored"]),
                        division(r["micro"]["earned"], r["micro"]["possible"]),
                        t["vision_ms"]["n"],
                        fmt(t["nav_roundtrip_ms"]["p95"]),
                        fmt(t["policy_session_s"]["p50"]),
                    ]
                    for r in read(v / "sensitivity/comparison.json")["runs"].values()
                    for t in [r["latency_and_metrics"]]
                ],
            ),
        ]
    )
    write(out, "interactions.md", lines)


def spatial(v, out, runs):
    data = read(v / "spatial/panels.json")
    name = next(name for name, r in runs.items() if r["profile"] == "duplex_spatial")
    config = Path("configs/spatial-eval.json")
    ensure(
        hashlib.sha256(config.read_bytes()).hexdigest() == data["config_sha256"],
        "spatial protocol changed",
    )
    ref = runs[data["reference"]]
    final = data["runs"][name]
    ensure(
        final["source_sha256"] == runs[name]["source_sha256"]
        and data["runs"]["spatial-panel-p12"]["source_sha256"] == final["source_sha256"],
        "spatial source changed after the pilot",
    )
    panels = data["panels"]
    dev, other = set(panels["development"]), set(panels["comparison"])
    ensure(not dev & other and dev | other == set(range(1, 401)), "invalid split")
    groups = final["groups"]
    for p in ("development", "comparison", "all"):
        row = groups[p]
        ensure(
            row["replays"] == row["paired"]["scored_pairs"] == len(panels[p]),
            "missing spatial replay",
        )
    for metric in ("scored", "successful", "earned", "possible"):
        full = groups["all"]
        ensure(
            full["reference"][metric] == ref["micro"][metric]
            and full["candidate"][metric] == runs[name]["micro"][metric]
            and full["candidate"][metric]
            == sum(groups[x]["candidate"][metric] for x in ("development", "comparison")),
            "inconsistent spatial totals",
        )
    titles = dict(
        development="调试场景", comparison="对照场景", all="全部", pilot="其中 12 局", screen="另抽 30 局"
    )
    columns = [
        "范围",
        "局数",
        "监督版成功",
        "空间版成功",
        "监督版得分",
        "空间版得分",
        "新增成功",
        "新增失败",
        "SR 差",
        "95% 区间",
    ]

    def group(label, row):
        a, b, t = row["reference"], row["candidate"], row["paired"]
        return [
            label,
            t["scored_pairs"],
            a["successful"],
            b["successful"],
            f"{a['earned']}/{a['possible']}",
            f"{b['earned']}/{b['possible']}",
            t["gained"],
            t["lost"],
            delta(t["delta_sr"]),
            interval(t["delta_sr_ci95"]),
        ]

    trials = {}
    for key in ("s42", "p12"):
        path = v / ("return-trials-" + key) / "results.json"
        trials.update(read(path)["arms"])
    lines = [
        "# 单目空间导航与返程",
        f"正式空间运行 [`{name}`](../../artifacts/runs/home10_eval/{name}/) 使用 42 局开发回归的同一份源码，"
        f"SHA-256 为 `{final['source_sha256']}`。其余三组、任务类别、各场景表现及推理开销见 [Home10 逐项核验](home10.md)。",
        "## 事先分开的场景",
        "使用[固定划分](../../configs/spatial-eval.json)。五个调试场景包含 209 局，五个对照场景包含 191 局。"
        "仅空间版本调试阶段保留了后五个场景。以前的基线已在全部十个场景运行过。"
        "SR 差为相对监督版的完整成功率变化，单位为百分点，按场景配对重采样。每半组只有五个场景，区间需谨慎解读。",
        table(columns, [group(label, groups[key]) for key, label in titles.items()]),
        "最后两行是调试集内的子集。每行只包含本次全量运行中的记录。下表为之前独立运行的开发实验，相同源码重新运行可能得到不同轨迹。",
        "## 各版开发试验",
        table(
            columns,
            [
                group(
                    f"[{key}](../../artifacts/runs/home10_eval/{key}/)", next(iter(row["groups"].values()))
                )
                for key, row in data["runs"].items()
                if key != name
            ],
        ),
        "试验先检查目标定位、近距离停靠和绕行，再加入多帧配准、地面探索和视觉返程。各轮使用的样本不同。"
        "固定试验列表和配对来源见 [panels.json](../../artifacts/verification/spatial/panels.json)。没有按单局结果拼接运行。",
        "## 同局追加「完成后回到起点」",
        "六个开发任务均在第一次行走提交后追加中文目标。只在实验结束后计算相对起点的平面距离。"
        "到达需进入返程、有对应停止证据、主动 STOP 且最终误差 ≤ 0.50 m。未进入返程也保留在分母。"
        "这条实验判据独立于原 SDK 任务，每行只有六局。",
        table(
            [
                "版本",
                "选择",
                "接受",
                "开始返程",
                "有证据停止",
                "到达",
                "终点距离 P50 m",
                "终点距离 P95 m",
                "旧动作提交",
            ],
            [
                [
                    key,
                    r["selected"],
                    r["accepted"],
                    r["started"],
                    r["confirmed_stop"],
                    r["at_home"],
                    fmt(r["final_m"]["p50"]),
                    fmt(r["final_m"]["p95"]),
                    r["stale_submitted"],
                ]
                for key, r in trials.items()
            ],
        ),
        "原始记录见 [P6 与 P7](../../artifacts/verification/return-trials-s42/results.json) 和 "
        "[P12](../../artifacts/verification/return-trials-p12/results.json)。镜头仅朝前，短距离视觉后退只用于静态仿真。",
    ]
    write(out, "spatial.md", lines)


def stopping_report(root, folder, archive, out):
    plan = read(folder / "plan.json")
    data, checks, rows = verified(root, folder, [archive], stopping=plan)
    totals = read(folder / "stops.json")
    detail = csv_rows(folder / "stops.csv")
    labels = {"direct": "首个 STOP", "staged": "分阶段", "verified": "分阶段并复核"}
    lookup = {name: labels[t["stop_rule"]] for name, t in data["runs"].items()}
    rules = {info["stop_rule"]: info for info in data["runs"].values()}
    ensure(
        len(plan["ids"]) == 108
        and len(rows) == len(detail) == 324
        and set(rules) == set(labels)
        and len({r["source_sha256"] for r in rules.values()}) == 1,
        "unexpected stop experiment",
    )
    details = {(d["rule"], int(d["number"])): d for d in detail}
    for r in rows:
        d = details[data["runs"][r["run"]]["stop_rule"], int(r["number"])]
        ensure(
            all(d[k] == r[k] for k in ("scene", "family", "success", "earned", "possible")),
            "different stop score",
        )
    for rule, info in rules.items():
        arm = [d for d in detail if d["rule"] == rule]
        for k, val in totals[rule]["all"].items():
            if k not in ("n", "parsed_multi"):
                ensure(sum(int(d[k]) for d in arm) == val, "inconsistent stop metrics")
        ensure(totals[rule]["all"]["n"] == info["micro"]["scored"] == 108, "unscored stop sample")

    lines = [
        "# 第一条停止信号应该结束整局吗",
        "从同一份冻结源码执行[三套预先设定的规则](../../configs/stopping.json)。"
        "包含公开数据中全部 53 条多目标、24 条回溯与 31 条全区域，不按模型表现或解析是否成功筛选。均无用户干预。",
        "首个 STOP 组保留完整指令，第一次解码到停止就结束。分阶段组同时改变提示和导航会话，"
        "每阶段收到停止信号即切换。第三组再启用停止复核和有限的靠近动作。三组共享后台观察与转圈、停滞处理。",
        "## SDK 结果",
        table(
            ["策略", "局数", "完整成功", "成功率", "得分", "得分率", "重试", "录像解码"],
            [
                [
                    lookup[name],
                    m["scored"],
                    m["successful"],
                    percent(m["sr"]),
                    f"{m['earned']} / {m['possible']}",
                    percent(m["score_fraction"]),
                    info["retries"],
                    checks[name]["verified"],
                ]
                for name, info in data["runs"].items()
                for m in [info["micro"]]
            ],
        ),
        table(
            ["任务族", "局数", *labels.values()],
            [
                [
                    FAMILIES[family],
                    n,
                    *(
                        f"{m['successful']} 局 · {m['earned']} / {m['possible']} 分"
                        for rule in labels
                        for m in [rules[rule]["by_family"][family]]
                    ),
                ]
                for family, n in plan["config"]["families"].items()
            ],
        ),
        "## 停止过程",
        table(
            [
                "策略",
                "多阶段解析",
                "导航请求",
                "解码 STOP",
                "仅指向停止",
                "涉及局数",
                "视觉复核",
                "靠近检查",
                "推迟",
                "阶段候选",
                "终止 STOP",
                "停止仍失败",
                "停滞",
            ],
            [
                [
                    label,
                    *(
                        t[k]
                        for k in (
                            "parsed_multi",
                            "predictions",
                            "decoded",
                            "pointing_only",
                            "any_pointing_only",
                            "verified_calls",
                            "approach_checks",
                            "deferred",
                            "stage_stops",
                            "sdk_stops",
                            "stopped_failed",
                            "stalls",
                        )
                    ),
                ]
                for rule, label in labels.items()
                for t in [totals[rule]["all"]]
            ],
        ),
        "「仅指向停止」为 `apos_state=stop` 且 `stop=false` 的决策次数，涉及局数按每局最多一次计算。"
        "这一项是事后诊断，未将它视为上游正式停止。"
        "「停止仍失败」是提交终止 STOP 后 SDK 未判全局成功的局数，其中可能包含找错目标、遗漏前序目标或停止位置不符合要求。"
        "没有逐次动作的隐藏阶段标签，无法把这些局全部归为提前停止。停滞指由官方停滞计时器结束的局。",
        "## 配对差值",
        f"单位为百分点。按场景配对重采样 {data['scene_resamples']:,} 次，区间取 2.5% 和 97.5% 分位数。",
        table(
            ["后者减前者", "有效配对", "新增成功", "新增失败", "SR 差", "95% 区间", "得分率差", "95% 区间"],
            [
                [
                    lookup[x["a"]] + " → " + lookup[x["b"]],
                    x["scored_pairs"],
                    x["gained"],
                    x["lost"],
                    delta(x["delta_sr"]),
                    interval(x["delta_sr_ci95"]),
                    delta(x["delta_score_fraction"]),
                    interval(x["delta_score_ci95"]),
                ]
                for x in data["comparisons"]
            ],
        ),
        "原始记录见[逐局停止与终止](../../artifacts/verification/stopping-s42/stops.csv)和"
        "[配对统计](../../artifacts/verification/stopping-s42/comparison.json)。",
    ]
    write(out, "stopping.md", lines)


def division(n, d):
    return f"{n} / {d}" if d else "—"


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runs", type=Path, default=Path("artifacts/runs/home10_eval"))
    p.add_argument("--verification", type=Path, default=Path("artifacts/verification"))
    p.add_argument("--comparison", type=Path)
    p.add_argument("--archives", nargs="+", type=Path)
    p.add_argument("--out", type=Path, default=Path("docs/results"))
    args = p.parse_args()
    v = args.verification
    archives = [v / "archive"]
    if (v / "archive-spatial/integrity.json").is_file():
        archives.append(v / "archive-spatial")
    home10(args.runs, v, args.out, args.comparison or v / "home10", args.archives or archives)
    lab(v, args.out)
    if (v / "stopping-s42/stops.json").is_file() and (v / "archive-stopping/integrity.json").is_file():
        stopping_report(args.runs, v / "stopping-s42", v / "archive-stopping", args.out)
