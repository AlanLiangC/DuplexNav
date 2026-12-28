import { useState } from 'react'
import type { ReactNode } from 'react'
import {
  AudioLines,
  Box,
  Check,
  ChevronDown,
  CircuitBoard,
  Database,
  FlaskConical,
  Gamepad2,
  ScanLine,
  GitCompareArrows,
  Grid2X2,
  History,
  Keyboard,
  LayoutDashboard,
  Library,
  LockKeyhole,
  LogOut,
  Play,
  Radar,
  RefreshCw,
  Route,
  ShieldCheck,
  Sparkles,
  Scan,
} from 'lucide-react'
import type { Config, Health, Mode, Page, Profile } from './model'
import { components, missing, modes, profiles } from './model'
import { Brand, Dialog, Dot, IconButton, Select, Spinner } from './ui'
import { DeviceCheck } from './deviceCheck'

const nav = [
  { id: 'desk', name: '导航工作台', Icon: LayoutDashboard },
  { id: 'library', name: '任务库', Icon: Library },
  { id: 'history', name: '运行记录', Icon: History },
  { id: 'compare', name: '结果对比', Icon: GitCompareArrows },
  { id: 'abotn', name: 'ABotN', Icon: Box },
  { id: 'go2', name: 'Go2 实机', Icon: ScanLine },
] as const

