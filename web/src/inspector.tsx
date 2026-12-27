import { useEffect, useRef, useState } from 'react'
import type { ReactNode, RefObject } from 'react'
import {
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  AudioLines,
  Check,
  CheckCheck,
  CircleDot,
  ClipboardList,
  CornerDownLeft,
  Eye,
  FileClock,
  GitBranch,
  History,
  Image,
  ListPlus,
  MapPin,
  MessageCircle,
  Mic,
  MicOff,
  Navigation,
  RefreshCw,
  ScanEye,
  ShieldCheck,
  SlidersHorizontal,
  Volume2,
  VolumeX,
  Waypoints,
  X,
} from 'lucide-react'
import type { Channel } from './api'
import type { Speech } from './audio'
import type { Draft } from './opening'
import type { Command, Episode, LogEvent, Mode, Panel } from './model'
import { allEvents, commandText, describe, duration, motionText, ongoing, reason } from './model'
import { Dot, IconButton, Orb, Select, Spinner } from './ui'
import { FrameDialog, frameNumber } from './evidence'
import { RouteTrace } from './trace'

const tabs = [
  { id: 'conversation', label: '对话', Icon: MessageCircle },
  { id: 'tasks', label: '任务图', Icon: GitBranch },
  { id: 'events', label: '时间线', Icon: History },
] as const
const options = [
  { id: 'text', name: '自动识别', icon: <AudioLines size={15} /> },
  { id: 'query', name: '提问', icon: <MessageCircle size={15} /> },
  { id: 'monitor', name: '沿途观察', icon: <Eye size={15} /> },
  { id: 'interrupt', name: '临时插入', icon: <Waypoints size={15} /> },
  { id: 'append', name: '追加任务', icon: <ListPlus size={15} /> },
  { id: 'replace', name: '更改目标', icon: <Navigation size={15} /> },
] as const
type Kind = Draft['kind']
const suggestionList = [
  ['你还记得我们从哪儿出发吗？', History],
  ['顺便留意一下门边的开关', ScanEye],
  ['等一下，先回门口', Waypoints],
] as const
const taskStates: Record<string, string> = {
  active: '正在执行',
  paused: '已暂停',
  queued: '后续任务',
  suspended: '挂起中',
  cancelled: '已取消',
  completed: '预计完成',
  stop_requested: '请求停止',
  ended: '已结束',
}
const relocationText: Record<string, string> = {
  pending: '等待在途动作结束',
  similar_view: '画面接近中断位置',
  relocalize: '正在重新定位',
  visual_match: '画面与中断位置相符',
  unconfirmed: '未确认中断位置',
  unknown: '缺少中断画面',
}

type Props = {
  episode: Episode
  mode: Mode
  channel: Channel
  voice: Speech
  hasVoice: boolean
  voiceBusy: boolean
  typing: RefObject<HTMLTextAreaElement | null>
  seek: (t: number) => void
  canSeek: boolean
  confirmCancel: () => void
  draft: Draft
  changeDraft: (draft: Draft) => void
  preview: (() => void) | null
}
function Evidence({
  id,
  view,
  children,
}: {
  id: string
  view: (id: string) => void
  children?: ReactNode
}) {
  const n = frameNumber(id)
  return Number.isFinite(n) ? (
    <button className="evidence" onClick={() => view(id)} title={id}>
      <Image size={13} />
      {children ?? '帧 ' + n}
    </button>
  ) : null
}
const reviewText: Record<string, string> = {
  pending: '等待动作边界',
  locating: '定位观察目标',
  adjusting: '沿原路微调',
  turning: '转身查看',
  approaching: '正在接近',
  checking: '对比现场画面',
  measuring: '正在估计距离',
  visible: '可见，距离未确认',
  matched: '近景已确认',
  unconfirmed: '近景未确认',
}

