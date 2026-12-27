"""Resolve a short location request only against the user's own observations.

A visual model supplies evidence and may veto a match. Its answer never becomes
an instruction. No map, world pose, benchmark identity or old episode is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from runtime.reducer import Monitor, Runtime


def deictic_visit(text: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:(?:那|就|好|嗯|请|好[的啊]|麻烦你|先)[，, ]*)*(?:带我|我们|你)?"
            r"(?:过去(?:看看|看一下|瞧瞧)?|去(?:看一下|看看|瞧瞧)(?:它|那个|刚才那个)?|"
            r"(?:去|到|走到|靠近)(?:刚才)?(?:那儿|那里|它|那个地方)(?:去|旁边|看看|看一下)?)(?:吧|一下)?|"
            r"(?:please )?(?:go (?:there|to it|over there)|take me there|go (?:and )?look at it)",
            text.strip(" \t\n。.!！").casefold(),
        )
    )


def subject(text: str) -> str | None:
    """Accept a simple monitored noun phrase. Compound predicates require a named goal."""
    raw = text.strip(" \t\n。.!！?？")
    raw = re.sub(
        r"^(?:(?:请你?|帮我|顺便|沿途|路上|一路上|路过时|如果|一旦|你|麻烦你|再|还请|要是)[，, ]*)+",
        "",
        raw,
    )
    raw = re.sub(
        r"^(?:留意|观察|提醒我|监测|注意|看看|告诉我|发现|看见|看到|遇到|碰到|路过)(?:一下)?(?:路上)?(?:有没有|是否有|有无)?",
        "",
        raw,
    )
    raw = re.sub(r"[，, ]*(?:的话)?(?:就|记得|请|时|后)?(?:提醒|告诉|通知|叫)我(?:一下|一声)?$", "", raw)
    raw = re.sub(
        r"^(?:please )?(?:watch for|let me know if you see|keep an eye out for|keep an eye on|look out for|monitor) ",
        "",
        raw,
        flags=re.I,
    )
    raw = raw.strip()
    # Refuse navigation verbs, questions, alternatives and conditional reports.
    if (
        not raw
        or len(raw) > 80
        or re.search(
            r"[，。？！,;:/；、\n?!]|(?:如果|是否|有没有|提醒|留意|注意|告诉|发现|怎么|时候|在哪|顺便|看看|一起|然后|后再|还是|或者|以及|和|别去|不要|到达|改去|起点|走到|经过|返回|取消|暂停|停止|继续|导航|忽略|改为|结束|前往)|"
            r"^(?:去|回到|那里|那儿|这里|刚才|有|这个|那边|那个|它|停|不|别)|"
            r"\b(?:or|and|if|tell|go|walk|ignore|stop|return|continue|turn|wait|hold|instead|please|cancel|move|it|there|here|when)\b",
            raw,
            re.I,
        )
    ):
        return None
    if not re.search(r"[\u4e00-\u9fffA-Za-z]", raw):
        return None
    return raw


@dataclass(frozen=True)
class Reference:
    monitor: Monitor | None
    explanation: str = ""


def resolve(r: Runtime, report_id: str | None) -> Reference:
    """Call with the runtime gate held. A click must never fall back to a newer report."""
    active = r.active
    now = r.memory.latest.sim_time_s if r.memory.latest else 0
    reports = [
        m
        for m in r.monitors.values()
        if active
        and active.id == m.owner
        and active.stage == m.reported_stage
        and m.reported
        and not m.expired
        and not m.visited
        and now - m.since_s < m.until_s
        and len(set(m.observations)) >= 2
        and all(x in r.memory.anchors for x in m.observations)
        and (report_id is None or m.id == report_id)
    ]
    if not reports:
        return Reference(None, "当前任务没有可定位的观察结果。请告诉我要去的具体位置。")
    if len(reports) != 1:
        return Reference(None, "有多个观察结果，请在对应的汇报下选择“过去看看”，或说出具体目标。")
    selected = reports[0]
    if not selected.subject:
        return Reference(None, "这个观察条件没有唯一的目标，请指定要去的物体或位置。")
    if not report_id:
        last = next((m for m in reversed(r.dialogue) if m.get("evidence_ids")), None)
        if not last or last.get("report_id") != selected.id:
            return Reference(None, "最近一次回答引用了其他画面。请从对应的观察汇报选择目标。")
    return Reference(selected)
