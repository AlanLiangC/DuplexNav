import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  AudioLines,
  Bot,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Download,
  Eye,
  FileText,
  KeyRound,
  Languages,
  MapPin,
  Pause,
  Play,
  Plus,
  RotateCcw,
  SlidersHorizontal,
  Square,
  WifiOff,
} from 'lucide-react'
import { api, APIError, uid, useChannel } from './api'
import { ABotN } from './abotn'
import { Go2 } from './go2'
import type { Target } from './api'
import { useSpeech } from './audio'
import { Compare, FileList, History, ResultBadge, RunInfo, RunMeta, RunStatus, useFiles } from './history'
import { Inspector } from './inspector'
import { Library, Shortcuts } from './library'
import { Camera, Metrics } from './media'
import { OpeningDialog, emptyDraft } from './opening'
import { families, initialConfig, missing, motionText, ongoing, pad, profiles, reason } from './model'
import type { Catalog, Command, Config, Episode, Health, Mode, Notify, Page, Run, RunSpec } from './model'
import { Confirm, Header, Help, Login, ModeSwitcher, ProfileSelect, Services, Settings } from './settings'
import { Brand, Dialog, Dot, IconButton, Spinner, Toast } from './ui'

type Overlay =
  | 'services'
  | 'help'
  | 'parameters'
  | 'cancel'
  | 'end'
  | 'abort'
  | 'downloads'
  | 'picker'
  | 'logout'
  | 'batch'
  | 'leave'
  | 'opening'
  | null
