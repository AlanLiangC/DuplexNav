import { useEffect, useRef, useState } from 'react'
import { Check, Download, MapPin, Play, RefreshCw, Search } from 'lucide-react'
import { api } from './api'
import type { Notify } from './model'
import { Dot, IconButton, Spinner } from './ui'
import './abotn.css'

const splits = {
  outdoor: ['PointBench 室外', '距目标 ≤ 0.5 m，碰撞少于 3 次'],
  indoor: ['PointBench 室内', '距目标 ≤ 0.5 m，零碰撞'],
  poi: ['POIBench', '给定入口坐标，2 m 内到达，区域外碰撞终止'],
}
type Split = keyof typeof splits
type Task = { index: number; scene: string; task: string; poi: string }
type Catalog = Record<Split, Task[]>
type Job = {
  id: string
  split: Split
  index: number
  status: string
  current?: string
  selected: number
  scored: number
  reason?: string
}
type Row = {
  split: Split
  index: string
  success: string
  spl: string
  steps: string
  distance_m: string
  travel_m: string
  collisions: string
  reason: string
}
type Report = {
  rows: Row[]
  splits: Partial<Record<Split, { scored: number; successful: number; spl: number }>>
}
const running = (r: Job) => r.status === 'running' || r.status === 'queued'
const keys = Object.keys(splits) as Split[]
const pad = (n: number) => String(n).padStart(3, '0')
const pct = (n: number) => (100 * n).toFixed(1) + '%'
const message = (e: unknown) => (e instanceof Error ? e.message : '读取失败')

function Track({ src, at }: { src: string; at: number }) {
  const [path, set] = useState<number[][]>([])
  const [failed, fail] = useState(false)
  useEffect(() => {
    const abort = new AbortController()
    fetch(src + '/trajectory.csv', { signal: abort.signal })
      .then(async (r) => {
        if (!r.ok) throw Error()
        // The first three columns are step, x, y. Preserve metric aspect ratio.
        const points = (await r.text())
          .trim()
          .split(/\r?\n/)
          .slice(1)
          .map((row) => row.split(',').slice(1, 3).map(Number))
        const xs = points.map((p) => p[0]),
          ys = points.map((p) => p[1])
        const x = (Math.max(...xs) + Math.min(...xs)) / 2,
          y = (Math.max(...ys) + Math.min(...ys)) / 2
        const scale = Math.min(
          260 / Math.max(0.01, Math.max(...xs) - Math.min(...xs)),
          124 / Math.max(0.01, Math.max(...ys) - Math.min(...ys)),
        )
        set(points.map(([a, b]) => [150 + (a - x) * scale, 80 - (b - y) * scale]))
      })
      .catch(() => {
        if (!abort.signal.aborted) fail(true)
      })
    return () => abort.abort()
  }, [src])
  if (failed) return <p>轨迹读取失败</p>
  if (!path.length) return <Spinner />
  const here = Math.min(at, path.length - 1)
  const [x, y] = path[here]
  return (
    <svg className="ab-map" viewBox="0 0 300 160" role="img" aria-label="实际行走轨迹，圆点跟随视频进度">
      <polyline
        points={path.join(' ')}
        fill="none"
        stroke="#53677e"
        strokeWidth="3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <polyline
        points={path.slice(0, here + 1).join(' ')}
        fill="none"
        stroke="var(--mint)"
        strokeWidth="3"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx={path[0][0]} cy={path[0][1]} r="4" fill="#fff" />
      <circle
        cx={path.at(-1)![0]}
        cy={path.at(-1)![1]}
        r="6"
        fill="none"
        stroke="var(--aqua)"
        strokeWidth="2"
      />
      <circle cx={x} cy={y} r="10" fill="#5bf0ca33" />
      <circle cx={x} cy={y} r="4.5" fill="var(--mint)" />
    </svg>
  )
}

