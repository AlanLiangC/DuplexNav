"""Read projections of run folders. Never serve the simulator's working directory."""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException

from contracts.messages import Mode
from evaluation.catalog import catalog, preview
from evaluation.runner import LOCAL
from gateway import previews
from memory.journal import load

ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
ROOT_FILES = (
    "manifest.json",
    "analysis.json",
    "execution.csv",
    "summary.json",
    "results.csv",
    "report.html",
    "attempts.csv",
    "timing.csv",
    "failures.csv",
    "interaction.json",
)
OUTPUT_FILES = (
    "summary.json",
    "metrics.json",
    "decisions.jsonl",
    "events.jsonl",
    "trajectory.csv",
    "playback.mp4",
    "third_person.mp4",
    "map.png",
    "final_front.jpg",
    "final_third_person.jpg",
    "execution.json",
    "state.json",
    "route.json",
    "audio-events.jsonl",
)
EPATH = re.compile(r"episodes/([0-9]{4})/(?:attempts/([0-9]{4})/)?([a-zA-Z0-9_.-]{1,80})")
PREVIEW_SIZE = 320
# These are written by the official exporter before the attempt summary is
# atomically published. Never serve an unfinished evaluation's scoring data.
AFTER_RESULT = frozenset(
    {
        "metrics.json",
        "map.png",
        "trajectory.csv",
        "playback.mp4",
        "third_person.mp4",
        "final_third_person.jpg",
        "decisions.jsonl",
    }
)


def visible(root: Path, file: Path) -> bool:
    return (
        root.parent.name != Mode.EVAL
        or file.name not in AFTER_RESULT
        or (file.parent / "summary.json").is_file()
    )


def selected(root: Path, number: int):
    if number not in manifest(root)["spec"]["episode_ids"]:
        raise HTTPException(404, "运行中无此任务")
    return root / "episodes" / f"{number:04d}"


def list_roots(base: Path):
    for mode in Mode:
        for root in (base / mode.value).glob("*"):
            if ID.fullmatch(root.name) and (root / "manifest.json").is_file() and not root.is_symlink():
                yield root


def locate(base: Path, run_id: str):
    if ID.fullmatch(run_id):
        for mode in Mode:
            root = base / mode.value / run_id
            if not root.is_symlink() and (root / "manifest.json").is_file():
                return root
    raise HTTPException(404, "未找到运行记录")


@lru_cache(maxsize=128)
def manifest(root: Path):
    return load(root / "manifest.json")


def current(root: Path, number: int, attempt: int | None = None):
    path = selected(root, number)
    latest = load(path / "current.json", {}).get("attempt")
    if attempt is None:
        attempt = latest
    if not attempt:
        return None, None
    if not latest or attempt < 1 or attempt > latest:
        raise HTTPException(404, "该次尝试不存在")
    directory = path / "attempts" / f"{attempt:04d}"
    if directory.is_symlink() or not directory.resolve().is_relative_to(root.resolve()):
        raise HTTPException(404, "无效的尝试目录")
    return directory, attempt


def safe_file(root: Path, name: str):
    if name not in ROOT_FILES:
        match = EPATH.fullmatch(name)
        if not match or match[3] not in OUTPUT_FILES:
            raise HTTPException(404, "无此产物")
        selected(root, int(match[1]))
    path = root / name
    if (
        not path.is_file()
        or path.is_symlink()
        or not path.resolve().is_relative_to(root.resolve())
        or not visible(root, path)
    ):
        raise HTTPException(404, "文件尚未生成")
    return path


def urls(root: Path, number: int | None = None, attempt: int | None = None):
    result = []

    def add(p):
        if p.is_file() and not p.is_symlink() and visible(root, p):
            result.append(dict(name=p.name, path=p.relative_to(root).as_posix(), bytes=p.stat().st_size))

    for name in ROOT_FILES:
        add(root / name)
    ids = [number] if number else manifest(root)["spec"]["episode_ids"]
    for n in ids:
        directory, _ = current(root, n, attempt)
        if directory:
            for name in OUTPUT_FILES:
                add(directory / name)
    return result


