import { useEffect, useRef, useState } from 'react'
import {
  Activity,
  ArrowUpRight,
  Camera,
  Check,
  CircleHelp,
  Copy,
  Cpu,
  Download,
  Eye,
  Focus,
  GitBranch,
  Link2,
  LoaderCircle,
  LockKeyhole,
  Maximize2,
  Minimize2,
  Pause,
  Play,
  Radio,
  Route,
  ScanLine,
  Send,
  ShieldCheck,
  Square,
  Terminal,
  Unlink,
  Wifi,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import { api, tab, wsUrl } from './api'
import type { Health, Notify } from './model'
import { Dialog, Dot, IconButton, Spinner } from './ui'
import { RobotDrawing } from './go2Robot'
import './go2.css'

type Point = [number, number, number]
type Sensor = {
  pose: Point | null
  speed: Point | null
  mode: number | null
  state_age: number | null
  scan_age: number | null
  ranges: (number | null)[]
  frame_id: string
  calibrated: boolean
  block: string
  keys: number | null
  receipt: string
  ack: number
  output: [number, number]
}
type Cmd =
  | 'pair'
  | 'demo'
  | 'start'
  | 'end'
  | 'hold'
  | 'resume'
  | 'interrupt'
  | 'query'
  | 'monitor'
  | 'append'
  | 'replace'
  | 'disconnect'
type Policy = {
  state: string
  goal: string
  decisions: number
  elapsed: number
  vision: boolean
  median_ms: number | null
  timings: number[]
  busy: boolean
  prediction: {
    dt: number
    ms: number
    source: number
    points: Point[]
    stop: boolean
    checking?: boolean
  } | null
  dialogue: { role: string; text: string; evidence_ids?: string[] }[]
  tasks: { text: string; state: string }[]
}
type Snapshot = {
  commit: string
  id: string
  revision: number
  mine: boolean
  demo: boolean
  device: { mode: 'shadow' | 'live' | 'replay'; camera: string; interface: string; commit: string } | null
  image: string
  key: string
  seq: number
  size: [number, number] | null
  age: number | null
  fps: number
  rtt: number | null
  telemetry: Sensor | null
  trace: Point[]
  events: { at: number; text: string; level: string }[]
  policy: Policy | null
}
const actions: Record<Cmd, string> = {
  pair: '生成配对码',
  demo: '存档演练',
  start: '开始推理',
  end: '结束任务',
  hold: '暂停',
  resume: '恢复',
  interrupt: '临时改道',
  query: '提问',
  monitor: '沿途观察',
  append: '追加目标',
  replace: '更改目标',
  disconnect: '断开设备',
}
const reason: Record<string, string> = {
  state: '运动状态超时',
  posture: '机器人状态异常',
  avoidance: '机载端未确认避障开启，运动输出已锁定。',
  avoidance_off: '机身已报告避障关闭，运动输出已锁定。',
  avoidance_unknown: '未收到有效的避障状态，运动输出已锁定。',
  // Older collectors can still report these blocks until the next Mac install.
  scan: '旧版 Orin 正在检查点云，请更新采集器',
  coverage: '旧版 Orin 正在检查雷达覆盖，请更新采集器',
  obstacle: '旧版 Orin 检测到近处障碍',
  button: '旧版 Orin 正在检查手柄，请更新采集器',
  camera: '相机超时',
  trajectory: '轨迹不可执行',
  sdk: 'SDK 异常',
  link: '无线链路超时',
  expired: '轨迹已过期',
  timer: '控制周期超时',
  protocol: '协议异常',
  readonly: '运动输出已锁定',
}
const receipts: Record<string, string> = {
  idle: '未下发',
  preview: '只读回执',
  queued: '等待本地执行',
  sent: '已发速度请求',
  halt: '已发停止请求',
  expired: '建议已过期',
  error: '停止请求异常',
}
const num = (n?: number | null, digits = 0) => (n != null ? n.toFixed(digits) : '—')
const clock = (v: number) => [Math.floor(v / 60), v % 60].map((n) => String(n).padStart(2, '0')).join(':')
function useStream() {
  const [s, set] = useState<Snapshot | null>(null)
  const [online, mark] = useState(false)
  useEffect(() => {
    let stopped = false,
      retry = 0,
      timer = 0,
      watchdog = 0,
      ws: WebSocket
    function open() {
      let last = '',
        image = ''
      ws = new WebSocket(wsUrl('/go2/watch'))
      const ask = () => {
        if (stopped || ws.readyState !== 1) return
        ws.send(JSON.stringify({ tab, last, visible: !document.hidden }))
        watchdog = window.setTimeout(() => {
          mark(false)
          ws.close()
        }, 1800)
      }
      ws.onopen = ask
      ws.onmessage = (e) => {
        if (stopped) return
        clearTimeout(watchdog)
        const data = JSON.parse(e.data) as Snapshot
        if (data.image || !data.key) image = data.image
        last = data.key
        mark(true)
        set({ ...data, image })
        timer = window.setTimeout(ask, document.hidden ? 720 : data.id ? 110 : 450)
      }
      ws.onclose = (e) => {
        clearTimeout(watchdog)
        clearTimeout(timer)
        if (stopped) return
        mark(false)
        set(null)
        if (e.code === 4401) window.dispatchEvent(new Event('locked'))
        else retry = window.setTimeout(open, 1300)
      }
    }
    // Close the control session immediately when the page is hidden.
    const hide = () => {
      if (document.hidden) ws.close()
    }
    document.addEventListener('visibilitychange', hide)
    open()
    return () => {
      document.removeEventListener('visibilitychange', hide)
      stopped = true
      clearTimeout(retry)
      clearTimeout(timer)
      clearTimeout(watchdog)
      ws.close()
    }
  }, [])
  return { s, online }
}

function Scope({ s }: { s: Snapshot | null }) {
  const [view, select] = useState<'lidar' | 'plan' | 'path'>('lidar')
  const [scale, zoom] = useState(4)
  const scan = s?.telemetry
  const path = s?.trace ?? []
  const origin = scan?.pose ?? path.at(-1)
  const replay = s?.device?.mode === 'replay'
  const lidar = view === 'lidar' && !replay
  const pts = scan?.ranges ?? []
  const known = pts.filter((p): p is number => p != null)
  const fresh = s?.age != null && s.age < 750
  const stale = !fresh || scan?.scan_age == null || scan.scan_age > 0.35
  const nearest = known.length && !stale ? Math.min(...known) : null
  const output = (p: Point) => {
    const a = origin?.[2] || 0
    let [x, y] = p
    if (origin && view === 'path') {
      const dx = x - origin[0],
        dy = y - origin[1]
      x = dx * Math.cos(a) + dy * Math.sin(a)
      y = dy * Math.cos(a) - dx * Math.sin(a)
    }
    return `${145 - (y * 82) / scale},${101 - (x * 82) / scale}`
  }
  const prediction = s?.policy?.prediction
  return (
    <div className="g2-card g2-scope">
      <div className="g2-row">
        <div className="g2-switch">
          {(s?.device && !replay ? (['lidar', 'plan', 'path'] as const) : (['lidar', 'path'] as const)).map(
            (v) => (
              <button key={v} aria-pressed={view === v} onClick={() => select(v)}>
                {v === 'lidar' ? (
                  <ScanLine size={15} />
                ) : v === 'plan' ? (
                  <Activity size={15} />
                ) : (
                  <Route size={15} />
                )}
                {v === 'lidar'
                  ? replay
                    ? '局部建议'
                    : s?.device
                      ? '雷达'
                      : '近场雷达'
                  : v === 'plan'
                    ? '建议'
                    : s?.device && !replay
                      ? '轨迹'
                      : '行走轨迹'}
              </button>
            ),
          )}
        </div>
        <div className="spacer" />
        <IconButton label="缩小量程" disabled={scale <= 1} onClick={() => zoom(scale / 2)}>
          <ZoomIn size={16} />
        </IconButton>
        <IconButton label="放大量程" disabled={scale >= 32} onClick={() => zoom(scale * 2)}>
          <ZoomOut size={16} />
        </IconButton>
      </div>
      <div className="g2-scope-body">
        <svg
          viewBox="0 0 290 200"
          role="img"
          aria-label={
            lidar ? '雷达回波距离' : view === 'path' ? '以当前位置为中心的轨迹' : '相机帧对应的预测轨迹'
          }
        >
          <defs>
            <radialGradient id="g2-radar">
              <stop stopColor="#2bd2b6" stopOpacity=".18" />
              <stop offset="1" stopColor="#0b1c25" stopOpacity=".1" />
            </radialGradient>
            <clipPath id="g2-circle">
              <circle cx="145" cy="101" r="89" />
            </clipPath>
          </defs>
          <circle cx="145" cy="101" r="88" fill="url(#g2-radar)" />
          <g fill="none" stroke="#25404d" strokeWidth=".8">
            {[20.5, 41, 61.5, 82].map((r) => (
              <circle key={r} cx="145" cy="101" r={r} />
            ))}
            {Array.from({ length: 12 }, (_, i) => (
              <path
                key={i}
                d="M145 18V101"
                transform={`rotate(${i * 30} 145 101)`}
                strokeDasharray={i % 3 === 0 ? '0' : '2 5'}
              />
            ))}
            <circle
              cx="145"
              cy="101"
              r="87"
              strokeDasharray="1.2 3.35"
              strokeWidth="3.5"
              stroke="#4c6a76"
            />
          </g>
          <path d="M145 101L107 30Q145 10 183 30Z" fill="#63efda" opacity=".07" />
          <g clipPath="url(#g2-circle)">
            {view === 'path' ? (
              <polyline
                fill="none"
                stroke="#67daf9"
                strokeWidth="2.4"
                points={path.map(output).join(' ')}
              />
            ) : (
              <>
                {lidar &&
                  !stale &&
                  pts.map(
                    (d, i) =>
                      d !== null &&
                      d <= scale && (
                        <path
                          key={i}
                          d={`M141 ${101 - (d * 82) / scale}h8`}
                          transform={`rotate(${-i * 10} 145 101)`}
                          stroke="#ffbb71"
                          strokeWidth="3"
                          strokeLinecap="round"
                        />
                      ),
                  )}
                {!lidar && prediction && !prediction.stop && fresh && (
                  <polyline
                    fill="none"
                    stroke="#69ffe4"
                    strokeWidth="3"
                    points={'145,101 ' + prediction.points.map(output).join(' ')}
                  />
                )}
              </>
            )}
          </g>
          <path d="M145 92L152 107L145 104L138 107Z" fill="#69ffe4" stroke="#9dfff6" />
          <g fill="#90afbf" textAnchor="middle" fontSize="9" fontFamily="var(--mono)">
            <text x="145" y="10">
              FWD
            </text>
            <text x="47" y="104">
              L
            </text>
            <text x="243" y="104">
              R
            </text>
            <text x="145" y="199">
              {scale} m
            </text>
          </g>
        </svg>
        <div className="g2-scope-data">
          <small>{view === 'path' ? '轨迹采样' : lidar ? '最近回波' : '预测点数'}</small>
          <strong>
            {view === 'path'
              ? path.length || '—'
              : lidar
                ? num(nearest, 2)
                : prediction?.points.length || '—'}
            <em>{lidar ? ' m' : ' 点'}</em>
          </strong>
          <span>
            {view === 'path'
              ? replay
                ? '存档位姿'
                : '机身里程计'
              : lidar
                ? stale
                  ? '暂无点云 · 可选'
                  : scan?.calibrated
                    ? '机身坐标系'
                    : '原始雷达坐标'
                : '仅推理预览'}
          </span>
          <small>{view === 'path' ? '当前航向' : lidar ? '有效扇区' : '轨迹时距'}</small>
          <b>
            {view === 'path'
              ? origin
                ? num((origin[2] * 180) / Math.PI) + '°'
                : '—'
              : lidar
                ? stale
                  ? '—'
                  : known.length + ' / 36'
                : prediction
                  ? prediction.dt + ' s'
                  : '—'}
          </b>
        </div>
      </div>
    </div>
  )
}

function Guide({
  commit,
  code,
  close,
  notify,
}: {
  commit?: string
  code: { value: string; until: number } | null
  close: () => void
  notify: Notify
}) {
  const [left, set] = useState(0)
  useEffect(() => {
    if (!code) return
    const tick = () => set(Math.max(0, Math.ceil((code.until - Date.now()) / 1000)))
    tick()
    const task = setInterval(tick, 500)
    return () => clearInterval(task)
  }, [code])
  const [copied, copy] = useState('')
  async function write(text: string) {
    try {
      await navigator.clipboard.writeText(text)
      copy(text)
      setTimeout(() => copy(''), 1800)
    } catch {
      notify('请手动选择并复制文本', 'warn')
    }
  }
  return (
    <Dialog title={code ? '配对 Jetson Orin' : '接入 Go2 EDU'} close={close}>
      <div className="g2-guide">
        {code && (
          <>
            <p>在 Orin 端提示输入配对码时粘贴。仅限一次连接，请勿分享。</p>
            <div className="g2-code">
              <code>{left ? code.value : '已过期，请重新生成'}</code>
              <IconButton label="复制配对码" disabled={!left} onClick={() => write(code.value)}>
                {copied === code.value ? <Check size={16} /> : <Copy size={16} />}
              </IconButton>
            </div>
            <small>有效时间 {clock(left)}</small>
          </>
        )}
        <div className="g2-version">
          <GitBranch size={15} /> GPU 网关 · {commit || '检测中'}
        </div>
        <p>在 GPU 项目根目录运行第一条命令，复制输出到 Mac 执行。已有同版仓库可直接从第二步开始。</p>
        {[
          [
            '获取克隆命令',
            '示例对应 ssh root@localhost -p 2223。其他连接请填实际地址或已配置的 SSH 别名。',
            'bash scripts/go2.sh clone root@localhost:2223',
          ],
          [
            '检查环境',
            '在 Mac 进入 DuplexNav 根目录，保持 VPN 和 SSH 转发开启。依次输入 GPU 地址和 Orin 地址。',
            'bash deploy/go2/mac.sh setup && bash deploy/go2/mac.sh doctor',
          ],
          [
            '安装并自检',
            '检查相机和运动状态。雷达与手柄可选。若缺少 unitree_sdk2py，在 Mac 执行 bash deploy/go2/mac.sh sdk。',
            'bash deploy/go2/mac.sh install && bash deploy/go2/mac.sh check',
          ],
          [
            '连接工作台',
            '已有 7861 本地转发时跳过此步。否则另开终端并保持运行。',
            'bash deploy/go2/mac.sh tunnel',
          ],
          [
            '只读取流',
            '确认双端转发可用，在提示处粘贴配对码。',
            'bash deploy/go2/mac.sh probe && bash deploy/go2/mac.sh shadow',
          ],
          [
            '实机控制（可选）',
            '先断开只读连接，再运行此命令并重新配对。无需填写 safety.json。雷达和手柄仅供显示，请准备独立停车手段。',
            'bash deploy/go2/mac.sh drive',
          ],
        ].map(([title, desc, cmd], i) => (
          <section key={cmd}>
            <b>
              {i + 1}　{title}
            </b>
            <p>{desc}</p>
            <div className="g2-code">
              <code>{cmd}</code>
              <IconButton label={'复制' + title + '命令'} onClick={() => write(cmd)}>
                {copied === cmd ? <Check size={15} /> : <Copy size={15} />}
              </IconButton>
            </div>
          </section>
        ))}
        <p>配对完成后会自动显示画面。网页不能开启机载运动权限。</p>
      </div>
    </Dialog>
  )
}

export function Go2({ health, notify }: { health: Health | null; notify: Notify }) {
  const { s, online } = useStream()
  const [guide, show] = useState(false)
  const [code, pair] = useState<{ value: string; until: number } | null>(null)
  const [pending, setPending] = useState<Cmd | null>(null)
  const [modal, confirm] = useState<{ op: Cmd; revision: number; id: string; text: string } | null>(null)
  const [text, edit] = useState('')
  const [vision, setVision] = useState(false)
  const [kind, choose] = useState<Cmd>('query')
  const [panel, change] = useState<'chat' | 'events' | 'tasks'>('chat')
  const [full, expand] = useState(false)
  const [detail, toggle] = useState(false)
  const messages = useRef<HTMLDivElement>(null)
  const device = s?.device,
    p = s?.policy,
    t = s?.telemetry
  const ready = !!device,
    live = device?.mode === 'live',
    replay = device?.mode === 'replay'
  const connected = !!(s?.image && s.age != null && s.age < 750 && online)
  const running = p?.state === 'RUNNING',
    held = p?.state === 'HELD' || p?.state === 'HOLD_PENDING',
    active = running || held
  const blocked = !!(live && t?.block)
  const pred = p?.prediction
  const canStart = connected && health?.services.nav && !blocked
  const status = !online
    ? '连接网关中'
    : !ready
      ? '等待接入'
      : !connected
        ? '画面中断'
        : running
          ? pred?.checking
            ? '停止复核'
            : '推理中'
          : held
            ? '已暂停'
            : p?.state === 'ENDED'
              ? '推理已结束'
              : '已连接'
  const mode = live ? '实机控制' : replay ? '存档演练' : ready ? '实机只读' : '只读待命'
  const hasControl = !running || s?.mine
  const readOnly = !live
  const last = s?.events[0]
  const warning = useRef<number | null>(null)
  useEffect(() => {
    if (last && last.level === 'warn' && last.at !== warning.current) {
      warning.current = last.at
      if (!last.text.startsWith('已撤销后续') && last.text !== '已断开设备') notify(last.text, 'warn')
    }
  }, [last, notify])
  useEffect(() => {
    if (s?.id) {
      pair(null)
      show(false)
    }
    edit('')
    confirm(null)
    choose('query')
    change('chat')
  }, [s?.id])
  useEffect(() => {
    if (messages.current && panel === 'chat') messages.current.scrollTop = messages.current.scrollHeight
  }, [panel, p?.dialogue.at(-1)?.text])
  useEffect(() => {
    if (!full) return
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') expand(false)
    }
    document.addEventListener('keydown', escape)
    return () => document.removeEventListener('keydown', escape)
  }, [full])
  async function send(op: Cmd, confirmed = false) {
    if (!s || !online) return
    if (
      !confirmed &&
      (op === 'disconnect' ||
        (live && (['start', 'interrupt', 'replace', 'append', 'resume'] as Cmd[]).includes(op)))
    ) {
      confirm({ op, revision: s.revision, id: s.id, text })
      return
    }
    if (confirmed && (modal?.id !== s.id || modal?.revision !== s.revision || text !== modal.text)) {
      confirm(null)
      notify('连接或任务已变化，请重新确认', 'warn')
      return
    }
    confirm(null)
    setPending(op)
    try {
      const withText = ['interrupt', 'replace', 'append', 'query', 'monitor', 'start'].includes(op)
      const data = await api<{ code?: string; ttl: number }>('/go2/action', {
        op,
        device: s.id,
        revision: s.revision,
        text: withText ? text.trim() : '',
        vision,
        confirm_live: live && confirmed,
      })
      if (op === 'start') choose('query')
      if (data.code) {
        pair({ value: data.code, until: Date.now() + data.ttl * 1000 })
        show(true)
        return
      }
      if (withText) {
        edit('')
        change('chat')
      }
      notify(
        op === 'hold'
          ? '已撤销建议，请核对本地停车状态'
          : op === 'demo'
            ? '已接入存档画面，运动通道关闭'
            : op === 'start'
              ? '任务已接收，等待预测'
              : op === 'disconnect'
                ? '设备连接已关闭'
                : actions[op] + '请求已受理',
        'ok',
      )
    } catch (err) {
      notify((err as Error).message, 'warn')
    } finally {
      setPending(null)
    }
  }
  function download() {
    if (!s) return
    const url = URL.createObjectURL(
      new Blob([JSON.stringify({ ...s, image: undefined }, null, 2)], { type: 'application/json' }),
    )
    const a = document.createElement('a')
    a.download = 'go2-' + Date.now() + '.json'
    a.href = url
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const op = active ? kind : 'start'
  const busy = !!pending
  const hint = !online
    ? '网关连接中'
    : ready && !connected
      ? '正在等待最新画面'
      : ready && !active && !health?.services.nav
        ? '导航服务离线，请在镜像启动 nav'
        : held && kind !== 'query'
          ? '暂停期间可以提问，恢复后可修改任务'
          : active && kind === 'monitor' && !p?.vision
            ? '沿途观察需要在任务开始前勾选视觉复核'
            : ''
  const canSubmit = !!(
    text.trim() &&
    !busy &&
    connected &&
    hasControl &&
    (active
      ? (!held || kind === 'query') &&
        (kind !== 'monitor' || p?.vision) &&
        (!blocked || kind === 'query' || kind === 'monitor')
      : canStart && (!vision || health?.services.vision))
  )
  const channelRows = [
    {
      icon: Cpu,
      name: 'Jetson Orin',
      info: ready && !replay ? device.interface + ' · SDK2' : 'Go2 EDU · ROS 2 Foxy',
      ok: !!(connected && !replay),
      label: replay ? '未接入' : ready ? '等待画面' : '待配对',
    },
    {
      icon: Wifi,
      name: replay ? '回放输入' : 'Mac 中转',
      info: replay ? device.interface + ' · JPEG' : 'SSH 隧道 · VPN',
      ok: !!(connected && (replay || s?.rtt != null)),
      label: '待验证',
    },
    {
      icon: Route,
      name: 'LightNav',
      info: '导航预测 · 远程 GPU',
      ok: !!health?.services.nav,
      label: health ? '离线' : '检测中',
    },
    {
      icon: Eye,
      name: '视觉复核',
      info: 'Qwen · 可选',
      ok: !!health?.services.vision,
      label: health ? '未启用' : '检测中',
    },
  ]
  const chips = ['沿走廊直行，在门前停下', '向前走，到沙发旁停下']
  return (
    <div className={'g2 ' + (live ? 'is-live' : '')}>
      <div className="g2-title">
        <div>
          <span className="g2-kicker">
            <i />
            FIELD CONTROL <em>/</em> 01
          </span>
          <div className="g2-row">
            <h1>
              Go2 EDU <span>实机导航</span>
            </h1>
            <span className={'g2-pill ' + (running ? 'on' : '')}>
              <Dot color={connected ? 'mint' : ready ? 'amber' : 'gray'} pulse={!!running} />
              {status}
            </span>
          </div>
        </div>
        <div className="g2-actions">
          <button
            className="g2-help"
            onClick={() => {
              pair(null)
              show(true)
            }}
          >
            <CircleHelp size={16} />
            接入指南
          </button>
          {ready ? (
            <button className="secondary" disabled={busy} onClick={() => send('disconnect')}>
              <Unlink size={16} />
              断开{replay ? '演练' : '设备'}
            </button>
          ) : (
            <>
              {s?.demo && (
                <button className="secondary" disabled={!online || busy} onClick={() => send('demo')}>
                  <Play size={15} />
                  存档演练
                </button>
              )}
              <button className="primary" disabled={!online || busy} onClick={() => send('pair')}>
                {pending === 'pair' ? <Spinner /> : <Link2 size={16} />}配对 Orin
              </button>
            </>
          )}
        </div>
      </div>
      <div className="g2-layout">
        <div className="g2-main">
          <div className="g2-card g2-view">
            <div className={'g2-screen ' + (full ? 'g2-full' : '')}>
              <div className="g2-hud">
                <span>
                  <Camera size={16} />
                  {ready ? (replay ? '演练画面' : '前视相机') : '设备概览'}
                </span>
                <span className="g2-lock">
                  {readOnly ? <LockKeyhole size={13} /> : <Radio size={13} />}
                  {mode}
                </span>
                <div className="spacer" />
                <IconButton label={full ? '退出全屏' : '放大画面'} onClick={() => expand(!full)}>
                  {full ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
                </IconButton>
              </div>
              {s?.image ? (
                <>
                  <img
                    className={'g2-video ' + (!connected ? 'stale' : '')}
                    src={'data:image/jpeg;base64,' + s.image}
                    alt={replay ? 'ABotN 前视存档帧' : 'Go2 实时画面'}
                  />
                  <Focus className="g2-reticle" size={34} />
                  {!connected && <div className="g2-lost">画面已过期</div>}
                </>
              ) : (
                <RobotDrawing />
              )}
              <div className="g2-caption">
                <span>
                  <i />
                  {s?.size
                    ? s.size.join(' × ') + '  /  ' + device?.camera.toUpperCase()
                    : 'UNITREE   /   GO2 EDU'}
                </span>
                {full && running ? (
                  <button className="g2-stop" onClick={() => send('hold')}>
                    <Pause size={14} />
                    暂停任务
                  </button>
                ) : (
                  <span>{s?.seq ? 'FRAME  ' + String(s.seq).padStart(5, '0') : '结构示意'}</span>
                )}
              </div>
            </div>
            <div className="g2-metrics">
              {[
                ['画面帧率', num(connected ? s?.fps : null, 1), 'FPS'],
                ['链路往返', num(connected ? s?.rtt : null), 'ms'],
                ['导航预测', num(pred?.ms), 'ms'],
                [
                  '实测速度',
                  num(
                    connected && t?.speed && t.state_age != null && t.state_age < 0.25
                      ? Math.hypot(t.speed[0], t.speed[1])
                      : null,
                    2,
                  ),
                  'm/s',
                ],
              ].map(([k, v, u]) => (
                <div key={k}>
                  <small>{k}</small>
                  <strong>
                    {v}
                    <em>{u}</em>
                  </strong>
                </div>
              ))}
            </div>
          </div>
          <div className="g2-card g2-task">
            <div className="g2-row">
              <h2>
                <Terminal size={19} />
                导航指令
              </h2>
              <div className="spacer" />
              {active ? (
                <>
                  <code>{clock(p.elapsed)}</code>
                  {running ? (
                    <button className="secondary" onClick={() => send('hold')}>
                      <Pause size={14} />
                      暂停
                    </button>
                  ) : (
                    <button
                      className="primary"
                      disabled={!canStart || busy || p.state !== 'HELD'}
                      onClick={() => send('resume')}
                    >
                      <Play size={14} />
                      恢复
                    </button>
                  )}
                  <button className="g2-stop" onClick={() => send('end')}>
                    <Square size={13} fill="currentColor" />
                    结束
                  </button>
                </>
              ) : (
                <label className="g2-option">
                  <input
                    type="checkbox"
                    disabled={!health?.services.vision && !vision}
                    checked={vision}
                    onChange={(e) => setVision(e.target.checked)}
                  />
                  视觉复核
                </label>
              )}
            </div>
            {active && (
              <div className="g2-goal">
                <Dot color={held ? 'amber' : 'mint'} pulse={running} />
                <strong>{p.goal}</strong>
                {p.busy && <LoaderCircle size={16} className="spin" />}
                <span>#{p.decisions}</span>
              </div>
            )}
            {live && (
              <p role="alert" className="g2-warning">
                {blocked
                  ? reason[t?.block ?? ''] || '现场保护生效'
                  : '雷达和手柄仅供显示。靠近障碍或松开按键不会触发本程序停车。'}
              </p>
            )}
            {hint && (
              <p className="g2-hint" role="status">
                {hint}
              </p>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                if (canSubmit) void send(op)
              }}
              className="g2-compose"
            >
              {active && (
                <select aria-label="指令类型" value={kind} onChange={(e) => choose(e.target.value as Cmd)}>
                  {(['query', 'interrupt', 'replace', 'append', 'monitor'] as const).map((cmd) => (
                    <option key={cmd} value={cmd}>
                      {actions[cmd]}
                    </option>
                  ))}
                </select>
              )}
              <input
                aria-label="Go2 导航指令"
                placeholder={
                  active
                    ? kind === 'query'
                      ? '询问当前任务或画面…'
                      : '输入新的目标或观察要求…'
                    : '输入导航目标，或选择一条示例指令…'
                }
                maxLength={500}
                value={text}
                onChange={(e) => edit(e.target.value)}
              />
              <button className="primary" disabled={!canSubmit}>
                {pending === op ? (
                  <Spinner />
                ) : active ? (
                  <Send size={16} />
                ) : (
                  <Play size={16} fill="currentColor" />
                )}
                {active ? '发送' : live ? '开始导航' : '开始推理'}
              </button>
            </form>
            <div className="g2-chips">
              {!active ? (
                chips.map((v) => (
                  <button key={v} onClick={() => edit(v)}>
                    {v}
                    <ArrowUpRight size={13} />
                  </button>
                ))
              ) : (
                <>
                  <button
                    onClick={() => {
                      choose('query')
                      edit('当前任务进度？')
                    }}
                  >
                    询问进度
                  </button>
                  {p.tasks.some((i) => i.state === 'suspended') && (
                    <button disabled={!running || !hasControl} onClick={() => send('resume')}>
                      返回原任务
                    </button>
                  )}
                  <small>{hasControl ? receipts[t?.receipt || 'idle'] : '其他页面正在控制'}</small>
                </>
              )}
            </div>
          </div>
          <div className="g2-card g2-log">
            <div className="g2-row">
              <div className="g2-switch">
                {(['chat', 'events', 'tasks'] as const).map((v, i) => (
                  <button key={v} aria-pressed={panel === v} onClick={() => change(v)}>
                    {['对话', '事件', '任务队列'][i]}
                  </button>
                ))}
              </div>
              <div className="spacer" />
              <IconButton label="导出当前状态与事件" disabled={!s} onClick={download}>
                <Download size={16} />
              </IconButton>
            </div>
            <div className="g2-list" ref={messages} aria-live="polite">
              {panel === 'chat' &&
                (p?.dialogue.length ? (
                  p.dialogue.map((v, i) => (
                    <p key={i}>
                      <b>{v.role === 'user' ? '操作员' : 'DuplexNav'}</b>
                      {v.role === 'user' && (v.text === 'hold' || v.text === 'resume')
                        ? actions[v.text]
                        : v.text}{' '}
                      <small>{v.evidence_ids?.join(' · ')}</small>
                    </p>
                  ))
                ) : (
                  <p>
                    {ready
                      ? '画面已接入。输入导航目标后，可随时提问、追加目标或改道。'
                      : '配对 Orin 或加载存档，开始第一轮导航推理。'}
                  </p>
                ))}
              {panel === 'events' &&
                (s?.events.length ? (
                  s.events.map((e, i) => (
                    <p key={i}>
                      <code>{new Date(e.at).toLocaleTimeString('zh-CN', { hour12: false })}</code>
                      {e.text}
                    </p>
                  ))
                ) : (
                  <p>暂无设备事件</p>
                ))}
              {panel === 'tasks' &&
                (p?.tasks.length ? (
                  p.tasks.map((v, i) => (
                    <p key={i}>
                      <b>
                        {(
                          {
                            active: '当前',
                            suspended: '挂起',
                            queued: '等待',
                            completed: '完成',
                            cancelled: '取消',
                            paused: '暂停',
                            ended: '结束',
                          } as Record<string, string>
                        )[v.state] || v.state}
                      </b>
                      {v.text}
                    </p>
                  ))
                ) : (
                  <p>暂无任务</p>
                ))}
            </div>
          </div>
        </div>
        <aside>
          <section className="g2-card g2-status">
            <div className="g2-row">
              <h2>
                <Activity size={18} />
                部署链路
              </h2>
              <div className="spacer" />
              <span className={'g2-tiny ' + (online ? 'mint' : 'amber')}>
                <Dot color={online ? 'mint' : 'amber'} />
                {online ? '网关在线' : '正在重连'}
              </span>
            </div>
            <div className="g2-links">
              {channelRows.map(({ icon: Icon, name, info, ok, label }) => (
                <div key={name} className={ok ? 'on' : ''}>
                  <span>
                    <Icon size={19} />
                  </span>
                  <div>
                    <b>{name}</b>
                    <small>{info}</small>
                  </div>
                  <em>
                    <Dot color={ok ? 'mint' : 'gray'} />
                    {ok ? '已连接' : label}
                  </em>
                </div>
              ))}
            </div>
            <button className="g2-detail" aria-expanded={detail} onClick={() => toggle(!detail)}>
              <ShieldCheck size={16} />
              {live ? '运动与遥测' : '运动输出已锁定'}
              <span>
                {detail ? '收起' : '详情'} {detail ? '−' : '+'}
              </span>
            </button>
            {detail && (
              <div className="g2-diagnostics">
                {[
                  ['GPU 网关版本', s?.commit],
                  ['Orin 采集器版本', replay ? null : device?.commit],
                  ['设备网卡', device?.interface],
                  ['里程计时龄', t?.state_age != null ? num(1000 * t.state_age) + ' ms' : null],
                  ['画面时龄', s?.age != null ? num(s.age) + ' ms' : null],
                  ['预测耗时中位数', p?.median_ms != null ? num(p.median_ms) + ' ms' : null],
                  ['雷达坐标', t?.frame_id],
                  ['点云时龄', t?.scan_age != null ? num(1000 * t.scan_age) + ' ms' : null],
                  ['手柄按键', t?.keys],
                  ['运动模式', t?.mode],
                  [
                    '请求速度',
                    live && t ? num(t.output[0], 2) + ' m/s · ' + num(t.output[1], 2) + ' rad/s' : null,
                  ],
                  ['最新回执', t ? receipts[t.receipt] : null],
                  ['控制状态', reason[t?.block || ''] || (live ? '允许受控请求' : '等待接入')],
                ].map(([key, val]) => (
                  <div key={key}>
                    {key}
                    <b>{val ?? '—'}</b>
                  </div>
                ))}
              </div>
            )}
          </section>
          <Scope key={s?.id} s={s} />
          <section className="g2-card g2-advice">
            <h3>
              <Radio size={16} />
              {last?.level === 'warn' ? '链路提醒' : !ready ? '准备接入' : replay ? '回放说明' : '最近事件'}
            </h3>
            <p>
              {last?.level === 'warn'
                ? last.text
                : !ready
                  ? '先在 Mac 建立双端 SSH 隧道，再复制配对码到 Orin 客户端。'
                  : replay
                    ? '图像和位姿来自存档，预测不会改变回放路线。'
                    : last?.text}
            </p>
            {ready && last?.level !== 'warn' && (
              <button onClick={() => change('events')}>
                查看事件 <ArrowUpRight size={14} />
              </button>
            )}
            {!ready && (
              <button
                onClick={() => {
                  pair(null)
                  show(true)
                }}
              >
                <GitBranch size={14} />
                仓库接入 · {s?.commit || '检测中'}
              </button>
            )}
          </section>
        </aside>
      </div>
      {guide && (
        <Guide
          commit={s?.commit}
          code={code}
          close={() => {
            pair(null)
            show(false)
          }}
          notify={notify}
        />
      )}
      {modal && (
        <Dialog
          title={modal.op === 'disconnect' ? '断开当前连接？' : '确认实机操作'}
          close={() => confirm(null)}
        >
          <p>
            {modal.op === 'disconnect'
              ? '断开会终止当前任务、释放控制权并清除实时画面。重新接入设备需要新的配对码。'
              : '此操作可能让机器狗移动。雷达和手柄仅供显示，请确认周围无人、无障碍，并能独立停车。'}
          </p>
          <div className="dialog-buttons">
            <button className="secondary" onClick={() => confirm(null)}>
              取消
            </button>
            <button className="danger" onClick={() => send(modal.op, true)}>
              确认{modal.op === 'start' ? '实机导航' : actions[modal.op]}
            </button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
