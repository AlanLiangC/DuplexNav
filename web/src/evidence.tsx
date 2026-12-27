import { ArrowLeftRight, ChevronDown, Columns2, Crosshair, Image, LocateFixed, Play } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { LogEvent, Snapshot } from './model'
import { Dialog } from './ui'
import './evidence.css'

export const frameNumber = (id: string) => Number(id.split(':').at(-1))

type Mark = {
  point: number[]
  explanation?: string
  range?: number
  obstructed?: boolean
  threshold?: number
  near?: boolean
}

function frames(snap: Snapshot, id: string, events: LogEvent[]) {
  const roles = new Map<string, string>()
  const links = new Map<string, string>()
  const marks = new Map<string, Mark>()
  const state = snap.state
  const add = (key: string | null | undefined, label: string) => {
    if (!key || !Number.isSafeInteger(frameNumber(key)) || frameNumber(key) < 0) return
    if (key.slice(0, key.lastIndexOf(':')) !== id.slice(0, id.lastIndexOf(':'))) return
    roles.set(key, label)
  }
  const link = (one?: string | null, two?: string | null) => {
    if (!one || !two || one === two || !roles.has(one) || !roles.has(two)) return
    links.set(one, two)
    links.set(two, one)
  }
  add(id, '观测画面')
  // A report may be reviewed from a different step. Match the cited observation,
  // never the wall time, current video position, or the last step in the episode.
  for (const { kind, payload: p } of events) {
    if (
      p.stale ||
      p.error ||
      !Array.isArray(p.point) ||
      p.point.length !== 2 ||
      !p.point.every((v) => Number.isFinite(v) && v >= 0 && v <= 1000)
    )
      continue
    if (
      kind === 'vision.result' &&
      (p.tool === 'grounding' || p.tool === 'revisit_point') &&
      p.status === 'match' &&
      typeof p.confidence === 'number' &&
      p.confidence >= 0.72 &&
      p.evidence_frame_ids?.length === 1
    ) {
      const key = p.evidence_frame_ids[0]
      add(key, p.tool === 'revisit_point' ? '回访定位' : '目标定位')
      if (roles.has(key)) marks.set(key, { point: p.point, explanation: p.answer })
    }
    if (
      kind === 'reference.range' &&
      typeof p.frame === 'string' &&
      typeof p.distance_m === 'number' &&
      Number.isFinite(p.distance_m)
    ) {
      const mark = marks.get(p.frame)
      if (!mark || p.point.some((v, i) => v !== mark.point[i])) continue
      mark.range = p.distance_m
      mark.obstructed = p.obstructed === true
      mark.threshold = typeof p.threshold_m === 'number' ? p.threshold_m : undefined
      mark.near = p.near === true
    }
  }
  for (const line of state?.dialogue ?? []) {
    const cited = line.evidence_ids ?? []
    for (const f of cited) add(f, '回答依据')
    link(cited[0], cited.at(-1))
  }
  for (const entry of Object.values(state?.sightings ?? {}))
    for (const f of entry.evidence_ids) add(f, '物体记录')
  for (const report of Object.values(state?.monitors ?? {})) {
    for (const f of report.observations) add(f, '沿途观察')
    link(report.observations[0], report.observations.at(-1))
  }
  for (const task of state?.tasks ?? []) {
    add(task.resume_anchor, '中断位置')
    task.evidence.forEach((f, i) => add(f, task.report_id ? '临时目标' : `阶段 ${i + 1}`))
    if (task.report_id) {
      for (const f of task.reference_frames ?? []) add(f, '观察汇报')
      const checked = task.review_anchor ?? task.evidence.at(-1)
      add(checked, task.review === 'matched' ? '近景确认' : '现场复核')
      link(task.reference_frames?.at(-1), checked)
    }
  }
  add(state?.home_anchor, '本局起点')
  const list = [...roles.keys()].sort((a, b) => frameNumber(a) - frameNumber(b))
  return { list, roles, links, marks }
}

type Options = ReturnType<typeof frames>
type Props = {
  id: string
  snap: Snapshot
  events: LogEvent[]
  close: () => void
  seek?: (t: number) => void
}