def compact(root: Path):
    m = manifest(root)
    status = load(root / "status.json", {})
    analysis = load(root / "analysis.json", {})
    spec = m["spec"]
    counts = analysis.get("counts", {})
    state = status.get("status", "queued")
    inputs = m.get("models", {}).get("inputs", {})
    services = ["nav"]
    if spec["policy_profile"] in {"duplex", "duplex_spatial"} or spec["mode"] == Mode.LAB:
        services.append("vision")
    if spec["policy_profile"] == "duplex_spatial":
        services.append("moge")
    if spec["mode"] == Mode.LAB:
        services.extend(["brain", "talker", "asr", "asr_zh"])
    if spec["mode"] == Mode.DEBUG:
        services = []
        counts = {"not_run" if state == "queued" else "pending" if state == "running" else "unscored": 1}
    return dict(
        run_id=m["run_id"],
        created=m["created"],
        mode=spec["mode"],
        profile=spec["policy_profile"],
        release=m["release"],
        episode_ids=spec["episode_ids"],
        seed=spec["seed"],
        arc_limit_m=spec["arc_limit_m"],
        observer=spec["observer"],
        opening=spec.get("opening"),
        stop_rule=spec.get("stop_rule", "verified") if spec["policy_profile"] == "duplex" else None,
        room_search=spec.get("room_search", False),
        source=m["source_sha256"],
        serving={key: inputs[key] for key in services if key in inputs},
        status=state,
        updated=status.get("updated", m["created"]),
        reason=status.get("reason"),
        counts=counts,
        micro=analysis.get("micro", {}),
        macro_sr=analysis.get("macro_sr"),
        retry_count=analysis.get("retry_count"),
        managed=(root / ".console").exists(),
    )


def listing(base: Path):
    return sorted((compact(r) for r in list_roots(base)), key=lambda r: r["created"], reverse=True)


def workers(root):
    return [load(p) for p in sorted(root.glob("worker-*.json"))]


def first_number(root, record):
    if record["status"] == "running":
        for w in workers(root):
            if w["status"] == "loading":
                return w["number"]
    return record["episode_ids"][0]


def snapshot(root: Path, number: int | None = None, attempt: int | None = None):
    info = compact(root)
    n = number or first_number(root, info)
    path, attempt = current(root, n, attempt)
    state = load(path / "state.json") if path else None
    frame = path / "latest.jpg" if path else None
    frame_ms = frame.stat().st_mtime_ns // 1_000_000 if frame and frame.is_file() else None
    summary = load(path / "summary.json") if path else None
    m = manifest(root)
    return dict(
        run=info,
        number=n,
        attempt=attempt,
        state=state,
        summary=summary,
        frame_ms=frame_ms,
        has_audio=bool(path and (path / "audio-events.jsonl").is_file()),
        server_time_ms=time.time_ns() // 1_000_000,
        source=m["source_sha256"],
        models=m.get("models", {}),
        attempts=load(selected(root, n) / "current.json", {}).get("attempt", 0),
    )


def compare_rows(root):
    result = []
    run = load(root / "status.json", {})
    active = run.get("status") in {"running", "queued"}
    for n in manifest(root)["spec"]["episode_ids"]:
        path = selected(root, n)
        r = load(path / "summary.json", {})
        a = load(path / "current.json", {}).get("attempt", 0)
        if a and not r and not active:
            r = {
                "status": "unscored" if root.parent.name == Mode.DEBUG else "unfinished",
                "reason": run.get("reason"),
            }
        result.append(
            dict(
                number=n,
                attempts=a,
                status=r.get("status", "pending" if a else "not_run"),
                **{
                    k: r.get(k)
                    for k in ("success", "earned", "possible", "reason", "steps", "replay_match")
                },
            )
        )
    return result


