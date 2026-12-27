import { useId, useState } from 'react'
import { Crosshair, Image, Play, Scan, SkipForward } from 'lucide-react'
import type { LogEvent } from './model'
import { duration } from './model'

type Point = { x: number; y: number; yaw: number; event: LogEvent }

export function RouteTrace({
  events,
  view,
  seek,
}: {
  events: LogEvent[]
  view: (id: string) => void
  seek?: (time: number) => void
}) {
  const id = useId().replaceAll(':', '_')
  const [selected, select] = useState<number | null>(null)
  // Local forward is up and left is left. This panel never requests an SDK
  // map, a final trajectory, or any scoring artifact.
  const points: Point[] = events.flatMap((event) => {
    const p = event.payload.local_pose
    return event.kind === 'geometry.estimate' && p ? [{ x: -p[1], y: -p[0], yaw: p[2], event }] : []
  })
  if (!points.length) return <p className="note">等待第一帧空间估计</p>
  const offset = Math.min(points.length - 1, selected ?? Infinity)
  const active = points[offset],
    first = points[0],
    e = active.event
  const dx = points.map((p) => p.x),
    dy = points.map((p) => p.y)
  const x0 = Math.min(...dx),
    x1 = Math.max(...dx),
    y0 = Math.min(...dy),
    y1 = Math.max(...dy)
  const scale = Math.min(64, 268 / (x1 - x0 || 1), 114 / (y1 - y0 || 1))
  const X = (p: Point) => 160 + (p.x - (x0 + x1) / 2) * scale
  const Y = (p: Point) => 74 + (p.y - (y0 + y1) / 2) * scale
  const path = (items: Point[]) => items.map((p) => X(p) + ',' + Y(p)).join(' ')
  const angle = (-active.yaw * 180) / Math.PI
  const distance = Math.hypot(active.x - first.x, active.y - first.y)
  const interval = scale < 8 ? 4 : scale < 16 ? 2 : 1
  const inspect = (ix: number) => select(ix === points.length - 1 ? null : ix)
  const hint = e.payload.anchor_match
    ? '匹配到起点'
    : e.payload.estimate === 'prior'
      ? '仅凭动作估计'
      : offset === 0
        ? '初始观测'
        : '视觉与动作融合'
  return (
    <section className="trace" aria-label="单目路线估计">
      <div className="trace-head">
        <Scan size={14} />
        <strong>估计路线</strong>
        <span className="spacer" />
        {selected !== null ? (
          <button onClick={() => select(null)}>
            <SkipForward size={12} />
            最新
          </button>
        ) : (
          <small>{points.length} 帧</small>
        )}
      </div>
      <svg
        viewBox="0 0 320 148"
        role="img"
        aria-label={`本局估计位置距起点约 ${distance.toFixed(2)} 米。${hint}，可能有累计误差。`}
        onClick={(event) => {
          const svg = event.currentTarget
          const matrix = svg.getScreenCTM()
          if (!matrix) return
          const mouse = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse())
          const d = points.map((p) => Math.hypot(X(p) - mouse.x, Y(p) - mouse.y))
          const closest = Math.min(...d)
          if (closest <= 25) inspect(d.indexOf(closest))
        }}
      >
        <defs>
          <pattern
            id={id + '-cells'}
            patternUnits="userSpaceOnUse"
            width={scale * interval}
            height={scale * interval}
            x={X(first)}
            y={Y(first)}
          >
            <path
              d={`M${scale * interval},0H0V${scale * interval}`}
              fill="none"
              stroke="#253642"
              strokeWidth="1"
            />
            <circle r="1.4" fill="#6887a2" />
          </pattern>
          <linearGradient id={id + '-color'} x1="0" y1="0" x2="0" y2="1" gradientUnits="objectBoundingBox">
            <stop stopColor="var(--mint)" />
            <stop offset="1" stopColor="var(--blue)" />
          </linearGradient>
        </defs>
        <rect width="320" height="148" fill={`url(#${id}-cells)`} />
        <g fill="none" strokeLinecap="round" strokeLinejoin="round">
          <polyline points={path(points)} stroke="#486378" strokeDasharray="3 4" strokeWidth="1.8" />
          <polyline
            points={path(points.slice(0, offset + 1))}
            stroke="var(--aqua)"
            strokeWidth="6"
            opacity=".14"
          />
          <polyline points={path(points.slice(0, offset + 1))} stroke="var(--mint)" strokeWidth="2" />
          <polyline
            points={path(points.slice(0, offset + 1))}
            stroke={`url(#${id}-color)`}
            strokeWidth="2"
          />
        </g>
        {points.map((p, i) => (
          <circle
            key={p.event.seq}
            cx={X(p)}
            cy={Y(p)}
            r={i === 0 ? 4 : 1.8}
            stroke="#10151d"
            fill={i === 0 ? 'var(--amber)' : i <= offset ? 'var(--aqua)' : '#577288'}
          >
            <title>
              帧 {p.event.step_id} · {duration(p.event.sim_time_s)}
            </title>
          </circle>
        ))}
        <g transform={`translate(${X(active)} ${Y(active)}) rotate(${angle})`}>
          <circle r="12" fill="var(--mint)" opacity=".15" />
          <path d="M0 -25 L20 -14 A25 25 0 0 0 -20 -14 L0 0 L20 -14 Z" opacity=".14" fill="var(--mint)" />
          <path d="M0 -9 L7 7 L0 4 L-7 7 Z" fill="var(--mint)" stroke="#0c141e" strokeWidth="1.5" />
        </g>
        <g transform="translate(9 131)" fill="var(--ink)" fontSize="9">
          <path d={`M0 -3V0H${scale * interval}V-3`} stroke="currentColor" fill="none" />
          <text y="11">{interval} m</text>
        </g>
      </svg>
      <div className="trace-readout">
        <Crosshair size={13} />
        <span>距起点约 {distance.toFixed(2)} m</span>
        <span className="spacer" />
        {hint}
      </div>
      <input
        type="range"
        min="0"
        max={points.length - 1}
        value={offset}
        disabled={points.length < 2}
        aria-label="选择路线观测帧"
        aria-valuetext={`帧 ${e.step_id}`}
        onChange={(e) => inspect(Number(e.target.value))}
      />
      <div className="trace-head">
        <span className="mono">{duration(e.sim_time_s)}</span>
        <span className="spacer" />
        {e.source_observation_id && (
          <button onClick={() => view(e.source_observation_id!)}>
            <Image size={13} />帧 {e.step_id}
          </button>
        )}
        {seek && e.sim_time_s != null && (
          <button onClick={() => seek(e.sim_time_s!)}>
            <Play size={12} />
            定位录像
          </button>
        )}
      </div>
      <p>仅根据本局 RGB 和动作估算，可能出现累计误差。</p>
    </section>
  )
}