function EvidenceView({
  snap,
  id,
  options,
  label,
  exclude,
  onSelect,
  onJump,
  showPoint,
}: {
  snap: Snapshot
  id: string
  options: Options
  label: string
  exclude: string | null
  onSelect: (id: string) => void
  onJump?: () => void
  showPoint: boolean
}) {
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed'>('loading')
  const [retry, setRetry] = useState(0)
  const n = frameNumber(id)
  const role = options.roles.get(id)
  const mark = options.marks.get(id)
  const url = `/v1/runs/${snap.run.run_id}/frame?episode=${snap.number}&step=${n}&attempt=${snap.attempt}`
  return (
    <section className="evidence-view" aria-label={label}>
      <header>
        <label className="evidence-source">
          <Image size={15} aria-hidden="true" />
          <select aria-label={label} value={id} onChange={(e) => onSelect(e.target.value)}>
            {options.list.map((item) => (
              <option key={item} value={item} disabled={exclude === item}>
                {options.roles.get(item)} · 帧 {frameNumber(item)}
              </option>
            ))}
          </select>
          <ChevronDown size={14} aria-hidden="true" />
        </label>
        <time className="mono" title="仿真时间">
          {(n / 50).toFixed(2)} s
        </time>
      </header>
      <div className="evidence-surface">
        {status === 'failed' ? (
          <div className="evidence-error" role="alert">
            此帧暂未归档
            <button
              className="text-button"
              onClick={() => {
                setStatus('loading')
                setRetry((r) => r + 1)
              }}
            >
              重新读取
            </button>
          </div>
        ) : (
          <>
            {status === 'loading' && (
              <span className="evidence-loading" role="status">
                读取画面中…
              </span>
            )}
            <img
              key={retry}
              className="frame-shot"
              alt={`${role} · 帧 ${n}`}
              onLoad={() => setStatus('ready')}
              onError={() => setStatus('failed')}
              src={url}
            />
            {mark && showPoint && status === 'ready' && (
              <svg
                className="estimated-point"
                role="img"
                aria-label={'模型指向 · 帧 ' + n}
                viewBox="0 0 640 480"
                preserveAspectRatio="xMidYMid meet"
              >
                <g transform={`translate(${mark.point[0] * 0.64} ${mark.point[1] * 0.48})`}>
                  <circle r="16" />
                  <path d="M0 -22V-12 M0 22V12 M-22 0H-12 M22 0H12" />
                  <circle r="2" fill="currentColor" />
                </g>
              </svg>
            )}
          </>
        )}
      </div>
      <footer>
        <span className="mono" title={id}>
          STEP {n}
        </span>
        {onJump && (
          <button className="text-button" onClick={onJump} aria-label={`定位到帧 ${n}`}>
            <Play size={12} /> 定位录像
          </button>
        )}
      </footer>
      {mark && status === 'ready' && (
        <div className="estimate-detail">
          <div>
            <Crosshair size={14} aria-hidden="true" /> 模型定位
            {mark.range != null && <b className="mono">约 {mark.range.toFixed(2)} m</b>}
            {mark.range != null && (
              <span className={mark.near ? 'near' : 'far'}>
                {mark.obstructed ? '可能有遮挡' : mark.near ? '达到近景阈值' : '距离较远'}
              </span>
            )}
          </div>
          {mark.explanation && <p>{mark.explanation}</p>}
          {mark.threshold != null && <small>单目估距 · 近景阈值 {mark.threshold.toFixed(2)} m</small>}
        </div>
      )}
    </section>
  )
}

export function FrameDialog({ id, snap, events, close, seek }: Props) {
  const [one, setOne] = useState(id)
  const [two, setTwo] = useState<string | null>(null)
  const [showPoint, setShowPoint] = useState(true)
  const options = useMemo(() => frames(snap, id, events), [snap, id, events])
  const hasPoint = options.marks.has(one) || Boolean(two && options.marks.has(two))
  const start = () => {
    const other = options.links.get(one) ?? options.list.find((f) => f !== one)
    if (!other) return
    const sorted = [one, other].sort((a, b) => frameNumber(a) - frameNumber(b))
    setOne(sorted[0])
    setTwo(sorted[1])
  }
  const jump = (frame: string) =>
    seek
      ? () => {
          close()
          seek(frameNumber(frame) / 50)
        }
      : undefined
  return (
    <Dialog title={two ? '观测证据 · 双帧对照' : '观测证据 · 帧 ' + frameNumber(one)} close={close} wide>
      <div className="evidence-tools">
        <span>
          <LocateFixed size={14} /> #{String(snap.number).padStart(3, '0')}
          {two
            ? ' · 相隔 ' + (Math.abs(frameNumber(one) - frameNumber(two)) / 50).toFixed(2) + ' s'
            : ' · 本局观测'}
        </span>
        {hasPoint && (
          <button className="text-button" aria-pressed={showPoint} onClick={() => setShowPoint((v) => !v)}>
            <Crosshair size={14} /> {showPoint ? '隐藏标记' : '显示标记'}
          </button>
        )}
        {two && (
          <button
            className="text-button"
            onClick={() => {
              setOne(two)
              setTwo(one)
            }}
          >
            <ArrowLeftRight size={14} /> 交换
          </button>
        )}
        {options.list.length > 1 && (
          <button className="secondary" onClick={() => (two ? setTwo(null) : start())}>
            {two ? <Image size={14} /> : <Columns2 size={14} />} {two ? '单帧查看' : '双帧对照'}
          </button>
        )}
      </div>
      <div className={'evidence-gallery' + (two ? ' paired' : '')}>
        <EvidenceView
          key={one}
          snap={snap}
          id={one}
          exclude={two}
          options={options}
          showPoint={showPoint}
          label={two ? '第一张画面' : '查看画面'}
          onSelect={setOne}
          onJump={jump(one)}
        />
        {two && (
          <EvidenceView
            key={two}
            snap={snap}
            id={two}
            exclude={one}
            options={options}
            showPoint={showPoint}
            label="第二张画面"
            onSelect={setTwo}
            onJump={jump(two)}
          />
        )}
      </div>
      <p className="gallery-note">
        画面来自本次尝试的 G1+ 头部相机，时间按仿真时钟显示。
        {hasPoint && '定位和距离由模型估计，可能误认物体。'}
      </p>
    </Dialog>
  )
}
