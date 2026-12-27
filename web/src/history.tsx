import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  ArrowRight,
  ArrowLeftRight,
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleX,
  Download,
  ExternalLink,
  FileDown,
  FileText,
  Film,
  Folder,
  GalleryHorizontalEnd,
  GitCompareArrows,
  Hash,
  History as HistoryIcon,
  ListFilter,
  RefreshCw,
  RotateCcw,
  X,
} from 'lucide-react'
import { api, fileUrl } from './api'
import type { Target } from './api'
import { families, localDate, modes, ongoing, pad, percent, profiles, reason, statusText } from './model'
import type { Artifact, Catalog, Notify, Results, Run, Summary } from './model'
import { Dialog, Dot, IconButton, Select, Spinner } from './ui'
import { Pages, SearchField } from './library'
import { PairPlayer } from './pairPlayer'

type OpenRun = (t: Target) => void
type Props = { catalog: Catalog; runs: Run[]; open: OpenRun; notify: Notify }
const byteText = (v: number) =>
  v < 1024 ? v + ' B' : v < 1048576 ? Math.ceil(v / 1024) + ' KB' : (v / 1048576).toFixed(1) + ' MB'
export function useFiles(id?: string, n?: number, attempt?: number | null, final?: boolean) {
  const [state, set] = useState<{ key: string; files: Artifact[] }>({ key: '', files: [] })
  const key = id + '-' + n + '-' + attempt
  useEffect(() => {
    if (!id) return
    let stop = false
    const update = () =>
      api<{ files: Artifact[] }>(
        `/runs/${id}/artifacts${n ? '?episode=' + n + (attempt ? '&attempt=' + attempt : '') : ''}`,
      )
        .then((v) => {
          if (!stop) set({ key, files: v.files })
        })
        .catch(() => {
          if (!stop) set({ key, files: [] })
        })
    void update()
    const t = final ? 0 : setInterval(update, 6500)
    return () => {
      stop = true
      clearInterval(t)
    }
  }, [id, n, attempt, key, final])
  return state.key === key ? state.files : []
}
function useResults(run: Run | undefined, notify: Notify) {
  const [data, set] = useState<{ id: string; result: Results } | null>(null)
  const id = run?.run_id,
    active = ongoing(run)
  useEffect(() => {
    if (!id) return
    let stop = false
    const update = () =>
      api<Results>(`/runs/${id}/results`)
        .then((result) => {
          if (!stop) set({ result, id })
        })
        .catch((e) => {
          if (!stop) notify(e.message, 'warn')
        })
    void update()
    const t = active ? setInterval(update, 9000) : 0
    return () => {
      stop = true
      clearInterval(t)
    }
  }, [id, active, notify])
  return data?.id === id ? data?.result : undefined
}
export function FileList({ run, files }: { run: Run; files: Artifact[] }) {
  if (!files.length)
    return (
      <div className="empty-box">
        <Folder size={22} />
        尚无可下载的归档
      </div>
    )
  return (
    <div className="file-groups">
      {[false, true].map((isLocal) => {
        const list = files.filter((f) => f.path.includes('/') === isLocal)
        if (!list.length) return null
        return (
          <section key={String(isLocal)}>
            <h3>{isLocal ? '本局归档' : '整组运行'}</h3>
            {list.map((f) => {
              const Icon = f.name.endsWith('mp4') ? Film : f.name.endsWith('csv') ? FileDown : FileText
              return (
                <div className="file-row" key={f.path}>
                  <Icon size={16} />
                  <span className="mono">{f.name}</span>
                  <small>{byteText(f.bytes)}</small>
                  {['html', 'mp4', 'png', 'jpg'].some((ext) => f.name.endsWith(ext)) && (
                    <a
                      title="在新标签页打开"
                      target="_blank"
                      rel="noreferrer"
                      href={fileUrl(run.run_id, f.path)}
                    >
                      <ExternalLink size={15} />
                    </a>
                  )}
                  <a
                    download={f.name}
                    title={'下载 ' + f.name}
                    href={fileUrl(run.run_id, f.path) + '?download=true'}
                  >
                    <Download size={16} />
                  </a>
                </div>
              )
            })}
          </section>
        )
      })}
    </div>
  )
}
export function RunStatus({ run: r }: { run: Run }) {
  return (
    <span className={'run-status ' + r.status}>
      <Dot color={ongoing(r) ? 'mint' : r.status === 'completed' ? 'gray' : 'amber'} pulse={ongoing(r)} />
      {statusText[r.status] || r.status}
    </span>
  )
}
export function ResultBadge({ row }: { row: Summary }) {
  if (row.success == null)
    return <span className="result-badge muted">{statusText[row.status] || row.status}</span>
  return (
    <span className={'result-badge ' + (row.success ? 'good' : 'bad')}>
      {row.success ? <Check size={13} /> : <CircleX size={13} />}
      {row.success ? '成功' : '失败'}{' '}
      <code>
        {row.earned}/{row.possible}
      </code>
    </span>
  )
}
function configText(r: Run) {
  return `${profiles[r.profile]}${stopLabel(r)} · ${r.arc_limit_m} m · ${r.observer} · seed ${r.seed}`
}
function stopLabel(r: Run) {
  if (r.room_search) return ' · 门口探索'
  return r.stop_rule === 'direct' ? ' · 整句直停' : r.stop_rule === 'staged' ? ' · 分阶段直停' : ''
}
const serviceNames: Record<string, string> = {
  nav: '导航',
  vision: '视觉',
  brain: '语音对话',
  talker: '语音合成',
  asr: '流式转写',
  asr_zh: '整句复核',
  moge: '单目深度',
}
export function RunMeta({ run: r }: { run: Run }) {
  return (
    <div className="run-meta">
      <code>{r.run_id}</code>
      <div>
        {modes[r.mode]} · {r.profile === 'grid' ? '真值诊断' : configText(r)}
      </div>
      <small>
        {r.release} · {localDate(r.created)} · {r.managed ? 'Web' : 'CLI'}
      </small>
      {r.source && (
        <details className="model-list">
          <summary>{r.mode === 'oracle_debug' ? '调试版本' : '模型配置与版本'}</summary>
          {Object.entries(r.serving || {}).map(([key, item]) => (
            <div key={key}>
              <span>{serviceNames[key] || key}</span>
              <b>{item.repo.split('/').at(-1)}</b>
              <code title={item.revision || ''}>{item.revision?.slice(0, 10) || '—'}</code>
            </div>
          ))}
          <div>
            <span>代码</span>
            <b>SHA256</b>
            <code title={r.source}>{r.source.slice(0, 10)}</code>
          </div>
          {r.mode === 'duplex_lab' && <small>语音配置可选，是否启用请查看本局时间线。</small>}
        </details>
      )}
    </div>
  )
}
function runTotals(r: Run) {
  const c = r.counts
  const unscored = ['unscored', 'ended', 'aborted', 'unfinished', 'failed'].reduce(
    (x, k) => x + (c[k] || 0),
    0,
  )
  const done = (c.completed || 0) + unscored
  const missing = c.not_run ?? Math.max(0, r.episode_ids.length - done - (c.pending || 0))
  return { unscored, done, missing }
}
function Counters({ run: r }: { run: Run }) {
  const { unscored, done, missing } = runTotals(r)
  const scored = r.micro.scored ?? 0
  return (
    <div className="counters">
      {[
        ['已结束', done],
        ['未运行', missing],
        ['未评分', unscored],
        ['重试', r.retry_count ?? 0],
        ['失败', scored - (r.micro.successful || 0)],
        ['成功率', percent(r.micro.sr)],
      ].map(([name, v]) => (
        <div key={name}>
          <small>{name}</small>
          <b>{v}</b>
        </div>
      ))}
    </div>
  )
}
type InfoProps = {
  run: Run
  catalog: Catalog
  open: OpenRun
  close: () => void
  notify: Notify
  copy: (r: Run, n: number) => void
}
export function RunInfo({ run: r, catalog, open, notify, copy, close }: InfoProps) {
  const details = useResults(r, notify)
  const [q, query] = useState('')
  const [filter, setFilter] = useState('')
  const [page, setPage] = useState(0)
  const [downloads, setDownloads] = useState(false)
  const [attempts, setAttempts] = useState<number | null>(null)
  const first = r.episode_ids[0]
  const files = useFiles(r.run_id, first, undefined, !ongoing(r))
  const workers = details?.workers.filter((w) => w.status === 'loading') ?? []
  const rows =
    details?.rows.filter((row) => {
      const ep = catalog.episodes.find((e) => e.number === row.number)
      const text = q.trim().toLowerCase().replace(/^#/, '')
      if (
        text &&
        (/^\d+$/.test(text)
          ? row.number !== Number(text)
          : ![ep?.scene, ep?.instruction, ep?.instruction_zh, row.reason, reason(row.reason)]
              .join(' ')
              .toLowerCase()
              .includes(text))
      )
        return false
      return (
        !filter ||
        (filter === 'success' && row.success === 1) ||
        (filter === 'failure' && row.success === 0) ||
        (filter === 'retry' && (row.attempts ?? 0) > 1) ||
        (filter === 'unscored' &&
          ['unscored', 'unfinished', 'aborted', 'ended', 'failed'].includes(row.status)) ||
        filter === row.status
      )
    }) ?? []
  const size = 8
  const view = (n: number, a?: number) => {
    close()
    open({ id: r.run_id, n, attempt: a })
  }
  const current = Math.min(page, Math.max(0, Math.ceil(rows.length / size) - 1))
  return (
    <Dialog title="运行详情" close={close} wide>
      <div className="info-top">
        <RunMeta run={r} />
        <RunStatus run={r} />
      </div>
      <Counters run={r} />
      {r.opening && (
        <p className="note opening-copy">
          <span className="opening-badge">出发前指令</span>
          {r.opening.text || '载入并暂停'}
        </p>
      )}
      {r.mode !== 'home10_eval' && (
        <p className="note">
          {r.mode === 'duplex_lab'
            ? '交互实验的原任务得分仅供参考，回执和恢复指标见 interaction.json。'
            : '真值诊断使用栅格几何，不参与基准评分。'}
        </p>
      )}
      {r.reason && <p className="note amber">{reason(r.reason)}</p>}
      <div className="row info-actions">
        <button
          className={'secondary ' + (downloads ? 'selected' : '')}
          onClick={() => setDownloads(!downloads)}
        >
          {downloads ? <X size={15} /> : <Download size={15} />}
          {downloads ? '收起归档' : '下载报告'}
        </button>
        {files.some((f) => f.name === 'report.html') && (
          <a
            className="text-button"
            href={fileUrl(r.run_id, 'report.html')}
            rel="noreferrer"
            target="_blank"
          >
            原始报告 <ArrowUpRight size={14} />
          </a>
        )}
        <div className="spacer" />
        {ongoing(r) && (
          <button className="primary" onClick={() => view(workers[0]?.number || first)}>
            查看运行 <ArrowRight size={15} />
          </button>
        )}
      </div>
      {downloads ? (
        <FileList run={r} files={files.filter((f) => !f.path.includes('/'))} />
      ) : (
        <>
          <div className="filters">
            <SearchField
              label="任务 ID、场景或终止原因"
              text={q}
              setText={(x) => {
                query(x)
                setPage(0)
              }}
            />
            <Select
              label="筛选评分结果"
              value={filter}
              align="right"
              choices={[
                { id: '', name: '所有结果', icon: <ListFilter size={15} /> },
                { id: 'failure', name: '失败' },
                { id: 'success', name: '成功' },
                { id: 'unscored', name: '未评分' },
                { id: 'not_run', name: '未运行' },
                { id: 'pending', name: '执行中' },
                { id: 'retry', name: '重试' },
              ]}
              onSelect={(x) => {
                setFilter(x)
                setPage(0)
              }}
            />
          </div>
          {!details ? (
            <div className="empty-box">
              <Spinner />
              读取结果
            </div>
          ) : !rows.length ? (
            <div className="empty-box">无匹配记录</div>
          ) : (
            <div className="rows">
              {rows.slice(current * size, current * size + size).map((row) => {
                const ep = catalog.episodes.find((e) => e.number === row.number)!
                return (
                  <div className="result-wrap" key={row.number}>
                    <div className="result-row">
                      <button
                        onClick={() => view(row.number)}
                        disabled={!row.attempts && !workers.some((w) => w.number === row.number)}
                      >
                        <code>#{pad(row.number)}</code>
                        <span className="result-scene">{ep.scene}</span>
                        <span className="result-family">{families[ep.family]}</span>
                        <span className="why" title={row.reason || ''}>
                          {reason(row.reason)}
                        </span>
                        <ResultBadge row={row} />
                      </button>
                      {(row.attempts || 0) > 1 && (
                        <button
                          className="text-button"
                          onClick={() => setAttempts(attempts === row.number ? null : row.number)}
                        >
                          {row.attempts} 次
                        </button>
                      )}
                      <IconButton
                        label={'复用任务 ' + pad(row.number)}
                        onClick={() => {
                          close()
                          copy(r, row.number)
                        }}
                      >
                        <RotateCcw size={14} />
                      </IconButton>
                      <IconButton
                        label={'打开任务 ' + pad(row.number)}
                        disabled={!row.attempts && !workers.some((w) => w.number === row.number)}
                        onClick={() => view(row.number)}
                      >
                        <ChevronRight size={15} />
                      </IconButton>
                    </div>
                    {attempts === row.number && (
                      <div className="row attempt-row">
                        {Array.from({ length: row.attempts! }, (_, i) => (
                          <button className="secondary" key={i} onClick={() => view(row.number, i + 1)}>
                            第 {i + 1} 次
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
          <Pages page={current} count={rows.length} size={size} change={setPage} />
        </>
      )}
    </Dialog>
  )
}

export function History({
  runs,
  inspect,
  refresh,
}: {
  runs: Run[]
  inspect: (id: string) => void
  refresh: () => Promise<void>
}) {
  const [q, query] = useState('')
  const [filter, setFilter] = useState('')
  const [busy, setBusy] = useState(false)
  const [page, setPage] = useState(0)
  const key = q.trim().replace(/^#/, '').toLowerCase()
  const filtered = runs.filter(
    (r) =>
      (!filter ||
        filter === r.mode ||
        (filter === 'active' && ongoing(r)) ||
        (filter === 'full' && r.mode === 'home10_eval' && r.episode_ids.length === 400)) &&
      (!key ||
        r.run_id.toLowerCase().includes(key) ||
        r.opening?.text?.toLowerCase().includes(key) ||
        profiles[r.profile].toLowerCase().includes(key) ||
        r.episode_ids.includes(Number(key))),
  )
  const size = 12
  return (
    <section className="page history">
      <div className="title-row">
        <div>
          <h1>运行记录</h1>
          <p>
            {runs.length} 组实验 · {runs.filter(ongoing).length} 组运行中
          </p>
        </div>
        <div className="spacer" />
        <button
          className="secondary"
          disabled={busy}
          onClick={async () => {
            setBusy(true)
            try {
              await refresh()
            } finally {
              setBusy(false)
            }
          }}
        >
          <RefreshCw size={15} className={busy ? 'spin' : ''} />
          刷新
        </button>
      </div>
      <div className="filters">
        <SearchField
          label="搜索运行 ID、策略或任务编号"
          text={q}
          setText={(s) => {
            query(s)
            setPage(0)
          }}
        />
        <Select
          label="运行模式"
          align="right"
          choices={[
            { id: '', name: '全部模式' },
            { id: 'active', name: '运行中' },
            { id: 'full', name: 'Home10 全量' },
            ...Object.entries(modes).map(([id, name]) => ({ id, name })),
          ]}
          value={filter}
          onSelect={(s) => {
            setFilter(s)
            setPage(0)
          }}
        />
      </div>
      <div className="run-list card">
        {!filtered.length && (
          <div className="empty-box">
            <HistoryIcon size={26} />
            {runs.length ? '无匹配记录' : '尚无运行记录'}
          </div>
        )}
        {filtered.slice(page * size, page * size + size).map((r) => {
          const count = r.episode_ids.length
          const { unscored, done } = runTotals(r)
          return (
            <button key={r.run_id} className="history-row" onClick={() => inspect(r.run_id)}>
              <div className="run-identity">
                <RunStatus run={r} />
                <small>{localDate(r.created)}</small>
              </div>
              <div className="run-name">
                <b>{r.run_id}</b>
                <small>
                  {count === 1 ? '#' + pad(r.episode_ids[0]) + ' · ' : ''}
                  {modes[r.mode]} · {profiles[r.profile]}
                  {stopLabel(r)}
                  {r.opening && ' · 自定指令'}
                </small>
              </div>
              <div className="run-numbers">
                <div>
                  <span>
                    {done}/{count} 局
                  </span>
                  <small>{unscored} 未评分</small>
                </div>
                <div className="track">
                  <i style={{ width: (done / count) * 100 + '%' }} />
                </div>
              </div>
              <div className="run-sr">
                <b>{r.mode === 'oracle_debug' ? '—' : percent(r.micro.sr)}</b>
                <small>{r.mode === 'duplex_lab' ? '原任务成功率' : '成功率'}</small>
              </div>
              <ChevronRight size={16} />
            </button>
          )
        })}
      </div>
      <Pages count={filtered.length} page={page} change={setPage} size={size} />
    </section>
  )
}

export type Pair = { n: number; a: Summary; b: Summary; episode: Catalog['episodes'][number] }
function downloadPairs(left: Run, right: Run, pairs: Pair[]) {
  const escape = (value: unknown) => {
    const text = String(value ?? '')
    const safe = typeof value === 'string' && /^\s*[=+\-@]/.test(text) ? "'" + text : text
    return '"' + safe.replaceAll('"', '""') + '"'
  }
  const data = [
    [
      'number',
      'scene',
      'family',
      'a_run',
      'a_success',
      'a_earned',
      'a_possible',
      'a_reason',
      'b_run',
      'b_success',
      'b_earned',
      'b_possible',
      'b_reason',
    ],
    ...pairs.map((p) => [
      p.n,
      p.episode.scene,
      p.episode.family,
      left.run_id,
      p.a.success,
      p.a.earned,
      p.a.possible,
      p.a.reason,
      right.run_id,
      p.b.success,
      p.b.earned,
      p.b.possible,
      p.b.reason,
    ]),
  ]
    .map((row) => row.map(escape).join(','))
    .join('\r\n')
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob(['\ufeff', data], { type: 'text/csv;charset=utf-8' }))
  link.download = 'home10-' + left.run_id + '-vs-' + right.run_id + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 15000)
}

function pairedTotal(matches: Pair[], side: 'a' | 'b') {
  const rows = matches.map((p) => p[side])
  const success = rows.reduce((t, r) => t + (r.success || 0), 0)
  const earned = rows.reduce((t, r) => t + (r.earned || 0), 0)
  const possible = rows.reduce((t, r) => t + (r.possible || 0), 0)
  return {
    success,
    earned,
    possible,
    rate: success / rows.length,
    credit: possible ? earned / possible : null,
  }
}

type PairedStats = {
  shared: number
  scored_pairs: number
  clusters: number
  both_successful: number
  both_failed: number
  delta_sr_ci95: [number, number] | null
  delta_score_fraction: number | null
  delta_score_ci95: [number, number] | null
  resamples: number
  bootstrap_seed: number
}
function usePairedStats(left?: Run, right?: Run) {
  const [state, set] = useState<{ key: string; stats?: PairedStats; error?: string }>()
  const key =
    left &&
    right &&
    left.mode === 'home10_eval' &&
    right.mode === 'home10_eval' &&
    left.release === right.release &&
    !ongoing(left) &&
    !ongoing(right)
      ? new URLSearchParams({ a: left.run_id, b: right.run_id }).toString()
      : ''
  useEffect(() => {
    if (!key) return
    let stopped = false
    api<PairedStats>('/comparisons?' + key)
      .then((stats) => {
        if (!stopped) set({ key, stats })
      })
      .catch((e) => {
        if (!stopped) set({ key, error: e.message })
      })
    return () => {
      stopped = true
    }
  }, [key])
  return state?.key === key ? state : undefined
}

const points = (x: number) => (x > 0 ? '+' : '') + (x * 100).toFixed(2)
function PairIntervals({ stats }: { stats: PairedStats }) {
  const [explain, setExplain] = useState(false)
  if (!stats.delta_sr_ci95 || !stats.delta_score_ci95 || stats.delta_score_fraction == null) return null
  return (
    <div className="paired-ci">
      <button onClick={() => setExplain((v) => !v)} aria-expanded={explain}>
        <span>成功率差的 95% 置信区间</span>
        <b>{stats.delta_sr_ci95.map(points).join(' 至 ')} 个百分点</b>
        <span className="spacer" />
        <span>{stats.clusters} 个场景 · 配对重采样</span>
        <ChevronRight size={15} />
      </button>
      {explain && (
        <div className="ci-detail">
          <div>
            <strong>得分率变化</strong>
            <span>{points(stats.delta_score_fraction)} 个百分点</span>
            <span>95% 区间为 {stats.delta_score_ci95.map(points).join(' 至 ')} 个百分点。</span>
          </div>
          <div>
            <strong>配对范围</strong>
            <span>
              重合任务 {stats.shared} 局，均有评分 {stats.scored_pairs} 局。其中两组均成功{' '}
              {stats.both_successful} 局，均失败 {stats.both_failed} 局。
            </span>
          </div>
          <div>
            <strong>计算方式</strong>
            <span>
              按场景有放回抽样 {stats.resamples} 次，种子 {stats.bootstrap_seed}，计算每次 B 减 A 的差值，取
              2.5% 和 97.5% 分位数。下方筛选只影响逐局列表和导出。
            </span>
          </div>
        </div>
      )}
    </div>
  )
}

function PairTotals({ matches, stats }: { matches: Pair[]; stats?: PairedStats }) {
  const a = pairedTotal(matches, 'a')
  const b = pairedTotal(matches, 'b')
  const delta = b.rate - a.rate
  return (
    <div className="pair-totals card">
      <div className="pair-shift">
        <small>成功率变化 · B − A</small>
        <strong className={delta < 0 ? 'negative' : ''}>
          {points(delta)}
          <small> 个百分点</small>
        </strong>
      </div>
      {[a, b].map((r, i) => (
        <div key={i} className="pair-score">
          <b>{i ? 'B' : 'A'}</b>
          <span>
            <small>完整成功</small>
            <strong>
              {r.success} / {matches.length}
            </strong>
            <small>{percent(r.rate)}</small>
          </span>
          <span>
            <small>累计得分</small>
            <strong>{r.possible ? r.earned + ' / ' + r.possible : '—'}</strong>
            <small>{percent(r.credit)}</small>
          </span>
        </div>
      ))}
      {stats && stats.scored_pairs === matches.length && <PairIntervals stats={stats} />}
    </div>
  )
}
function StatBar({
  name,
  matches,
  selected,
  choose,
}: {
  name: string
  matches: Pair[]
  selected: boolean
  choose: () => void
}) {
  const n = matches.length
  const a = n ? matches.reduce((x, p) => x + (p.a.success || 0), 0) / n : null
  const b = n ? matches.reduce((x, p) => x + (p.b.success || 0), 0) / n : null
  return (
    <button
      type="button"
      disabled={!n}
      aria-label={'筛选' + name}
      aria-pressed={selected}
      className="stat-bar"
      onClick={choose}
    >
      <span>
        {name}
        <small>n = {n}</small>
      </span>
      <div>
        {[a, b].map((value, i) => (
          <div key={i}>
            <div className="track">
              <i style={{ width: percent(value ?? 0) }} />
            </div>
            <code>{percent(value)}</code>
          </div>
        ))}
      </div>
    </button>
  )
}
export function Compare({ runs, catalog, open, notify }: Props) {
  const [mode, setMode] = useState('home10_eval')
  const options = useMemo(
    () =>
      runs
        .filter((r) => r.mode === mode)
        .sort((a, b) => b.episode_ids.length - a.episode_ids.length)
        .map((r) => ({ id: r.run_id, name: r.run_id, detail: configText(r) })),
    [runs, mode],
  )
  const [a0, setA] = useState('')
  const [b0, setB] = useState('')
  const [changed, setChanged] = useState(false)
  const [filter, setFilter] = useState('')
  const [term, setTerm] = useState('')
  const [view, setView] = useState<Pair | null>(null)
  const [page, setPage] = useState(0)
  const left = runs.find(
    (r) => r.run_id === (a0 || options.find((o) => o.id.includes('h10-lightnav'))?.id || options[0]?.id),
  )
  const right = runs.find(
    (r) =>
      r.run_id ===
      (b0 ||
        options.find((o) => o.id.includes('h10-duplex') && o.id !== left?.run_id)?.id ||
        options.find((o) => o.id !== left?.run_id)?.id),
  )
  const a = useResults(left, notify),
    b = useResults(right, notify)
  const paired = usePairedStats(left, right)
  const matches = useMemo(() => {
    if (!a || !b) return []
    const rows = new Map(b.rows.map((v) => [v.number, v]))
    return a.rows.flatMap((v) => {
      const w = rows.get(v.number)
      return w?.success == null || v.success == null
        ? []
        : [{ n: v.number, a: v, b: w, episode: catalog.episodes.find((e) => e.number === v.number)! }]
    })
  }, [a, b, catalog])
  const query = term.trim().replace(/^#/, '').toLowerCase()
  const visible = matches.filter(
    (p) =>
      (!changed || p.a.success !== p.b.success) &&
      (!filter || p.episode.family === filter || p.episode.scene === filter) &&
      (!query ||
        (/^\d+$/.test(query)
          ? Number(query) === p.n
          : [
              p.episode.scene,
              p.episode.instruction,
              p.episode.instruction_zh,
              reason(p.a.reason),
              reason(p.b.reason),
              families[p.episode.family],
            ].some((s) => s?.toLowerCase().includes(query)))),
  )
  const selectGroup = (id: string) => {
    setFilter((current) => (current === id ? '' : id))
    setPage(0)
  }
  const size = 10
  const switchMode = useCallback((v: string) => {
    setA('')
    setB('')
    setPage(0)
    setMode(v)
    setChanged(false)
    setFilter('')
    setTerm('')
  }, [])
  return (
    <section className="page comparison">
      <div className="title-row">
        <div>
          <h1>结果对比</h1>
          <p>仅比较两组中均有有效评分的相同任务</p>
        </div>
        <div className="spacer" />
        <Select
          label="对比模式"
          align="right"
          value={mode}
          onSelect={switchMode}
          choices={[
            { id: 'home10_eval', name: '基准评测' },
            { id: 'duplex_lab', name: '交互实验' },
          ]}
        />
      </div>
      {options.length < 2 ? (
        <div className="empty-box card">
          <GitCompareArrows size={26} />
          此模式需要至少两组运行记录
        </div>
      ) : (
        <>
          <div className="pair-select">
            {[left, right].map(
              (r, i) =>
                r && (
                  <div key={i} className="card">
                    <div>
                      <b>{i ? 'B' : 'A'}</b>
                      <RunStatus run={r} />
                    </div>
                    <Select
                      label={'选择运行 ' + (i ? 'B' : 'A')}
                      value={r.run_id}
                      choices={options.filter((o) => o.id !== (i ? left : right)?.run_id)}
                      onSelect={(v) => {
                        ;(i ? setB : setA)(v)
                        setPage(0)
                      }}
                    />
                    <p>{configText(r)}</p>
                    <small>
                      {r.release} · 共 {r.episode_ids.length} 局
                    </small>
                  </div>
                ),
            )}
          </div>
          {left && right && left.release !== right.release ? (
            <div className="note amber">数据版本不相同，无法配对。</div>
          ) : paired?.error ? (
            <div className="note amber" role="alert">
              {paired.error}
            </div>
          ) : !a || !b ? (
            <div className="empty-box">
              <Spinner />
              正在配对
            </div>
          ) : !matches.length ? (
            <div className="empty-box">
              <Hash size={24} />
              没有共同评分的任务，请更换一组运行。
            </div>
          ) : (
            <>
              {left?.seed !== right?.seed && (
                <p className="note amber">两组运行使用不同的随机种子，配对结果仅供参考。</p>
              )}
              {mode === 'duplex_lab' && (
                <p className="note amber">
                  此处展示原始任务得分。目标修改与暂停恢复需结合各自的时间线和交互报告判读。
                </p>
              )}
              <div className="comparison-head">
                <h2>{matches.length} 局已配对</h2>
                <div className="legends">
                  <span>
                    <Dot /> A
                  </span>
                  <span>
                    <Dot color="blue" /> B
                  </span>
                </div>
                <div className="spacer" />
                <span>
                  B 新增成功 {matches.filter((p) => !p.a.success && p.b.success).length} 局 · 新增失败{' '}
                  {matches.filter((p) => p.a.success && !p.b.success).length} 局
                </span>
                <IconButton
                  label="交换 A 和 B"
                  onClick={() => {
                    setA(right!.run_id)
                    setB(left!.run_id)
                    setPage(0)
                  }}
                >
                  <ArrowLeftRight size={16} />
                </IconButton>
              </div>
              <PairTotals matches={matches} stats={paired?.stats} />
              <div className="split-comparison">
                <div className="card">
                  <h3>按任务类型统计成功率</h3>
                  <StatBar
                    name="全部任务"
                    matches={matches}
                    selected={!filter}
                    choose={() => selectGroup('')}
                  />
                  {Object.entries(families).map(([id, name]) => (
                    <StatBar
                      key={id}
                      name={name}
                      selected={filter === id}
                      choose={() => selectGroup(id)}
                      matches={matches.filter((p) => p.episode.family === id)}
                    />
                  ))}
                </div>
                <div className="card">
                  <h3>按场景统计成功率</h3>
                  {Object.keys(catalog.scenes).map((id) => (
                    <StatBar
                      key={id}
                      name={id}
                      selected={filter === id}
                      choose={() => selectGroup(id)}
                      matches={matches.filter((p) => p.episode.scene === id)}
                    />
                  ))}
                </div>
              </div>
              <div className="comparison-head">
                <h2>逐局对照 · {visible.length}</h2>
                {filter && (
                  <button className="text-button" aria-label="清除分组" onClick={() => selectGroup('')}>
                    {families[filter] ?? filter} <X size={13} />
                  </button>
                )}
                <div className="spacer" />
                <SearchField
                  label="查找配对任务或失败原因"
                  text={term}
                  setText={(value) => {
                    setTerm(value)
                    setPage(0)
                  }}
                />
                <IconButton
                  label="下载筛选结果 CSV"
                  disabled={!visible.length}
                  onClick={() => downloadPairs(left!, right!, visible)}
                >
                  <FileDown size={16} />
                </IconButton>
                <button
                  className={'secondary ' + (changed ? 'selected' : '')}
                  aria-pressed={changed}
                  onClick={() => {
                    setChanged(!changed)
                    setPage(0)
                  }}
                >
                  <ListFilter size={14} />
                  仅看成败变化
                </button>
              </div>
              <div className="card compare-detail">
                {visible.slice(page * size, page * size + size).map((p) => (
                  <div key={p.n} className="pair-row">
                    <code>#{pad(p.n)}</code>
                    <span>
                      {p.episode.scene} · {families[p.episode.family]}
                    </span>
                    {[p.a, p.b].map((row, i) => (
                      <button key={i} onClick={() => open({ id: (i ? right : left)!.run_id, n: p.n })}>
                        <b>{i ? 'B' : 'A'}</b>
                        <ResultBadge row={row} />
                        <small>{reason(row.reason)}</small>
                        <ArrowUpRight size={13} />
                      </button>
                    ))}
                    <button
                      className="pair-watch"
                      title="并排回放"
                      aria-label={'并排回放 ' + pad(p.n)}
                      onClick={() => setView(p)}
                    >
                      <GalleryHorizontalEnd size={15} />
                      <span>并排回放</span>
                    </button>
                  </div>
                ))}
                {!visible.length && <div className="empty-box">没有符合条件的配对</div>}
              </div>
              {view && left && right && (
                <PairPlayer pair={view} runs={[left, right]} close={() => setView(null)} open={open} />
              )}
              <Pages count={visible.length} page={page} size={size} change={setPage} />
            </>
          )}
        </>
      )}
    </section>
  )
}