function Replay({ src, row }: { src: string; row: Row }) {
  const [step, setStep] = useState(0)
  const [error, fail] = useState(false)
  return (
    <>
      <div className="ab-grid">
        <div className="ab-film">
          <video
            controls
            playsInline
            muted
            preload="auto"
            aria-label="ABotN 前视回放"
            src={src + '/playback.mp4'}
            onError={() => fail(true)}
            onTimeUpdate={(e) => setStep(Math.min(+row.steps, Math.floor(e.currentTarget.currentTime * 5)))}
          />
          {error && <p>浏览器未能播放，请下载 MP4 查看。</p>}
        </div>
        <div className="ab-side">
          <div className="ab-line">
            <b>实际轨迹</b>
            <code>
              步 {step} / {row.steps}
            </code>
          </div>
          <Track src={src} at={step} />
          <div className="ab-line ab-note">
            <span>
              ● 起点　<span className="ab-end">○ 终点</span>
            </span>
            <span>每步一帧 · 5 FPS</span>
          </div>
          <div className="ab-stats">
            <span>
              完整成功
              <b className={row.success === '1' ? 'ab-ok' : 'red'}>{row.success === '1' ? '是' : '否'}</b>
            </span>
            <span>
              SPL<b>{pct(+row.spl)}</b>
            </span>
            <span>
              行程<b>{(+row.travel_m).toFixed(2)} m</b>
            </span>
            <span>
              剩余距离<b>{(+row.distance_m).toFixed(2)} m</b>
            </span>
            <span>
              碰撞<b>{row.collisions} 次</b>
            </span>
            <span>
              终止状态
              <b>{row.reason === 'collision' ? '碰撞' : row.reason === 'stop' ? '到达' : '未到达'}</b>
            </span>
          </div>
        </div>
      </div>
      <div className="ab-links">
        <Download size={15} />
        {Object.entries({
          'playback.mp4': '视频',
          'result.json': '官方评分',
          'trajectory.csv': '轨迹',
          'decisions.jsonl': '决策',
          'events.jsonl': '事件',
        }).map(([file, label]) => (
          <a key={file} href={src + '/' + file} download={file}>
            {label}
          </a>
        ))}
      </div>
    </>
  )
}

