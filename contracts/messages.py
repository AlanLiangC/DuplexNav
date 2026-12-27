"""Versioned data accepted at the authenticated control boundary."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROTOCOL = "duplex.v1"
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Number = Annotated[int, Field(strict=True, ge=1, le=400)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, str_strip_whitespace=True)


class Mode(StrEnum):
    EVAL = "home10_eval"
    LAB = "duplex_lab"
    DEBUG = "oracle_debug"


class Profile(StrEnum):
    BASE = "lightnav"
    PROGRESS = "lightnav_progress"
    DUPLEX = "duplex"
    SPATIAL = "duplex_spatial"
    ORACLE = "grid"


class Intent(StrEnum):
    ACK = "ack"
    QUERY = "query"
    MONITOR = "monitor"
    APPEND = "append"
    INTERRUPT = "interrupt"
    REPLACE = "replace"
    HOLD = "hold"
    RESUME = "resume"
    CANCEL = "cancel"
    END = "end"


class Command(StrictModel):
    protocol: Literal["duplex.v1"] = PROTOCOL
    event_id: Identifier = Field(default_factory=lambda: uuid4().hex)
    kind: Literal[
        "text",
        "hold",
        "resume",
        "cancel",
        "end",
        "append",
        "replace",
        "interrupt",
        "monitor",
        "query",
        "ack",
        "point",
    ] = "text"
    text: str = Field(default="", max_length=1500)
    epoch: int | None = Field(default=None, ge=1)
    goal_version: int | None = Field(default=None, ge=1)
    report_id: Identifier | None = Field(default=None, exclude_if=lambda x: x is None)
    point: tuple[int, int] | None = None

    @model_validator(mode="after")
    def content(self):
        if self.report_id is not None and (
            self.kind != "interrupt" or self.epoch is None or self.goal_version is None
        ):
            raise ValueError("指定观察记录时需要当前局号、目标版本和临时插入操作")
        if self.kind in {"text", "append", "replace", "interrupt", "monitor", "query"} and not self.text:
            raise ValueError("请输入指令")
        if (self.kind == "point") != (self.point is not None):
            raise ValueError("point is only valid for a grid command")
        return self


class Intervention(StrictModel):
    # The action must have been accepted, not merely predicted.
    after_action: int = Field(ge=1, le=10000)
    after_walk: int = Field(default=0, ge=0, le=10000)
    # One based, referring only to the scheduler's estimated progress.
    min_stage: int = Field(default=1, ge=1, le=100)
    when_held: bool = False
    # Start the wall-clock delay only once the active stage has made an
    # evidence-backed report. Earlier frozen scripts omit this optional key.
    when_reported: bool = Field(default=False, exclude_if=lambda x: not x)
    offset_ms: int = Field(ge=0, le=90000, default=0)
    command: Command
    expect: Intent | None = None


class RunSpec(StrictModel):
    protocol: Literal["duplex.v1"] = PROTOCOL
    mode: Mode
    episode_ids: list[Number] = Field(min_length=1, max_length=400)
    policy_profile: Profile
    seed: int = Field(default=42, ge=0, lt=2**31, strict=True)
    request_id: Identifier = Field(default_factory=lambda: uuid4().hex)
    arc_limit_m: Literal[0.25, 0.55, 0.90] = 0.55
    observer: Literal["off", "periodic", "event", "hybrid"] = "hybrid"
    interventions: list[Intervention] = Field(default_factory=list, max_length=80)
    # Store the explicitly confirmed command. Old benchmark manifests and the
    # worker protocol stay byte-compatible when no opening was requested.
    opening: Command | None = Field(default=None, exclude_if=lambda x: x is None)
    # Only DuplexNav's controlled benchmark ablation can opt out of either
    # layer. Omit the default from existing requests, including frozen reruns.
    stop_rule: Literal["direct", "staged", "verified"] = Field(
        default="verified", exclude_if=lambda rule: rule == "verified"
    )
    # Experimental visual doorway search. Frozen spatial comparisons predate it.
    room_search: bool = Field(default=False, strict=True, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def check_modes(self):
        if (self.mode == Mode.DEBUG) != (self.policy_profile == Profile.ORACLE):
            raise ValueError("网格策略仅用于真值调试")
        if len(set(self.episode_ids)) != len(self.episode_ids):
            raise ValueError("重复的任务编号")
        if self.mode != Mode.EVAL and len(self.episode_ids) != 1:
            raise ValueError("交互实验和真值调试每次只能选择一个任务")
        if self.mode == Mode.EVAL and self.interventions:
            raise ValueError("基准任务禁止插入干预")
        if self.mode != Mode.LAB and any(s.when_reported for s in self.interventions):
            raise ValueError("等待观察汇报的脚本只适用于交互实验")
        if self.stop_rule != "verified" and (
            self.mode != Mode.EVAL or self.policy_profile != Profile.DUPLEX
        ):
            raise ValueError("停止策略消融只适用于 DuplexNav 无干预评测")
        if self.room_search and self.policy_profile != Profile.SPATIAL:
            raise ValueError("门口探索实验只适用于空间导航策略")
        if c := self.opening:
            if self.mode != Mode.LAB:
                raise ValueError("只有交互实验支持出发前指令")
            if c.kind not in {"query", "monitor", "append", "interrupt", "replace", "hold"}:
                raise ValueError("出发前请确认指令类型")
            if c.epoch is not None or c.goal_version is not None:
                raise ValueError("出发前指令不能绑定已有会话")
            if any(c.event_id == row.command.event_id for row in self.interventions):
                raise ValueError("出发前指令与干预脚本的事件编号重复")
        if self.mode != Mode.DEBUG and any(s.command.kind == "point" for s in self.interventions):
            raise ValueError("基准与交互策略禁止目标坐标")
        return self


class Event(StrictModel):
    protocol: Literal["duplex.v1"] = PROTOCOL
    seq: int = Field(ge=1)
    event_id: str
    run_id: Identifier
    episode_epoch: int
    goal_version: int
    session_id: str
    source_observation_id: str | None
    sim_time_s: float | None
    step_id: int | None
    wall_monotonic_ns: int
    wall_time_ms: int
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)