export function Header({
  health,
  page,
  navigate,
  services,
  help,
}: {
  health: Health | null
  page: Page
  navigate: (p: Page) => void
  services: () => void
  help: () => void
}) {
  const required = page === 'go2' ? ['nav'] : Object.keys(components)
  const failed = required.filter((key) => !health?.services[key])
  return (
    <header className="top-bar">
      <div className="bar-inner">
        <button aria-label="返回工作台" onClick={() => navigate('desk')}>
          <Brand />
        </button>
        <nav>
          {nav.map(({ id, name, Icon }) => (
            <button key={id} aria-current={page === id ? 'page' : undefined} onClick={() => navigate(id)}>
              <Icon size={16} />
              {name}
            </button>
          ))}
        </nav>
        <div className="spacer" />
        <button
          className={'health ' + (health && failed.length ? 'degraded' : '')}
          aria-label="查看服务状态"
          title="查看服务状态"
          onClick={services}
        >
          <Dot
            color={!health ? 'gray' : failed.length ? 'amber' : 'mint'}
            pulse={!!health && !failed.length}
          />
          <span>
            {!health
              ? '检测服务'
              : page === 'go2'
                ? failed.length
                  ? '导航服务离线'
                  : '导航服务就绪'
                : !failed.length
                  ? '服务就绪'
                  : failed.every((v) => v === 'voice' || v === 'recognizer')
                    ? '语音未就绪'
                    : '部分服务离线'}
          </span>
          <ChevronDown size={13} />
        </button>
        <div className="divider" />
        <IconButton label="快捷键与帮助" onClick={help}>
          <Keyboard size={19} />
        </IconButton>
      </div>
    </header>
  )
}
export function Services({
  speaking,
  health,
  close,
  refresh,
  logout,
}: {
  speaking: boolean
  health: Health | null
  close: () => void
  refresh: () => Promise<void>
  logout: () => void
}) {
  const [busy, setBusy] = useState(false)
  const icons = {
    gpu: CircuitBoard,
    sdk: Box,
    nav: Route,
    vision: Sparkles,
    depth: Scan,
    voice: AudioLines,
    recognizer: AudioLines,
  }
  return (
    <Dialog title="服务状态" close={close}>
      <DeviceCheck busy={speaking} />
      <section className="service-list">
        {Object.entries(components).map(([k, name]) => {
          const Icon = icons[k as keyof typeof icons]
          const good = health?.services[k]
          return (
            <div key={k}>
              <Icon size={16} />
              <span>{name}</span>
              <div className="spacer" />
              <small>{health?.details[k] ?? (good ? '已就绪' : '未连接')}</small>
              <Dot color={good ? 'mint' : 'amber'} />
            </div>
          )
        })}
      </section>
      {!!health?.gpus.length && (
        <>
          <div className="section-heading">
            <span>GPU 资源</span>
            <small>利用率 · 显存占用</small>
          </div>
          <div className="gpu-table">
            {health.gpus.map((g) => (
              <div className="gpu" key={g.index} title={g.name}>
                <code>{g.index}</code>
                <span>
                  {g.name.replace('NVIDIA ', '')}
                  {health.sim_gpus.includes(g.index) && <small>仿真</small>}
                </span>
                <code>{g.percent}%</code>
                <div className="track">
                  <i style={{ width: (g.used_mb / g.total_mb) * 100 + '%' }} />
                </div>
                <small>
                  {(g.used_mb / 1024).toFixed(1)} / {Math.round(g.total_mb / 1024)} G
                </small>
              </div>
            ))}
          </div>
        </>
      )}
      <div className="section-heading">
        <span>
          <Database size={14} /> Home10
        </span>
        <small>{health?.protocol}</small>
      </div>
      <code className="release">{health?.release || '—'}</code>
      <div className="dialog-buttons">
        <button className="text-button muted" onClick={logout}>
          <LogOut size={15} />
          退出登录
        </button>
        <div className="spacer" />
        <button
          className="secondary"
          onClick={async () => {
            setBusy(true)
            try {
              await refresh()
            } finally {
              setBusy(false)
            }
          }}
          disabled={busy}
        >
          <RefreshCw className={busy ? 'spin' : ''} size={14} />
          刷新状态
        </button>
      </div>
    </Dialog>
  )
}
export function Help({ close }: { close: () => void }) {
  return (
    <Dialog title="工作台快捷键" close={close}>
      <section className="service-list keys">
        {[
          ['开始导航、暂停或继续', 'Space'],
          ['切换上一个或下一个任务', '←  →'],
          ['打开任务选择器', 'Ctrl K'],
          ['预览出发指令或在途中发送', 'Enter'],
          ['全屏下打开文字输入', '/'],
          ['在输入框内换行', 'Shift Enter'],
          ['关闭当前窗口', 'Esc'],
        ].map(([name, key]) => (
          <div key={name}>
            <span>{name}</span>
            <div className="spacer" />
            <kbd>{key}</kbd>
          </div>
        ))}
      </section>
      <div className="tips">
        <p>
          在交互实验的对话框输入中文，出发前可以先检查指令和阶段。行走时直接按回车插话。文字控制全程可用，无需开启麦克风。
        </p>
        <p>关闭扬声器只会静音，暂停运动请使用暂停键。</p>
        <p>
          已提交的动作会执行到边界。控制端断开超过 12 秒会请求暂停，暂停或空闲达到 75 秒将自动结束该局。
        </p>
        <p>基准评测按原始英文指令运行。真值调试仅用于地图连通性检查。</p>
      </div>
    </Dialog>
  )
}
const modeIcons = { duplex_lab: Gamepad2, home10_eval: FlaskConical, oracle_debug: Grid2X2 }
export function ModeSwitcher({
  mode,
  disabled,
  choose,
}: {
  mode: Mode
  disabled: boolean
  choose: (m: Mode) => void
}) {
  return (
    <div className="modes" role="group" aria-label="实验模式">
      {(Object.keys(modes) as Mode[]).map((id) => {
        const Icon = modeIcons[id]
        return (
          <button
            key={id}
            disabled={disabled && mode !== id}
            aria-pressed={id === mode}
            className={id === mode ? 'selected ' + id : ''}
            onClick={() => choose(id)}
          >
            <Icon size={16} />
            {modes[id]}
          </button>
        )
      })}
    </div>
  )
}
export function ProfileSelect({
  profile,
  disabled,
  change,
  above = false,
}: {
  profile: Profile
  disabled?: boolean
  change: (p: Profile) => void
  above?: boolean
}) {
  return (
    <Select<Profile>
      label="导航策略"
      value={profile}
      disabled={disabled || profile === 'grid'}
      above={above}
      choices={
        profile === 'grid'
          ? [{ id: 'grid', name: '网格诊断', icon: <Grid2X2 size={16} /> }]
          : [
              {
                id: 'duplex',
                name: profiles.duplex,
                detail: '任务监督 · 记忆与主动观察',
                icon: <Sparkles size={16} />,
              },
              {
                id: 'duplex_spatial',
                name: profiles.duplex_spatial,
                detail: 'RGB 路线记忆 · 实验策略',
                icon: <Scan size={16} />,
              },
              {
                id: 'lightnav',
                name: profiles.lightnav,
                detail: '仅使用决策帧',
                icon: <Route size={16} />,
              },
              {
                id: 'lightnav_progress',
                name: profiles.lightnav_progress,
                detail: '将进度帧加入导航历史',
                icon: <Radar size={16} />,
              },
            ]
      }
      onSelect={change}
    />
  )
}
const observers = [
  { id: 'hybrid', name: '混合触发' },
  { id: 'event', name: '仅事件' },
  { id: 'periodic', name: '定期抽样' },
  { id: 'off', name: '关闭主动观察' },
] as const
export function Settings({
  initial,
  save,
  close,
  batch,
  health,
}: {
  initial: Config
  save: (c: Config) => void
  close: () => void
  batch?: number[]
  health: Health | null
}) {
  const [c, setC] = useState(initial)
  const [seed, setSeed] = useState(String(c.seed))
  const valid = /^\d{1,10}$/.test(seed) && Number(seed) < 2 ** 31
  const absent = missing(health, c)
  return (
    <Dialog title={batch ? '批量评测 · ' + batch.length + ' 个任务' : '运行参数'} close={close}>
      <div className="setting-fields">
        <div className="field">
          <label>实验模式</label>
          <span>{modes[c.mode]}</span>
        </div>
        <div className="field">
          <label>导航策略</label>
          <ProfileSelect profile={c.profile} change={(profile) => setC({ ...c, profile })} />
        </div>
        <div className="field">
          <label>单次轨迹上限</label>
          <div className="segment">
            {([0.25, 0.55, 0.9] as const).map((v) => (
              <button key={v} aria-pressed={v === c.arc} onClick={() => setC({ ...c, arc: v })}>
                {v.toFixed(2)} m
              </button>
            ))}
          </div>
        </div>
        <div className="field">
          <label>主动观察</label>
          <Select<Config['observer']>
            label="主动观察方式"
            align="right"
            choices={[...observers]}
            disabled={!c.profile.startsWith('duplex')}
            value={c.observer}
            onSelect={(observer) => setC({ ...c, observer })}
          />
        </div>
        <div className="field">
          <label htmlFor="seed">随机种子</label>
          <input
            id="seed"
            value={seed}
            inputMode="numeric"
            aria-invalid={!valid}
            onChange={(e) => setSeed(e.target.value)}
          />
        </div>
      </div>
      {c.profile === 'duplex_spatial' && (
        <p className="note">
          用第一视角图像估计行走轨迹，可能出现累计误差。选择任务图可以查看估计路线与对应的观测帧。
        </p>
      )}
      {!valid && <p className="note amber">请输入 0 至 2147483647 之间的整数</p>}
      {batch && absent.length > 0 ? (
        <p className="note amber">{absent.join('、')} 未就绪</p>
      ) : (
        <div className="note">
          {c.mode === 'duplex_lab'
            ? '交互实验允许修改原任务，所有控制回执单独归档。'
            : '执行官方评分，运行中禁止干预或暂停。'}{' '}
          参数仅适用于本次新建的运行。
        </div>
      )}
      <div className="dialog-buttons">
        <button className="secondary" onClick={close}>
          取消
        </button>
        <button
          className="primary"
          disabled={!valid || (!!batch && absent.length > 0)}
          onClick={() => save({ ...c, seed: Number(seed) })}
        >
          {batch ? <Play size={15} /> : <Check size={15} />}
          {batch ? '开始评测' : '应用参数'}
        </button>
      </div>
    </Dialog>
  )
}
export function Confirm({
  title,
  description,
  action,
  confirm,
  close,
}: {
  title: string
  description: ReactNode
  action: string
  confirm: () => void
  close: () => void
}) {
  return (
    <Dialog title={title} close={close}>
      <div className="confirm-copy">{description}</div>
      <div className="dialog-buttons">
        <button className="secondary" onClick={close}>
          返回
        </button>
        <button className="danger" onClick={confirm}>
          {action}
        </button>
      </div>
    </Dialog>
  )
}
export function Login({
  login,
  busy,
  error,
}: {
  login: (key: string) => void
  busy: boolean
  error: string
}) {
  const [key, setKey] = useState('')
  return (
    <div className="sign-in">
      <section className="card">
        <Brand />
        <div className="login-icon">
          <LockKeyhole size={24} />
        </div>
        <h1>连接导航工作台</h1>
        <p>在 GPU 主机的项目目录运行下方命令，打开输出的专属链接，或在此粘贴密钥。</p>
        <code>bash scripts/console.sh url</code>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            login(key.trim().split('#key=').at(-1)!.split('&')[0])
            setKey('')
          }}
        >
          <input
            type="password"
            aria-label="访问密钥"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder="访问密钥"
            autoComplete="current-password"
            maxLength={256}
            required
          />
          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="primary" disabled={!key.trim() || busy}>
            {busy ? <Spinner /> : <ShieldCheck size={16} />}进入工作台
          </button>
        </form>
      </section>
    </div>
  )
}