export function ABotN({ ready, notify }: { ready: boolean; notify: Notify }) {
  const [catalog, setCatalog] = useState<Catalog>()
  const [jobs, setJobs] = useState<Job[]>([])
  const [report, setReport] = useState<Report>()
  const [batch, setBatch] = useState('')
  const [split, setSplit] = useState<Split>('outdoor')
  const [index, select] = useState(1)
  const [query, search] = useState('')
  const [error, setError] = useState('')
  const [starting, start] = useState(false)
  const [revision, refresh] = useState(0)
  const initial = useRef(true)
  const list = useRef<HTMLDivElement>(null)
  const job = jobs.find((r) => r.id === batch)
  const busy = jobs.find(running)
  const completed = job?.status === 'completed' ? job.id : ''
  const pick = (r: Job) => {
    setBatch(r.id)
    setSplit(r.split)
    select(r.index)
    search('')
    setReport(undefined)
  }
  useEffect(() => {
    let active = true
    api<Catalog>('/abotn/catalog')
      .then((c) => {
        if (active) setCatalog(c)
      })
      .catch((e) => {
        if (active) setError(message(e))
      })
    const update = () =>
      api<Job[]>('/abotn/runs')
        .then((data) => {
          if (!active) return
          setJobs(data)
          if (initial.current) {
            initial.current = false
            const hash = new URLSearchParams(location.hash.slice(1))
            const selected = data.find((r) => r.id === hash.get('batch')) || data[0]
            if (selected) pick(selected)
            const track = hash.get('track') as Split
            if (keys.includes(track)) setSplit(track)
            const n = Number(hash.get('case'))
            if (Number.isInteger(n) && n > 0) select(n)
          }
        })
        .catch((e) => {
          if (active) setError(message(e))
        })
    void update()
    const interval = window.setInterval(
      () => {
        if (!document.hidden) void update()
      },
      busy ? 1800 : 8000,
    )
    return () => {
      active = false
      clearInterval(interval)
    }
  }, [revision, !!busy])
  useEffect(() => {
    if (!completed) return
    let active = true
    api<Report>('/abotn/runs/' + completed)
      .then((r) => {
        if (active) setReport(r)
      })
      .catch((e) => {
        if (active) setError(message(e))
      })
    return () => {
      active = false
    }
  }, [completed, revision])
  useEffect(() => {
    if (catalog?.[split] && !catalog[split].some((t) => t.index === index)) select(1)
    if (initial.current || !catalog) return
    const hash = new URLSearchParams(location.hash.slice(1))
    hash.set('page', 'abotn')
    hash.set('track', split)
    hash.set('case', String(index))
    if (batch) hash.set('batch', batch)
    history.replaceState({}, '', '#' + hash)
    list.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest' })
  }, [split, index, batch, catalog])
  const launch = async () => {
    start(true)
    try {
      const r = await api<{ id: string }>('/abotn/runs', { split, index })
      setReport(undefined)
      setBatch(r.id)
      setError('')
      refresh((n) => n + 1)
      notify('已提交评测，正在载入 3DGS 场景', 'ok')
    } catch (e) {
      notify(message(e), 'warn')
    } finally {
      start(false)
    }
  }
  const rows = new Map(report?.rows.filter((r) => r.split === split).map((r) => [+r.index, r]))
  const row = rows.get(index)
  const aggregate = report?.splits[split]
  const task = catalog?.[split].find((t) => t.index === index)
  const options =
    catalog?.[split].filter((t) =>
      [pad(t.index), t.task, t.scene, t.poi].some((v) =>
        v.toLowerCase().includes(query.trim().toLowerCase()),
      ),
    ) ?? []
  const src = '/v1/abotn/runs/' + completed + '/' + split + '/' + index
  const pending = job && running(job)
  const retry = () => {
    setError('')
    refresh((n) => n + 1)
  }
  return (
    <section className="page ab-page">
      <div className="ab-line ab-heading">
        <div>
          <h1>ABotN-Bench</h1>
          <p>三维场景评测 · DuplexNav PointNav</p>
        </div>
        <div className="ab-line ab-batch">
          <select
            aria-label="选择 ABotN 运行"
            value={batch}
            onChange={(e) => pick(jobs.find((r) => r.id === e.target.value)!)}
          >
            {!jobs.length && <option value="">暂无运行记录</option>}
            {jobs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.id} · {r.scored}/{r.selected}
              </option>
            ))}
          </select>
          <IconButton label="刷新 ABotN 运行" onClick={retry}>
            <RefreshCw size={16} />
          </IconButton>
        </div>
      </div>
      {error && (
        <p role="alert" className="red">
          {error}{' '}
          <button className="secondary" onClick={retry}>
            重试
          </button>
        </p>
      )}
      <div className="ab-splits">
        {keys.map((key) => (
          <button
            key={key}
            aria-pressed={split === key}
            onClick={() => {
              setSplit(key)
              search('')
              select(Number(report?.rows.find((r) => r.split === key)?.index || 1))
            }}
          >
            <span>{splits[key][0]}</span>
            <code>{catalog?.[key].length ?? '…'}</code>
          </button>
        ))}
      </div>
      <div className="ab-layout">
        <aside className="card">
          <label>
            <Search size={16} />
            <input
              value={query}
              onChange={(e) => search(e.target.value)}
              type="search"
              placeholder="编号、场景或商户"
              aria-label="搜索 ABotN 任务"
            />
          </label>
          <div className="ab-list" ref={list}>
            {options.map((t) => (
              <button
                key={t.index}
                aria-current={t.index === index ? 'true' : undefined}
                onClick={() => select(t.index)}
              >
                <code>#{pad(t.index)}</code>
                <span>
                  {t.poi || t.scene}
                  <small>
                    {t.poi ? t.scene + ' · ' : ''}
                    {t.task}
                  </small>
                </span>
                {rows.has(t.index) &&
                  (rows.get(t.index)?.success === '1' ? (
                    <Check className="ab-ok" size={16} />
                  ) : (
                    <Dot color="amber" />
                  ))}
              </button>
            ))}
            {!options.length && <p>{catalog ? '没有匹配的任务' : '正在读取任务'}</p>}
          </div>
        </aside>
        <article className="card">
          <div className="ab-line ab-detail">
            <div>
              <h2>
                <MapPin size={17} />#{pad(index)}　{task?.poi || task?.scene}
              </h2>
              <p>{splits[split][1]}</p>
            </div>
            <button className="primary" disabled={!task || !ready || !!busy || starting} onClick={launch}>
              {starting || busy ? <Spinner /> : <Play size={16} />}{' '}
              {starting ? '提交中' : busy ? '评测中' : '评测此任务'}
            </button>
          </div>
          {!ready && (
            <p className="ab-tip">
              回放可用。新评测请先启动导航服务 <code>bash scripts/stack.sh up nav</code>
            </p>
          )}
          {completed && row ? (
            <Replay key={src} src={src} row={row} />
          ) : (
            <div className="ab-empty" role="status">
              {pending || starting || (!report && completed) ? <Spinner /> : <MapPin size={30} />}
              <b>
                {pending
                  ? `正在评测 · ${job.current ?? job.id}`
                  : job?.status === 'failed' || job?.status === 'aborted'
                    ? '评测未完成'
                    : !job
                      ? '选择任务开始评测'
                      : !report
                        ? '正在读取记录'
                        : '本次运行未包含该任务'}
              </b>
              <span>
                {pending
                  ? `已完成 ${job.scored} / ${job.selected} · 场景首次加载需要一些时间`
                  : job?.reason || '选择其他任务或发起新的评测'}
              </span>
            </div>
          )}
          {aggregate && (
            <div className="ab-summary">
              本批 · {splits[split][0]}{' '}
              <span>
                成功{' '}
                <b>
                  {aggregate.successful} / {aggregate.scored}
                </b>
              </span>
              <span>
                平均 SPL <b>{pct(aggregate.spl)}</b>
              </span>
            </div>
          )}
        </article>
      </div>
    </section>
  )
}