def pair_statistics(left: Path, right: Path):
    """Same task identities and cluster bootstrap as the offline report."""
    from evaluation.compare import paired

    a, b = manifest(left), manifest(right)
    if left == right or any(doc["spec"]["mode"] != Mode.EVAL for doc in (a, b)):
        raise HTTPException(409, "请选择两组不同的基准评测")
    if any(a[k] != b[k] for k in ("release", "dataset", "sdk")):
        raise HTTPException(409, "SDK 或数据版本不同，无法配对")

    def records(root, doc):
        tasks = {row["number"]: row for row in doc["selection"]}
        return [
            dict(row, **{key: tasks[row["number"]][key] for key in ("scene", "family", "sdk_id")})
            for row in compare_rows(root)
        ]

    try:
        stats = paired(records(left, a), records(right, b))
    except (ValueError, KeyError) as exc:
        raise HTTPException(409, "任务编号、评分单位或任务身份不匹配") from exc
    stats.pop("changes")
    return dict(stats, resamples=5000, bootstrap_seed=42, same_seed=a["spec"]["seed"] == b["spec"]["seed"])


def resume_offset(file: Path, seq: int) -> int | None:
    """Resolve a reconnect once, against the append-only journal for this attempt.

    The state snapshot is intentionally coalesced. New events may already have
    been sent to a live client before its next snapshot is published.
    """
    if not seq:
        return 0
    if file.is_file():
        with file.open("rb") as f:
            while line := f.readline():
                if not line.endswith(b"\n"):
                    break
                if json.loads(line)["seq"] == seq:
                    return f.tell()
    return None


def read_since(file: Path, offset: int, seq: int, limit=250):
    events = []
    if file.is_file():
        with file.open("rb") as f:
            f.seek(offset)
            while len(events) < limit and (line := f.readline()):
                if not line.endswith(b"\n"):
                    break
                item = json.loads(line)
                offset = f.tell()
                if item["seq"] > seq:
                    events.append(item)
    return offset, events


def read_audio(file: Path, offset: int, limit=150):
    """The audio trace has its own cursor. It never changes policy event IDs."""
    events = []
    if file.is_file():
        with file.open("rb") as f:
            f.seek(offset)
            while len(events) < limit and (line := f.readline()):
                if not line.endswith(b"\n"):
                    break
                item = json.loads(line)
                offset = f.tell()
                if item["kind"] not in {"stats", "mic.stats"}:
                    events.append(item)
    return offset, events


def episodes(scene=None, family=None, query=""):
    idx = catalog()
    reset = previews.available()
    zh = load(LOCAL / "display_zh.json", {})
    translations = zh.get("values", {}) if zh.get("fingerprint") == idx["fingerprint"] else {}
    featured = load(Path(__file__).with_name("featured_zh.json"), {})
    reviewed = featured["values"] if featured.get("release") == idx["release"] else {}
    result = []
    for row in idx["episodes"]:
        if scene and row["scene"] != scene or family and row["family"] != family:
            continue
        n = row["number"]
        text = reviewed.get(str(n)) or row.get("instruction_zh") or translations.get(str(n))
        if (
            query
            and query.casefold().strip()
            not in f"{n:03d} {row['scene']} {row['instruction']} {text or ''}".casefold()
        ):
            continue
        result.append(
            dict(
                number=n,
                scene=row["scene"],
                family=row["family"],
                instruction=row["instruction"],
                instruction_zh=text,
                zh_source="reviewed"
                if str(n) in reviewed
                else "original"
                if row.get("instruction_zh")
                else ("model" if text else None),
                preview="sdk" if n in reset else row["preview"],
                package_preview=row["preview"],
            )
        )
    return dict(episodes=result, families=idx["families"], scenes=idx["scenes"], release=idx["release"])


def picture(n, small):
    return _picture(n, small, previews.available().get(n))


@lru_cache(maxsize=80)
def _picture(n, small, digest):
    import io

    from PIL import Image

    try:
        raw = previews.picture(n) if digest else preview(n)
        if not raw:
            raise FileNotFoundError
    except ValueError:
        raise HTTPException(409, "起始帧校验未通过") from None
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "没有起始预览") from None
    if small:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        img.thumbnail((PREVIEW_SIZE, 240))
        data = io.BytesIO()
        img.save(data, "JPEG", quality=84)
        return data.getvalue(), "image/jpeg"
    return raw, "image/png" if raw.startswith(b"\x89PNG") else "image/jpeg"


@lru_cache(maxsize=32)
def grid_image(n):
    from evaluation.oracle import Exercise

    return Exercise(n).render()