type View = { page: Page; target: Target | null; n: number }
const readHash = () => new URLSearchParams(location.hash.slice(1))
const authKey = readHash().get('key')
if (authKey) {
  const params = readHash()
  params.delete('key')
  history.replaceState({}, '', location.pathname + location.search + (params.size ? '#' + params : ''))
}
function fromHash(): View {
  const a = readHash()
  const page = a.get('page')
  const n = Number(a.get('n')) || 341
  const id = a.get('run'),
    attempt = Number(a.get('attempt')) || undefined
  const selected = Number.isInteger(n) && n >= 1 && n <= 400 ? n : 341
  return {
    page:
      page === 'library' || page === 'history' || page === 'compare' || page === 'abotn' || page === 'go2'
        ? page
        : 'desk',
    n: selected,
    target: id && /^[a-zA-Z0-9_-]{1,80}$/.test(id) ? { n: selected, id, attempt } : null,
  }
}
function configOf(r: Run): Config {
  return { mode: r.mode, profile: r.profile, arc: r.arc_limit_m, observer: r.observer, seed: r.seed }
}
function EpisodeInfo({
  ep,
  opening,
  locked,
  pick,
  previous,
  next,
  en,
  toggle,
}: {
  ep: Episode
  opening?: Command | null
  locked: boolean
  pick: () => void
  previous: () => void
  next: () => void
  en: boolean
  toggle: () => void
}) {
  const [more, setMore] = useState(false)
  const custom = opening?.kind === 'replace' && opening.text
  const useZh = !custom && ep.instruction_zh && !en
  const title = custom || (useZh ? ep.instruction_zh! : ep.instruction)
  const long = title.length > (useZh || custom ? 85 : 180)
  return (
    <div className="episode-info">
      <div className="episode-row">
        <div className="episode-nav">
          <IconButton label="上一条任务" disabled={locked || ep.number === 1} onClick={previous}>
            <ChevronLeft size={16} />
          </IconButton>
          <button className="episode-id" aria-label="选择任务" disabled={locked} onClick={pick}>
            <code>#{pad(ep.number)}</code>
            <ChevronDown size={13} />
          </button>
          <IconButton label="下一条任务" disabled={locked || ep.number === 400} onClick={next}>
            <ChevronRight size={16} />
          </IconButton>
        </div>
        <span className="scene">
          <MapPin size={14} />
          {ep.scene}
        </span>
        <span className="chip">{families[ep.family]}</span>
        <div className="spacer" />
        {ep.instruction_zh && !custom && (
          <button
            className="text-button translation"
            onClick={toggle}
            title={
              useZh
                ? '查看评测使用的英文原文'
                : ep.zh_source === 'model'
                  ? '机器翻译，仅用于显示'
                  : '查看中文译文'
            }
          >
            <Languages size={15} />
            {useZh ? '英文原文' : ep.zh_source === 'model' ? '机器翻译' : '中文译文'}
          </button>
        )}
      </div>
      <h1 className={long && !more ? 'clipped' : ''}>
        {custom && <span className="opening-badge">自定目标</span>}
        {title}
      </h1>
      {custom && (
        <details className="opening-original">
          <summary>查看原任务与评分依据</summary>
          {ep.instruction}
        </details>
      )}
      {long && (
        <button className="text-button expand" onClick={() => setMore(!more)}>
          {more ? '收起' : '展开全文'}
        </button>
      )}
      {useZh && ep.zh_source === 'model' && <small className="ml-label">机器翻译 · 仅用于展示</small>}
    </div>
  )
}
function Countdown({ start, server }: { start: number; server: number }) {
  const [left, set] = useState(75)
  useEffect(() => {
    const diff = server - Date.now()
    const update = () => set(Math.max(0, Math.ceil(75 - (Date.now() + diff - start) / 1000)))
    update()
    const t = setInterval(update, 500)
    return () => clearInterval(t)
  }, [start, server])
  return (
    <span className={'countdown ' + (left < 12 ? 'red' : '')}>
      <Clock3 size={14} />
      {left} 秒后自动结束
    </span>
  )
}
function Console({ catalog, notify, logout }: { catalog: Catalog; notify: Notify; logout: () => void }) {
  const [view, setView] = useState(fromHash)
  const { page, target, n } = view
  const [config, setConfig] = useState<Config>(initialConfig)
  const [runs, setRuns] = useState<Run[]>([])
  const [health, setHealth] = useState<Health | null>(null)
  const [overlay, show] = useState<Overlay>(null)
  const [detail, setDetail] = useState<string | null>(null)
  const [en, setEN] = useState(false)
  const [starting, setStarting] = useState(false)
  const [draft, setDraft] = useState(emptyDraft)
  const [time, setTime] = useState(0)
  const [batch, setBatch] = useState<number[]>([])
  const [nextView, setNextView] = useState<{ view: View; config?: Config } | null>(null)
  const playback = useRef<HTMLVideoElement>(null)
  const textarea = useRef<HTMLTextAreaElement>(null)
  const request = useRef<{ body: string; id: string } | null>(null)
  const channel = useChannel(target, notify)
  const { snap, submit, control, claimable, status } = channel
  const state = snap?.state
  const run = snap?.run || runs.find((r) => r.run_id === target?.id)
  const active = ongoing(run)
  const complete = !!(snap?.summary || (run && !active) || target?.attempt)
  const live = active && !complete
  const current = run ? configOf(run) : config
  const { mode, profile } = current
  const debug = mode === 'oracle_debug',
    lab = mode === 'duplex_lab'
  const canControl = !!(
    status === 'connected' &&
    live &&
    control &&
    state &&
    mode !== 'home10_eval' &&
    ['HELD', 'HOLD_PENDING', 'RUNNING', 'IDLE'].includes(state.state)
  )
  const held = state?.state === 'HELD',
    holding = state?.state === 'HOLD_PENDING'
  const canPause = canControl && !holding && state?.state !== 'IDLE'
  const connected = !!health?.services.voice && !!health.services.recognizer
  const voice = useSpeech(target?.id, canControl && lab, notify)
  const files = useFiles(target?.id, target?.n, snap?.attempt, complete)
  const close = () => show(null)
  const ep = catalog.episodes.find((e) => e.number === n)!
  const selected = runs.find((r) => r.run_id === detail)
  const absent = missing(health, current)
  const locked = starting || !!(active && control) || (!!target && !snap && status !== 'offline')
  const other = runs.find((r) => ongoing(r) && r.managed && r.mode === mode && r.run_id !== target?.id)
  const refresh = useCallback(async () => {
    try {
      setRuns((await api<{ runs: Run[] }>('/runs')).runs)
    } catch (e) {
      notify((e as Error).message, 'warn')
    }
  }, [notify])
  const probe = useCallback(async () => {
    try {
      setHealth(await api<Health>('/health'))
    } catch {
      setHealth(null)
    }
  }, [])
  useEffect(() => {
    void refresh()
    void probe()
    const h = window.setInterval(() => {
      if (!document.hidden) void probe()
    }, 6500)
    const r = window.setInterval(() => {
      if (!document.hidden) void refresh()
    }, 9000)
    const visible = () => {
      if (!document.hidden) {
        void probe()
        void refresh()
      }
    }
    document.addEventListener('visibilitychange', visible)
    return () => {
      clearInterval(r)
      clearInterval(h)
      document.removeEventListener('visibilitychange', visible)
    }
  }, [refresh, probe])
  useEffect(() => {
    if (snap && !ongoing(snap.run)) void refresh()
  }, [snap?.run.status, refresh])
  useEffect(() => {
    const update = () => {
      setView(fromHash())
      show(null)
      setDetail(null)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  const change = (v: View, c?: Config) => {
    if (c) setConfig(c)
    setDetail(null)
    close()
    setView(v)
    const q = new URLSearchParams()
    if (v.page !== 'desk') q.set('page', v.page)
    if (v.n !== 341 || v.target) q.set('n', String(v.n))
    if (v.target) q.set('run', v.target.id)
    if (v.target?.attempt) q.set('attempt', String(v.target.attempt))
    const path = location.pathname + location.search + (q.size ? '#' + q : '')
    if (path !== location.pathname + location.search + location.hash) history.pushState({}, '', path)
    window.scrollTo({ top: 0, behavior: 'instant' })
  }
  const route = (v: View, c?: Config) => {
    if (active && control && lab && target?.id !== v.target?.id) {
      setDetail(null)
      setNextView({ view: v, config: c })
      show('leave')
      return
    }
    change(v, c)
  }
  const navigate = (page: Page) => change({ ...view, page })
  const open = (t: Target) => route({ page: 'desk', n: t.n, target: t })
  const select = (n: number, c = current) => route({ page: 'desk', target: null, n }, c)
  const switchMode = (m: Mode) => {
    if (locked || m === mode) return
    select(n, {
      ...current,
      mode: m,
      profile: m === 'oracle_debug' ? 'grid' : m === 'home10_eval' ? 'lightnav' : 'duplex',
    })
  }
  useEffect(() => {
    setDraft(emptyDraft)
    show((previous) => (previous === 'opening' ? null : previous))
  }, [n, mode, target?.id])
  const launch = async (c: Config, ids: number[], opening?: Command): Promise<string | undefined> => {
    if (starting || missing(health, c).length) return
    setStarting(true)
    const body: RunSpec = {
      mode: c.mode,
      episode_ids: ids,
      policy_profile: c.profile,
      arc_limit_m: c.arc,
      seed: c.seed,
      observer: c.observer,
      opening,
    }
    const text = JSON.stringify(body)
    if (request.current?.body !== text) request.current = { body: text, id: uid() }
    try {
      const result = await api<{ run_id: string }>('/runs', { ...body, request_id: request.current.id })
      request.current = null
      setConfig(c)
      open({ id: result.run_id, n: ids[0] })
      notify(c.mode === 'oracle_debug' ? '已开始真值调试' : '运行已创建，正在准备仿真场景', 'ok')
      void refresh()
    } catch (e) {
      const message = (e as Error).message
      if (!opening) notify(message, 'warn')
      void probe()
      void refresh()
      return message
    } finally {
      setStarting(false)
    }
  }
  const abort = async () => {
    if (!target || !control) return
    try {
      await api(`/runs/${target.id}/abort`, {})
      notify('中止请求已提交，正在保留已有记录')
    } catch (e) {
      notify((e as Error).message, 'warn')
    }
  }
  const pause = () => {
    if (canPause && submit({ kind: held ? 'resume' : 'hold' }))
      notify(held ? '已发送恢复请求' : '已发送暂停请求')
  }
  const start = () => {
    if (!target && !starting && !absent.length && !other) {
      if (lab && draft.text.trim()) show('opening')
      else void launch(current, [n])
    }
  }
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (overlay || detail || page !== 'desk' || e.defaultPrevented || e.repeat || e.isComposing) return
      const el = e.target as HTMLElement
      if (el.closest('input, textarea, select, [contenteditable], [role="listbox"], dialog')) return
      if ((e.metaKey || e.ctrlKey) && e.code === 'KeyK' && !locked) {
        e.preventDefault()
        show('picker')
        return
      }
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return
      if (e.code === 'Space' && !el.closest('button, a')) {
        e.preventDefault()
        if (target) pause()
        else start()
      }
      if (!locked && ['ArrowLeft', 'ArrowRight'].includes(e.code) && !el.closest('.select, video')) {
        e.preventDefault()
        const next = n + (e.code === 'ArrowLeft' ? -1 : 1)
        if (next >= 1 && next <= 400) select(next)
      }
    }
    window.addEventListener('keydown', press)
    return () => window.removeEventListener('keydown', press)
  })
  const motion = state?.state
  const seek = (seconds: number) => {
    const el = playback.current
    if (el) {
      el.currentTime = Math.min(seconds, el.duration || seconds)
      el.pause()
      notify('录像已定位到 ' + el.currentTime.toFixed(1) + ' 秒')
    } else notify('暂时没有可定位的录像', 'warn')
  }
  const goNew = (m: Mode) =>
    select(n, { ...current, mode: m, profile: m === 'oracle_debug' ? 'grid' : debug ? 'duplex' : profile })
  return (
    <>
      <Header
        health={health}
        page={page}
        navigate={navigate}
        services={() => show('services')}
        help={() => show('help')}
      />
      <main className={`workspace ${live ? 'active-run' : ''}`}>
        {page !== 'desk' && live && (
          <div className="watch-strip">
            <Dot pulse />
            <b>#{pad(n)}</b>
            <span>{motion ? motionText[motion] : '启动中'}</span>
            <div className="spacer" />
            {voice.phase !== 'off' && (
              <button className="text-button" onClick={voice.stop}>
                <AudioLines size={15} />
                关闭麦克风
              </button>
            )}
            {canPause && (
              <button className="secondary" onClick={pause}>
                {held ? '继续' : '暂停'}
              </button>
            )}
            <button className="text-button" onClick={() => navigate('desk')}>
              返回工作台 <ArrowRight size={14} />
            </button>
          </div>
        )}
        {page === 'desk' && (
          <>
            <div className="desk-top">
              <ModeSwitcher mode={mode} disabled={locked} choose={switchMode} />
              <div className="spacer" />
              <div className="robot-model">
                <Bot size={18} />
                <strong>{debug ? 'Grid' : 'G1+'}</strong>
                <span>·</span>
                {debug ? '真值辅助' : 'Isaac Sim 5.1'}
              </div>
              <div className="divider" />
              {!run && !debug ? (
                <button
                  className="text-button settings"
                  onClick={() => show('parameters')}
                  disabled={locked}
                >
                  <SlidersHorizontal size={16} />
                  <span>运行参数</span>
                </button>
              ) : run ? (
                <button
                  className="text-button settings"
                  onClick={() => {
                    setDetail(run.run_id)
                    void refresh()
                  }}
                >
                  <FileText size={16} />
                  运行详情
                </button>
              ) : (
                <span className="amber little">不计分</span>
              )}
            </div>
            {target && status === 'offline' && (
              <div className="notice fault">
                <WifiOff size={16} />
                <span>
                  控制连接中断，命令发送已禁用。{snap ? '正在尝试重连。' : '请检查此运行及任务编号。'}
                </span>
                <div className="spacer" />
                <button onClick={() => select(n)}>返回任务</button>
              </div>
            )}
            {!target && !!absent.length && (
              <div className="notice fault">
                <AlertTriangle size={16} />
                <span>{health ? absent.join('、') + ' 未就绪，暂时无法启动' : '等待 GPU 与服务就绪'}</span>
                <div className="spacer" />
                <button onClick={() => show('services')}>检查服务</button>
              </div>
            )}
            {!target && other && (
              <div className="notice">
                <Activity size={16} />
                此模式已有运行中的实验
                <div className="spacer" />
                <button onClick={() => open({ id: other.run_id, n: other.episode_ids[0] })}>
                  打开实验 <ArrowUpRight size={13} />
                </button>
              </div>
            )}
            {run && active && (
              <div className="notice">
                <RunStatus run={run} />
                <code>{run.run_id}</code>
                <div className="spacer" />
                {voice.phase !== 'off' && (
                  <button onClick={voice.stop}>
                    <AudioLines size={14} />
                    关闭麦克风
                  </button>
                )}
                {control ? (
                  <span>
                    <KeyRound size={13} />
                    控制端
                  </span>
                ) : (
                  <span>
                    <Eye size={14} />
                    只读
                  </span>
                )}
                {claimable && !target?.attempt && <button onClick={channel.claim}>接管控制</button>}
                {control && (
                  <button className="danger-text" onClick={() => show('abort')}>
                    中止运行
                  </button>
                )}
              </div>
            )}
            <div className="desk">
              <section className="stage-card card">
                <EpisodeInfo
                  key={n}
                  ep={ep}
                  opening={run?.opening}
                  locked={locked}
                  pick={() => show('picker')}
                  previous={() => select(n - 1)}
                  next={() => select(n + 1)}
                  en={en}
                  toggle={() => setEN(!en)}
                />
                <Camera
                  episode={ep}
                  channel={channel}
                  files={files}
                  debug={debug}
                  notify={notify}
                  playback={playback}
                  playTime={time}
                  setTime={setTime}
                  starting={starting}
                  focus={
                    live && lab && control
                      ? {
                          voice,
                          micReady: connected && canControl,
                          voiceBusy: !!health?.audio_busy && voice.phase === 'off',
                          pause,
                          canPause,
                          draft,
                          changeDraft: setDraft,
                        }
                      : undefined
                  }
                />
                <Metrics
                  channel={channel}
                  playTime={time}
                  replay={complete && files.some((file) => file.name === 'playback.mp4')}
                />
                <div className="action-bar">
                  {!target ? (
                    <>
                      <ProfileSelect
                        profile={profile}
                        disabled={starting}
                        change={(p) => setConfig({ ...current, profile: p })}
                        above
                      />
                      {!debug && (
                        <span className="limit" title="单次轨迹长度上限">
                          {current.arc.toFixed(2)} m
                        </span>
                      )}
                      <div className="spacer" />
                      <button
                        className={'primary start ' + (debug ? 'debug' : '')}
                        disabled={starting || !!absent.length || !!other}
                        onClick={start}
                      >
                        {starting ? <Spinner /> : <Play size={16} fill="currentColor" />}
                        {starting
                          ? '提交中'
                          : lab
                            ? draft.text.trim()
                              ? '预览指令'
                              : '开始导航'
                            : debug
                              ? '开始调试'
                              : '开始评测'}
                        <kbd>Space</kbd>
                      </button>
                    </>
                  ) : !complete ? (
                    <>
                      <div className="motion">
                        {motion ? (
                          <Dot color={motion === 'RUNNING' ? 'mint' : 'amber'} pulse={!held} />
                        ) : (
                          <Spinner />
                        )}
                        <b>{motion ? (motionText[motion] ?? motion) : '正在启动'}</b>
                        <small>{profiles[profile]}</small>
                      </div>
                      {state?.held_since_ms && snap ? (
                        <Countdown start={state.held_since_ms} server={snap.server_time_ms} />
                      ) : null}
                      <div className="spacer" />
                      {mode !== 'home10_eval' && control && (
                        <>
                          <button
                            className={'primary ' + (held ? '' : 'pause')}
                            onClick={pause}
                            disabled={!canPause}
                          >
                            {holding ? (
                              <Spinner />
                            ) : held ? (
                              <Play size={16} fill="currentColor" />
                            ) : (
                              <Pause size={16} fill="currentColor" />
                            )}
                            {holding ? '等待边界' : held ? '继续导航' : '暂停'}
                          </button>
                          <IconButton
                            className="stop-button"
                            label="结束本局"
                            disabled={!canControl}
                            onClick={() => show('end')}
                          >
                            <Square size={15} fill="currentColor" />
                          </IconButton>
                        </>
                      )}
                      {mode === 'home10_eval' && <span className="little muted">无干预评测</span>}
                    </>
                  ) : (
                    <>
                      {snap?.summary ? (
                        <ResultBadge row={snap.summary} />
                      ) : (
                        <span className="little muted">未评分</span>
                      )}
                      <span className="ending-reason" title={snap?.summary?.reason ?? ''}>
                        {reason(snap?.summary?.reason || state?.reason || run?.reason)}
                      </span>
                      <div className="spacer" />
                      <IconButton label="下载本局产物" onClick={() => show('downloads')}>
                        <Download size={17} />
                      </IconButton>
                      <button className="secondary" onClick={() => goNew(mode)}>
                        <RotateCcw size={15} />
                        重开
                      </button>
                      {!debug && (
                        <button
                          className="primary"
                          onClick={() => goNew(lab ? 'home10_eval' : 'duplex_lab')}
                        >
                          <Plus size={15} />
                          {lab ? '无干预对照' : '交互实验'}
                        </button>
                      )}
                    </>
                  )}
                </div>
              </section>
              <Inspector
                mode={mode}
                channel={channel}
                episode={ep}
                draft={draft}
                changeDraft={setDraft}
                preview={!target && lab && !starting ? () => show('opening') : null}
                voice={voice}
                hasVoice={connected}
                voiceBusy={!!health?.audio_busy && voice.phase === 'off'}
                typing={textarea}
                canSeek={files.some((f) => f.name === 'playback.mp4')}
                seek={seek}
                confirmCancel={() => show('cancel')}
              />
            </div>
            <Shortcuts
              catalog={catalog}
              number={n}
              disabled={locked}
              select={select}
              all={() => navigate('library')}
            />
          </>
        )}
        {page === 'library' && (
          <Library
            catalog={catalog}
            number={n}
            select={select}
            batch={(ids) => {
              setBatch(ids)
              show('batch')
            }}
          />
        )}
        {page === 'history' && <History runs={runs} inspect={setDetail} refresh={refresh} />}
        {page === 'abotn' && <ABotN ready={!!health?.services.nav} notify={notify} />}
        {page === 'go2' && <Go2 health={health} notify={notify} />}
        {page === 'compare' && <Compare runs={runs} catalog={catalog} open={open} notify={notify} />}
      </main>
      {overlay === 'help' && <Help close={close} />}
      {overlay === 'services' && (
        <Services
          speaking={voice.phase !== 'off'}
          close={close}
          health={health}
          refresh={probe}
          logout={() => show('logout')}
        />
      )}
      {overlay === 'parameters' && (
        <Settings
          initial={config}
          close={close}
          health={health}
          save={(c) => {
            setConfig(c)
            close()
            notify('运行参数已更新', 'ok')
          }}
        />
      )}
      {overlay === 'batch' && (
        <Settings
          initial={{ ...current, mode: 'home10_eval', profile: debug ? 'lightnav' : current.profile }}
          close={close}
          health={health}
          batch={batch}
          save={(c) => {
            close()
            void launch(c, batch)
          }}
        />
      )}
      {overlay === 'opening' && !target && lab && draft.text.trim() && (
        <OpeningDialog
          ep={ep}
          profile={profile}
          draft={draft}
          busy={starting}
          blocker={
            other
              ? '已有交互实验，先在运行记录中打开它。'
              : absent.length
                ? '等待服务就绪 · ' + absent.join(' / ')
                : ''
          }
          close={() => {
            close()
            textarea.current?.focus()
          }}
          submit={(command) => launch(current, [n], command)}
        />
      )}
      {overlay === 'picker' && (
        <Dialog wide title="选择任务" close={close}>
          <Library brief catalog={catalog} number={n} select={select} />
        </Dialog>
      )}
      {overlay === 'leave' && nextView && (
        <Confirm
          title="离开当前交互实验？"
          description="切换后会断开这一局的控制连接。若没有其他浏览器接管，12 秒后自动请求暂停。"
          action="切换任务"
          close={close}
          confirm={() => change(nextView.view, nextView.config)}
        />
      )}
      {overlay === 'logout' && (
        <Confirm
          title="退出工作台？"
          description="此浏览器的登录会话将失效。独立评测会继续运行，交互实验在控制租约到期后暂停。"
          action="退出登录"
          close={close}
          confirm={logout}
        />
      )}
      {overlay === 'cancel' && (
        <Confirm
          title="取消当前任务？"
          description="当前任务会被取消。若有挂起或后续任务，执行器将在动作边界切换。否则将原地等待新指令。"
          action="取消任务"
          close={close}
          confirm={() => {
            close()
            submit({ kind: 'cancel' })
          }}
        />
      )}
      {overlay === 'end' && (
        <Confirm
          title="结束本局？"
          description="执行器会在本次动作结束后关闭，保留过程记录。结束后无法继续这一局。"
          action="结束本局"
          close={close}
          confirm={() => {
            close()
            submit({ kind: 'end' })
          }}
        />
      )}
      {overlay === 'abort' && (
        <Confirm
          title="中止整组运行？"
          description="中止会终止本组所有执行进程。已结束的任务会保留，进行中的任务可能没有完整录像与评分。"
          action="中止运行"
          close={close}
          confirm={() => {
            close()
            void abort()
          }}
        />
      )}
      {overlay === 'downloads' && run && (
        <Dialog title={'归档 · #' + pad(n)} close={close}>
          <RunMeta run={run} />
          <FileList files={files} run={run} />
        </Dialog>
      )}
      {selected && (
        <RunInfo
          run={selected}
          notify={notify}
          catalog={catalog}
          close={() => setDetail(null)}
          open={open}
          copy={(r, n) => select(n, configOf(r))}
        />
      )}
    </>
  )
}
export default function App() {
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [toast, setToast] = useState<{ text: string; type: string } | null>(null)
  const timer = useRef<number>(0)
  const notify = useCallback<Notify>((text, type = 'info') => {
    clearTimeout(timer.current)
    setToast({ text, type })
    timer.current = window.setTimeout(() => setToast(null), type === 'warn' ? 5500 : 3300)
  }, [])
  const login = useCallback(async (key?: string) => {
    setLoading(true)
    setError('')
    try {
      if (key) await api('/login', { key })
      setCatalog(await api<Catalog>('/episodes'))
    } catch (e) {
      if (!(e instanceof APIError && e.status === 401 && !key)) setError((e as Error).message || '连接失败')
      setCatalog(null)
    } finally {
      setLoading(false)
    }
  }, [])
  useEffect(() => {
    const locked = () => {
      setCatalog(null)
      setLoading(false)
    }
    window.addEventListener('locked', locked)
    void login(authKey ?? undefined)
    return () => {
      clearTimeout(timer.current)
      window.removeEventListener('locked', locked)
    }
  }, [login])
  const logout = async () => {
    try {
      await api('/logout', {})
      setCatalog(null)
      setToast(null)
    } catch (e) {
      notify((e as Error).message, 'warn')
    }
  }
  return (
    <>
      {catalog ? (
        <Console catalog={catalog} notify={notify} logout={logout} />
      ) : loading ? (
        <div className="splash">
          <Brand />
          <Spinner />
        </div>
      ) : (
        <Login login={login} busy={loading} error={error} />
      )}
      {toast && <Toast value={toast} clear={() => setToast(null)} />}
    </>
  )
}