function VisitLink({ id, channel }: { id?: string; channel: Channel }) {
  const state = channel.snap?.state
  if (!id || !state) return null
  const watch = Object.values(state.monitors).find((m) => m.id === id)
  if (!watch?.reported) return null
  const current = state.tasks.find((t) => t.id === state.active_id)
  const visit = state.tasks.find((t) => t.report_id === id)
  const result =
    visit &&
    visit.review &&
    (visit.state !== 'cancelled' || ['unconfirmed', 'visible'].includes(visit.review))
      ? reviewText[visit.review]
      : visit?.state === 'cancelled'
        ? '改道已取消'
        : '已用于改道'
  const allowed =
    channel.control &&
    channel.status === 'connected' &&
    ['RUNNING', 'HELD', 'HOLD_PENDING'].includes(state.state) &&
    watch.owner === current?.id &&
    current?.stage === watch.reported_stage &&
    !watch.expired &&
    !!watch.subject &&
    !watch.visited
  return (
    <div className="visit-link">
      {watch.reported_at != null && <small>仿真 {duration(watch.reported_at)}</small>}
      {allowed && (
        <button
          title={'临时前往' + watch.subject + '附近，保留当前任务'}
          onClick={() =>
            channel.submit({
              kind: 'interrupt',
              text: '过去看看',
              report_id: watch.id,
              goal_version: state.goal_version,
            })
          }
        >
          <Waypoints size={14} />
          过去看看
        </button>
      )}
      {watch.visited && (
        <span role="status" data-review={visit?.review}>
          {result}
          {visit?.review === 'matched' &&
            visit.review_distance_m != null &&
            ' · 约 ' + visit.review_distance_m.toFixed(1) + ' m'}
        </span>
      )}
    </div>
  )
}
function Tasks({
  channel,
  episode,
  view,
  mode,
  cancel,
  seek,
}: {
  channel: Channel
  episode: Episode
  view: (id: string) => void
  mode: Mode
  cancel: () => void
  seek?: (time: number) => void
}) {
  const { snap, control, submit, events } = channel
  const state = snap?.state
  const allow = control && mode === 'duplex_lab' && ongoing(snap?.run) && !!state
  const original = episode.instruction_zh || episode.instruction
  const receipt = events.findLast((e) =>
    [
      'command.accepted',
      'motion.held',
      'action.submitted',
      'action.completed',
      'episode.ended',
      'command.rejected',
      'action.discarded',
      'grid.ended',
    ].includes(e.kind),
  )
  const suspended = state?.tasks?.findLast((t) => t.state === 'suspended')
  const anchors = [state?.home_anchor, state?.resume_anchor || suspended?.resume_anchor]
  return (
    <div className="panel-scroll graph">
      <div className="graph-meta">
        <div>
          <span>目标版本</span>
          <code>{state ? 'v' + state.goal_version : '—'}</code>
        </div>
        <div title={state?.session_id}>
          <span>Session</span>
          <code>{state?.session_id?.slice(0, 10) || '—'}</code>
        </div>
      </div>
      <div className="section-heading">
        <span>任务节点</span>
        <small>{state?.tasks?.length || 1}</small>
      </div>
      <div className="tree">
        {!state?.tasks?.length ? (
          <div className="tree-node">
            <span className="node-title">{mode === 'oracle_debug' ? '真值路径' : '待启动'}</span>
            <p>{original}</p>
          </div>
        ) : (
          state.tasks.map((t) => (
            <div className={'tree-node ' + t.state} key={t.id}>
              <div className="row">
                <span className="node-title">
                  {t.review === 'matched'
                    ? '近景已确认'
                    : t.review === 'visible'
                      ? '未确认靠近'
                      : taskStates[t.state] || t.state}
                </span>
                {t.parent && <small title={'依赖 ' + t.parent}>↳ {t.parent.slice(0, 5)}</small>}
                <div className="spacer" />
                <small className="mono">
                  {Math.min(t.stage + 1, t.stages.length)} / {t.stages.length}
                </small>
              </div>
              {t.stages.map((text, i) => (
                <div key={i} className={'stage ' + (i === t.stage ? 'now' : '')}>
                  {i < t.stage ? <Check size={14} /> : <CircleDot size={12} />}
                  <span>{text}</span>
                </div>
              ))}
              {t.evidence.map((id) => (
                <Evidence key={id} id={id} view={view} />
              ))}
              {t.review === 'visible' && t.review_anchor && <Evidence id={t.review_anchor} view={view} />}
              {t.relocation && (
                <small className="placement">{relocationText[t.relocation] ?? t.relocation}</small>
              )}
              {allow && t.id === state.active_id && (
                <button className="text-button danger-text" onClick={cancel}>
                  <X size={13} />
                  取消当前任务
                </button>
              )}
              {allow && t === suspended && state.state === 'RUNNING' && (
                <button className="text-button" onClick={() => submit({ kind: 'resume' })}>
                  <RefreshCw size={13} />
                  恢复原任务
                </button>
              )}
            </div>
          ))
        )}
      </div>
      <div className="section-heading">
        <span>后台观察</span>
        <small>{Object.keys(state?.monitors ?? {}).length}</small>
      </div>
      {!Object.keys(state?.monitors ?? {}).length && <p className="muted little">暂无观察任务</p>}
      {Object.entries(state?.monitors ?? {}).map(([key, v]) => (
        <div className="watch-card" key={key}>
          <div className="monitor">
            <Eye size={14} />
            <span>{v.text}</span>
            <small>
              {v.reported
                ? '已汇报'
                : v.expired
                  ? '已到期'
                  : v.owner && state?.active_id !== v.owner
                    ? '未激活'
                    : state?.state === 'RUNNING'
                      ? '观察中'
                      : '已暂停'}
            </small>
          </div>
          {v.reported && (
            <div className="watch-result">
              {v.observations.map((id) => (
                <Evidence id={id} view={view} key={id} />
              ))}
              <VisitLink channel={channel} id={v.id} />
            </div>
          )}
        </div>
      ))}
      {Object.entries(state?.sightings ?? {}).map(([key, v]) => (
        <div className="entity" key={key}>
          <strong>{key}</strong>
          <p>{v.details}</p>
          {v.evidence_ids?.slice(-3).map((id) => (
            <Evidence key={id} id={id} view={view} />
          ))}
        </div>
      ))}
      <div className="section-heading">
        <span>空间记忆</span>
      </div>
      {snap?.run.profile === 'duplex_spatial' && <RouteTrace events={events} view={view} seek={seek} />}
      <div className="anchor-box">
        {['本局起点', '恢复锚点'].map((name, i) => (
          <div className="row" key={name}>
            <MapPin size={14} />
            {name}
            <div className="spacer" />
            {anchors[i] ? <Evidence id={anchors[i]!} view={view} /> : <small>未记录</small>}
          </div>
        ))}
      </div>
      {receipt && (
        <div className="last-receipt">
          <CheckCheck size={15} />
          最近回执 · {allEvents[receipt.kind] || receipt.kind} <small>#{receipt.seq}</small>
        </div>
      )}
    </div>
  )
}
const evidenceSources: Record<string, string> = {
  previous: '较早的观测',
  resume: '中断位置',
  home: '本局起点',
  stage: '上一阶段的到达候选点',
  cited: '先前回答引用的画面',
  entity: '先前记录的相关物体',
  current: '当前画面',
}
function eventEvidence({ payload, source_observation_id }: LogEvent) {
  return [
    ...new Set(
      payload.evidence_frame_ids ??
        payload.evidence_ids ??
        (source_observation_id ? [source_observation_id] : []),
    ),
  ]
}
function eventSummary({ payload: p, kind }: LogEvent) {
  if (p.stale) return '已过期，跳过本次结果'
  if (kind === 'vision.selection') {
    const count = p.evidence_frame_ids?.length ?? 0
    return (evidenceSources[p.source ?? ''] ?? '观测') + (count ? ' · ' + count + ' 帧' : ' · 暂无证据')
  }
  if (kind === 'geometry.estimate' && p.local_pose)
    return (
      (p.anchor_match ? '已匹配起点 · ' : p.estimate === 'prior' ? '动作估计 · ' : '视觉估计 · ') +
      '距起点约 ' +
      Math.hypot(p.local_pose[0], p.local_pose[1]).toFixed(2) +
      ' m'
    )
  if (kind === 'navigation.target' && p.local_offset)
    return '目标约在 ' + Math.hypot(...p.local_offset).toFixed(2) + ' m 处'
  if (kind === 'navigation.frontier') return p.exploratory ? '查看尚未探索的地面' : '尝试绕过障碍靠近目标'
  if (kind === 'navigation.return')
    return (
      '剩余路径点 ' +
      p.waypoints_left +
      (p.match
        ? ' · 已匹配起点'
        : p.reference_step != null
          ? ' · 匹配去程帧 ' + p.reference_step + ' · ' + p.inliers + ' 个内点'
          : '')
    )
  if (kind === 'reference.review' && p.phase) return reviewText[p.phase] ?? p.phase
  if (kind === 'reference.bearing' && typeof p.hint_rad === 'number')
    return (
      '先向' +
      (p.hint_rad > 0 ? '左' : '右') +
      '寻找 · 预计偏角 ' +
      Math.round((Math.abs(p.hint_rad) * 180) / Math.PI) +
      '°'
    )
  if (kind === 'navigation.opening' && Array.isArray(p.gate) && p.gate.length === 2)
    return (
      (p.side ? '侧面入口' : '前方入口') + ' · 估距 ' + Math.hypot(p.gate[0], p.gate[1]).toFixed(1) + ' m'
    )
  if (kind === 'reference.range')
    return typeof p.distance_m === 'number'
      ? '约 ' + p.distance_m.toFixed(2) + ' m' + (p.obstructed ? ' · 前方可能有遮挡' : '')
      : '距离未确认'
  if (kind === 'reference.registration') return p.accepted ? '允许短距离微调' : '证据不足，跳过微调'
  if (kind === 'audio.playback.drained') return p.heard ? '已完整播放' : '未确认完整播放'
  if (kind === 'audio.playback.flushed')
    return '已播约 ' + p.played_ms + ' ms，已清空 ' + p.dropped_ms + ' ms'

  if (p.text || p.answer) return p.text || p.answer
  if (p.action) return describe(p.action)
  if (p.reason) return reason(p.reason)
  if (p.intent) return commandText[p.intent] ?? p.intent
  if (kind === 'nav.prediction' && typeof p.latency_ms === 'number')
    return Math.round(p.latency_ms) + ' ms' + (p.stop ? ' · STOP' : '')
  if (kind === 'motion.hold_requested') return p.residual ? '已有动作提交，将在边界暂停' : '等待确认'
  if (kind === 'motion.held') return '已到达动作边界，可以恢复'
  if (p.tool) return p.tool
  return ''
}
function Events({
  channel,
  canSeek,
  seek,
  view,
}: {
  channel: Channel
  canSeek: boolean
  seek: (t: number) => void
  view: (s: string) => void
}) {
  const { snap, events } = channel
  const [filter, setFilter] = useState('all')
  const [count, setCount] = useState(80)
  const [selected, setSelected] = useState<number | null>(null)
  const regex =
    filter === 'nav'
      ? /^(nav|navigation|geometry|observation|stage)\./
      : filter === 'action'
        ? /^(action|motion|task|grid|episode)\./
        : filter === 'chat'
          ? /^(voice|audio|dialogue|command|vision|monitor|instance|reference)\./
          : null
  const items = regex ? events.filter((e) => regex.test(e.kind)) : events
  return (
    <>
      <div className="event-filter">
        <span>{items.length} 条事件</span>
        <Select
          label="筛选时间线"
          compact
          align="right"
          choices={[
            { id: 'all', name: '全部事件', icon: <SlidersHorizontal size={13} /> },
            { id: 'chat', name: '对话与视觉' },
            { id: 'nav', name: '导航与观测' },
            { id: 'action', name: '动作与任务' },
          ]}
          value={filter}
          onSelect={(x) => {
            setFilter(x)
            setCount(80)
          }}
        />
      </div>
      <div className="panel-scroll timeline">
        {!items.length && (
          <div className="empty-box">
            <FileClock size={26} />
            <b>{snap ? '暂无匹配事件' : '尚未启动'}</b>
            <span>开始后可查看每次推理、提交和执行回执</span>
          </div>
        )}
        {items
          .slice(-count)
          .reverse()
          .map((e) => {
            const summary = eventSummary(e)
            const danger =
              /discarded|rejected|error|expired|invalid|abandoned/.test(e.kind) || e.payload.stale
            return (
              <div
                className={`event ${danger ? 'fault' : ''} ${selected === e.seq ? 'open' : ''}`}
                key={e.seq}
              >
                <div className="event-row">
                  <button
                    className="event-time"
                    title={canSeek ? '跳至录像时间' : '仿真时间'}
                    onClick={() => e.sim_time_s != null && seek(e.sim_time_s)}
                    disabled={!canSeek || e.sim_time_s == null}
                  >
                    {duration(e.sim_time_s)}
                  </button>
                  <button
                    className="event-body"
                    aria-expanded={selected === e.seq}
                    onClick={() => setSelected(selected === e.seq ? null : e.seq)}
                  >
                    <span>{allEvents[e.kind] || e.kind}</span>
                    {summary && <small>{summary}</small>}
                  </button>
                  <code>{e.seq > 0 ? '#' + e.seq : <AudioLines size={14} />}</code>
                </div>
                {selected === e.seq && (
                  <div className="event-more">
                    <div className="row">
                      <code>v{e.goal_version}</code> ·{' '}
                      {new Date(e.wall_time_ms).toLocaleTimeString('zh-CN')}
                      {snap?.run.mode !== 'oracle_debug' &&
                        eventEvidence(e).map((id) => <Evidence key={id} id={id} view={view} />)}
                    </div>
                    <pre>
                      {e.kind}
                      {'\n'}
                      {JSON.stringify(e.payload, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )
          })}
        {items.length > count && (
          <button className="text-button load" onClick={() => setCount(count + 100)}>
            <ArrowDown size={14} />
            更早的事件
          </button>
        )}
      </div>
    </>
  )
}
function Welcome({
  mode,
  voice,
  suggest,
  hasVoice,
  active,
}: {
  mode: Mode
  voice: Speech
  suggest: (s: string) => void
  hasVoice: boolean
  active: boolean
}) {
  const lab = mode === 'duplex_lab'
  const debug = mode === 'oracle_debug'
  return (
    <div className="welcome">
      <Orb intensity={voice.meter} active={voice.phase !== 'off'} />
      <h2>
        {lab
          ? voice.phase === 'listening'
            ? '我在听'
            : active
              ? '随时可以插话'
              : '准备好出发了'
          : debug
            ? '真值网格诊断'
            : '无干预评测'}
      </h2>
      <p>
        {lab
          ? active
            ? hasVoice
              ? '语音和文字都能在导航中使用'
              : '语音未就绪，仍可使用文字'
            : '直接出发，或先输入目标与问题'
          : debug
            ? '点击网格插入临时路径点，此模式无基准得分'
            : '任务使用原始英文指令，运行中仅可查看'}
      </p>
      {lab && (
        <div className="suggestions">
          {suggestionList.map(([s, I]) => (
            <button key={s} onClick={() => suggest(s)}>
              <I size={15} />
              <span>{s}</span>
              <ArrowUpRight size={14} />
            </button>
          ))}
        </div>
      )}
      {!lab && (
        <div className="readonly">
          <ShieldCheck size={16} />
          {debug ? '网格真值仅在此模式可见' : '交互和任务修改已锁定'}
        </div>
      )}
    </div>
  )
}
function Conversation({ p, view }: { p: Props; view: (s: string) => void }) {
  const { channel, mode, voice, typing, hasVoice } = p
  const { snap, control, waiting, submit } = channel
  const { text, kind } = p.draft
  const setKind = (value: Kind) => p.changeDraft({ kind: value, text })
  const setText = (value: string) => p.changeDraft({ kind, text: value })
  const list = useRef<HTMLDivElement>(null)
  const [pinned, setPinned] = useState(true)
  const active = ongoing(snap?.run) && !snap?.summary
  const writable = !!(
    control &&
    snap?.state &&
    active &&
    ['RUNNING', 'HELD', 'HOLD_PENDING', 'IDLE'].includes(snap.state.state) &&
    mode === 'duplex_lab'
  )
  const enabled = mode === 'duplex_lab' && (!!p.preview || writable)
  const log = snap?.state?.dialogue ?? []
  const connected = voice.phase !== 'off'
  const draft = voice.partial || voice.spoken
  const latest = log.at(-1)
  const placeholder = !snap
    ? p.preview
      ? '输入目标或问题，回车预览…'
      : '正在连接实验…'
    : !active
      ? '本局已结束'
      : !control
        ? '当前为只读会话'
        : !snap.state
          ? '等待第一帧…'
          : kind === 'text'
            ? '输入指令或随时插话…'
            : commandText[kind] + '…'
  const send = () => {
    if (!text.trim()) return
    if (p.preview) {
      p.preview()
      return
    }
    if (!writable) return
    const cmd: Command = { kind, text: text.trim() }
    if (submit(cmd)) {
      p.changeDraft({ kind: 'text', text: '' })
      setPinned(true)
      typing.current?.focus()
    }
  }
  useEffect(() => {
    if (!pinned || !list.current) return
    list.current.scrollTop = list.current.scrollHeight
  }, [latest?.text, log.length, draft, pinned])
  return (
    <>
      <div
        className="panel-scroll conversation"
        ref={list}
        onScroll={(e) => {
          const c = e.currentTarget
          setPinned(c.scrollHeight - c.clientHeight - c.scrollTop < 50)
        }}
      >
        {!log.length && !draft && (!snap || active) ? (
          <Welcome
            mode={mode}
            voice={voice}
            suggest={(s) => {
              p.changeDraft({ kind: 'text', text: s })
              typing.current?.focus()
            }}
            hasVoice={hasVoice}
            active={active}
          />
        ) : (
          <div className="messages" role="log">
            {log.map((line, i) => (
              <div className={'line ' + line.role} key={i + line.text}>
                <div className="sender">
                  {line.role === 'user' ? (
                    line.source === 'lease' ? (
                      '控制服务'
                    ) : line.source?.startsWith('voice') ? (
                      '你 · 语音'
                    ) : line.source === 'script' ? (
                      '干预脚本'
                    ) : line.source === 'opening' ? (
                      '你 · 出发前'
                    ) : (
                      '你'
                    )
                  ) : (
                    <>
                      <img width={16} src="/logo.svg" alt="" /> DuplexNav
                    </>
                  )}
                  {line.cause && <small>{commandText[line.cause] || line.cause}</small>}
                </div>
                <div className="bubble">
                  {line.role === 'user' ? (commandText[line.text] ?? line.text) : line.text}
                  {line.evidence_ids?.map((e) => (
                    <Evidence id={e} view={view} key={e} />
                  ))}
                  <VisitLink id={line.report_id} channel={channel} />
                </div>
              </div>
            ))}
            {voice.partial && (
              <div className="line user partial">
                <div className="sender">
                  <AudioLines size={14} />
                  转写中
                </div>
                <div className="bubble">{voice.partial}</div>
              </div>
            )}
            {voice.spoken && (
              <div className="line assistant partial">
                <div className="sender">
                  <Volume2 size={14} />
                  {voice.muted ? '语音已静音' : '语音回复中'}
                </div>
                <div className="bubble">{voice.spoken}</div>
              </div>
            )}
            {waiting > 0 && (
              <div className="sending">
                <Spinner />
                等待回执 · {waiting}
              </div>
            )}
            {snap && !active && (
              <div className="chat-end">
                <Check size={14} />
                {log.length ? '本次会话已结束' : '本局无对话记录'}
              </div>
            )}
          </div>
        )}
      </div>
      {!pinned && log.length > 2 && (
        <button className="to-latest" onClick={() => setPinned(true)}>
          <ArrowDown size={14} />
          最新消息
        </button>
      )}
      {mode === 'duplex_lab' && (
        <div className="composer-wrap">
          {connected && (
            <div className="mic-status">
              <Dot pulse />
              {voice.phase === 'connecting'
                ? '连接中'
                : voice.phase === 'speaking'
                  ? '回复中 · 可打断'
                  : '持续聆听中'}
              <div className="equalizer">
                {Array.from({ length: 14 }, (_, i) => (
                  <i
                    key={i}
                    style={{
                      height: 2 + Math.round(voice.meter * 13 * (0.55 + 0.43 * Math.sin(i * 9))) + 'px',
                    }}
                  />
                ))}
              </div>
              <small>{voice.lag} ms</small>
            </div>
          )}
          <div className={'composer ' + (!enabled ? 'disabled' : '')}>
            <textarea
              rows={2}
              aria-label="导航指令"
              ref={typing}
              value={text}
              maxLength={1500}
              disabled={!enabled}
              placeholder={placeholder}
              onChange={(e) => setText(e.currentTarget.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  send()
                }
              }}
            />
            <div className="composer-actions">
              <Select<Kind>
                compact
                above
                disabled={!enabled}
                label="指令类型"
                choices={[...options]}
                value={kind}
                onSelect={setKind}
              />
              <div className="spacer" />
              <IconButton label={voice.muted ? '开启语音播放' : '停止语音播放'} onClick={voice.toggleSound}>
                {voice.muted ? <VolumeX size={17} /> : <Volume2 size={17} />}
              </IconButton>
              <IconButton
                className={connected ? 'mint-btn' : ''}
                label={
                  connected
                    ? '关闭麦克风'
                    : p.voiceBusy
                      ? '语音通道使用中'
                      : !hasVoice
                        ? '语音服务未就绪'
                        : writable
                          ? '开启麦克风'
                          : '启动后可使用麦克风'
                }
                aria-pressed={connected}
                onClick={voice.start}
                disabled={!connected && (!writable || !hasVoice || p.voiceBusy)}
              >
                {voice.phase === 'connecting' ? (
                  <Spinner />
                ) : connected ? (
                  <MicOff size={17} />
                ) : (
                  <Mic size={17} />
                )}
              </IconButton>
              <IconButton
                label={p.preview ? '预览出发指令' : '发送指令'}
                className="send"
                onClick={send}
                disabled={!enabled || !text.trim()}
              >
                <ArrowUp size={18} strokeWidth={2.3} />
              </IconButton>
            </div>
          </div>
          <div className="input-hint">
            <span>
              {p.preview
                ? '确认后从当前起点出发'
                : p.voiceBusy
                  ? '语音通道使用中，可用文字'
                  : !hasVoice
                    ? '语音服务未连接'
                    : connected
                      ? '默认不保存原始音频'
                      : '支持语音打断'}
            </span>
            <span>
              <CornerDownLeft size={12} /> {p.preview ? '预览' : '发送'}
            </span>
          </div>
        </div>
      )}
    </>
  )
}
export function Inspector(p: Props) {
  const { channel, episode, mode, seek, canSeek, confirmCancel } = p
  const { snap } = channel
  const [active, setActive] = useState<Panel>('conversation')
  const [frame, setFrame] = useState<string | null>(null)
  useEffect(() => {
    setActive(mode === 'duplex_lab' ? 'conversation' : mode === 'oracle_debug' ? 'tasks' : 'events')
    setFrame(null)
  }, [episode.number, mode])
  const next = channel.events.findLast((e) =>
    [
      'command.accepted',
      'motion.held',
      'command.rejected',
      'action.submitted',
      'action.completed',
      'episode.ended',
    ].includes(e.kind),
  )
  const status = snap?.state?.state
  return (
    <aside className="inspector card">
      <div className="inspector-tabs" role="tablist" aria-label="实时信息">
        {tabs.map(({ id, label, Icon }) => (
          <button
            key={id}
            role="tab"
            aria-selected={active === id}
            className={active === id ? 'is-active' : ''}
            onClick={() => setActive(id)}
          >
            <Icon size={16} />
            {label}
            {id === 'tasks' && !!snap?.state?.tasks?.length && (
              <small className="count">{snap.state.tasks.length}</small>
            )}
          </button>
        ))}
      </div>
      {active === 'conversation' && <Conversation p={p} view={setFrame} />}
      {active === 'tasks' && (
        <Tasks
          channel={channel}
          episode={episode}
          mode={mode}
          view={setFrame}
          cancel={confirmCancel}
          seek={canSeek ? seek : undefined}
        />
      )}
      {active === 'events' && <Events channel={channel} canSeek={canSeek} seek={seek} view={setFrame} />}
      {active === 'conversation' && status && (
        <div className="panel-foot">
          <span>
            <Dot color={status === 'RUNNING' ? 'mint' : 'amber'} />
            {motionText[status] ?? status}
          </span>
          {next && (
            <button onClick={() => setActive('events')}>
              <ClipboardList size={13} />
              {allEvents[next.kind] ?? next.kind}
            </button>
          )}
        </div>
      )}
      {frame && snap && (
        <FrameDialog
          key={frame}
          snap={snap}
          events={channel.events}
          id={frame}
          seek={canSeek ? seek : undefined}
          close={() => setFrame(null)}
        />
      )}
    </aside>
  )
}
