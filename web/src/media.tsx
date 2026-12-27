import { useEffect, useRef, useState } from 'react'
import type { RefObject } from 'react'
import {
  Aperture,
  BetweenHorizontalStart,
  CircleDot,
  Crosshair,
  Expand,
  ImageOff,
  Layers,
  Maximize2,
  Minimize2,
  Navigation2,
  Radio,
  ScanLine,
  Video,
  WifiOff,
} from 'lucide-react'
import type { Channel } from './api'
import { api, fileUrl, preview, wsUrl } from './api'
import type { Artifact, Command, Episode, Grid, Notify, Prediction } from './model'
import { describe, duration, ongoing, reason } from './model'
import { Dot, IconButton, Spinner } from './ui'
import { FocusControls } from './focusControls'
import type { FocusProps } from './focusControls'

function Live({ run, n, report }: { run: string; n: number; report: (s: string) => void }) {
  const video = useRef<HTMLVideoElement>(null)
  const img = useRef<HTMLImageElement>(null)
  const [ready, setReady] = useState(false)
  useEffect(() => {
    let disposed = false,
      websocket: WebSocket | null = null,
      rtc: RTCPeerConnection | null = null
    let object = '',
      timer = 0,
      resume = 0,
      hasVideo = false
    const fallback = () => {
      if (disposed || websocket) return
      const ws = (websocket = new WebSocket(wsUrl(`/runs/${run}/frames?episode=${n}`)))
      clearTimeout(timer)
      rtc?.close()
      rtc = null
      ws.onmessage = (event) => {
        if (disposed || !img.current) return
        const old = object
        object = URL.createObjectURL(event.data)
        img.current.src = object
        setReady(false)
        report('JPEG')
        if (old) URL.revokeObjectURL(old)
      }
      ws.onclose = () => {
        websocket = null
        if (!disposed) {
          report('重连中')
          resume = window.setTimeout(fallback, 1200)
        }
      }
    }
    async function offer() {
      if (!window.RTCPeerConnection) {
        fallback()
        return
      }
      const pc = (rtc = new RTCPeerConnection({ iceServers: [] }))
      const v = video.current!
      try {
        pc.addTransceiver('video', { direction: 'recvonly' })
        pc.ontrack = (e) => {
          if (disposed || websocket) return
          v.srcObject = e.streams[0] || new MediaStream([e.track])
          void v.play().catch(fallback)
        }
        v.onplaying = () => {
          if (!disposed && !websocket) {
            hasVideo = true
            setReady(true)
            report('WebRTC')
            clearTimeout(timer)
          }
        }
        pc.onconnectionstatechange = () => {
          if (['failed', 'disconnected'].includes(pc.connectionState)) fallback()
        }
        timer = window.setTimeout(() => {
          if (!hasVideo) fallback()
        }, 4000)
        await pc.setLocalDescription(await pc.createOffer())
        if (pc.iceGatheringState !== 'complete')
          await new Promise<void>((resolve) => {
            const t = setTimeout(resolve, 700)
            pc.onicegatheringstatechange = () => {
              if (pc.iceGatheringState === 'complete') {
                clearTimeout(t)
                resolve()
              }
            }
          })
        if (disposed || websocket || !pc.localDescription) return
        const answer = await api<RTCSessionDescriptionInit>('/runs/' + run + '/media', {
          type: 'offer',
          sdp: pc.localDescription.sdp,
          number: n,
        })
        await pc.setRemoteDescription(answer)
      } catch {
        fallback()
      }
    }
    report('连接中')
    void offer()
    return () => {
      disposed = true
      clearTimeout(timer)
      clearTimeout(resume)
      rtc?.close()
      websocket?.close()
      if (object) URL.revokeObjectURL(object)
    }
  }, [run, n, report])
  return (
    <>
      <img
        className={'feed ' + (ready ? 'hidden' : '')}
        alt="最近的 SDK 画面"
        ref={img}
        src={`/v1/runs/${run}/frame?episode=${n}`}
      />
      <video className={'feed ' + (!ready ? 'hidden' : '')} autoPlay muted playsInline ref={video} />
    </>
  )
}

function Radar({ p }: { p: Prediction | null }) {
  const points = p?.points || []
  const range = Math.max(1, ...points.map(([x, y]) => Math.hypot(x, y)))
  const xy = points.map(([x, y]) => [68 - (y * 49) / range, 70 - (x * 49) / range])
  const end = xy.at(-1)
  return (
    <div className="radar" title="机器人局部坐标，前方向上。仅显示模型预测，不能推断真实位置">
      <div className="radar-head">
        <span>
          <Navigation2 size={12} />
          局部预测
        </span>
        <small>{p ? range.toFixed(1) + ' m' : '—'}</small>
      </div>
      <svg width="136" height="106" viewBox="0 0 136 116" role="img" aria-label="机器人局部预测轨迹">
        <defs>
          <linearGradient id="cone" x1=".5" x2=".5" y1="1" y2="0">
            <stop stopColor="var(--mint)" stopOpacity=".32" />
            <stop offset="1" stopColor="var(--mint)" stopOpacity=".02" />
          </linearGradient>
        </defs>
        <g stroke="#bcd6dc" strokeOpacity=".23" fill="none" strokeWidth=".85">
          {[20, 37, 54].map((r) => (
            <circle key={r} cx="68" cy="70" r={r} />
          ))}
          <path d="M68 11V113M10 70H126M27 29L108 111M108 29L27 111" strokeDasharray="3 4" />
        </g>
        <path d="M68 70L24 39Q68-8 112 39Z" fill="url(#cone)" />
        <text x="68" y="11" fill="#aec4ca" textAnchor="middle" fontSize="10">
          前
        </text>
        {p && !p.stop && end && (
          <>
            <polyline
              points={[[68, 70], ...xy].map((pair) => pair.join(',')).join(' ')}
              fill="none"
              strokeWidth="2.3"
              stroke="var(--mint)"
              strokeLinecap="round"
            />
            <circle cx={end[0]} cy={end[1]} r="3.2" fill="white" stroke="var(--mint)" />
          </>
        )}
        <path d="M68 62L75 78 68 75 61 78Z" fill="var(--mint)" />
      </svg>
      {!p && <small className="radar-caption">等待决策帧</small>}
      {p?.stop && <small className="radar-caption">模型建议停止</small>}
    </div>
  )
}
function GridView({
  run,
  g,
  submit,
  control,
}: {
  run: string
  g: Grid
  submit: (c: Command) => void
  control: boolean
}) {
  const flip = (p: number[]) => [p[0] + 0.5, g.height - p[1] - 0.5]
  const line = (p: number[][]) => p.map((v) => flip(v).join(',')).join(' ')
  return (
    <div className="grid-view">
      <svg
        className={control ? 'clickable' : ''}
        viewBox={`0 0 ${g.width} ${g.height}`}
        role="img"
        aria-label="真值占据图"
        onClick={(e) => {
          if (!control) return
          const node = e.currentTarget
          const m = node.getScreenCTM()
          if (!m) return
          const v = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse())
          submit({ kind: 'point', point: [Math.floor(v.x), g.height - 1 - Math.floor(v.y)] })
        }}
      >
        <image href={`/v1/runs/${run}/grid`} width={g.width} height={g.height} />
        {g.remaining.map((seg, i) => (
          <polyline
            key={i}
            points={line(seg.points)}
            fill="none"
            stroke={seg.stage === 0 ? '#ffa761' : '#ad9dff'}
            strokeDasharray="3 2"
            strokeWidth={1.7}
          />
        ))}
        <polyline
          points={line(g.points)}
          fill="none"
          stroke="var(--mint)"
          strokeWidth={1.9}
          strokeLinejoin="round"
        />
        <circle cx={flip(g.start)[0]} cy={flip(g.start)[1]} r="2.6" fill="#fff" />
        <circle
          cx={flip(g.current)[0]}
          cy={flip(g.current)[1]}
          r="3.8"
          stroke="white"
          strokeWidth="1"
          fill="#04cda9"
        />
      </svg>
      <span>
        真值辅助 · {g.step_m} m / 格 {control ? ' · 点击可通行区域插入途经点' : ''}
      </span>
    </div>
  )
}

type CameraProps = {
  focus?: FocusProps
  episode: Episode
  channel: Channel
  files: Artifact[]
  debug: boolean
  notify: Notify
  playback: RefObject<HTMLVideoElement | null>
  setTime: (t: number) => void
  playTime: number
  starting: boolean
}
export function Camera({
  focus,
  episode,
  channel,
  debug,
  files,
  notify,
  playback,
  setTime,
  playTime,
  starting,
}: CameraProps) {
  const { snap, status, events, control, submit } = channel
  const scene = useRef<HTMLDivElement>(null)
  const [track, setTrack] = useState(true)
  const [full, setFull] = useState(false)
  const [transport, setTransport] = useState('连接中')
  const [failed, setFailed] = useState(false)
  const [third, setThird] = useState(false)
  const [age, setAge] = useState(0)
  const [elapsedWait, setElapsedWait] = useState(0)
  const active = ongoing(snap?.run)
  const state = snap?.state,
    run = snap?.run.run_id
  const loading = starting || (!snap && status === 'connecting') || (active && !state && !snap?.summary)
  const live = !!(run && snap?.frame_ms && active && !snap.summary && !debug && status !== 'closed')
  const hold = ['HELD', 'IDLE'].includes(state?.state || '')
  const actionText = hold
    ? state?.state === 'IDLE'
      ? '等待新任务'
      : '已暂停'
    : state?.in_flight
      ? '已提交 · ' + describe(state?.last_action)
      : state?.last_action
        ? '上次动作 · ' + describe(state.last_action)
        : '等待决策'
  useEffect(() => {
    if (!loading) return
    const start = Date.now()
    const timer = setInterval(() => setElapsedWait(Math.floor((Date.now() - start) / 1000)), 1000)
    return () => {
      clearInterval(timer)
      setElapsedWait(0)
    }
  }, [loading])
  const clip = files.find((f) => f.name === (third ? 'third_person.mp4' : 'playback.mp4'))
  const replay = !!run && !!clip && !live && !failed
  const last = replay
    ? events.findLast(
        (e) =>
          e.kind === 'nav.prediction' &&
          !e.payload.stale &&
          e.sim_time_s != null &&
          e.sim_time_s <= playTime,
      )
    : null
  const prediction = replay ? ((last?.payload as unknown as Prediction) ?? null) : state?.prediction || null
  const elapsed = replay ? duration(playTime) : duration(state?.sim_time_s)
  const missing = episode.preview === 'missing'
  const still = !live && !replay && !snap?.frame_ms && !state?.grid
  const showGrid = debug && !!state?.grid && !!run
  const stale = status === 'offline' || (live && age > 5 && state?.state === 'RUNNING')
  useEffect(() => {
    if (!snap?.frame_ms) return
    const offset = snap.server_time_ms - Date.now()
    function update() {
      setAge(Math.max(0, (Date.now() + offset - snap!.frame_ms!) / 1000))
    }
    update()
    const t = setInterval(update, 1000)
    return () => clearInterval(t)
  }, [snap?.frame_ms, snap?.server_time_ms])
  useEffect(() => {
    setFailed(false)
    setThird(false)
    setTime(0)
  }, [run, episode.number, snap?.attempt, setTime])
  useEffect(() => {
    function changed() {
      setFull(document.fullscreenElement === scene.current)
    }
    document.addEventListener('fullscreenchange', changed)
    return () => document.removeEventListener('fullscreenchange', changed)
  }, [])
  const toggle = async () => {
    const node = scene.current
    if (!node) return
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else {
        node.dataset.entering = 'true'
        await node.requestFullscreen()
      }
      setFull(document.fullscreenElement === node)
    } catch {
      notify('当前设备不支持全屏', 'warn')
    } finally {
      delete node.dataset.entering
    }
  }
  const mediaName = showGrid
    ? '真值占据图'
    : replay
      ? third
        ? '第三视角回放'
        : '第一视角回放'
      : live
        ? hold
          ? '暂停画面'
          : stale
            ? '画面延迟'
            : snap?.run.profile === 'lightnav' && snap.run.mode === 'home10_eval'
              ? '决策帧'
              : '实时画面'
        : snap?.frame_ms
          ? '末次观测'
          : missing
            ? '暂无预览'
            : episode.preview === 'sdk'
              ? '仿真首帧'
              : episode.preview === 'matched'
                ? '起点预览'
                : '历史预览'
  const frameStatus = !active && snap ? reason(snap.summary?.reason || snap.run.reason) : '等待执行器'
  return (
    <div ref={scene} className={`camera ${replay ? 'playing' : ''} ${showGrid ? 'mapping' : ''}`}>
      {showGrid ? (
        <GridView run={run!} g={state!.grid!} submit={submit} control={control && active} />
      ) : replay ? (
        <video
          controls
          playsInline
          preload="metadata"
          className="feed"
          ref={playback}
          src={fileUrl(run!, clip!.path)}
          onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
          onError={() => {
            setFailed(true)
            notify('该浏览器不能播放录像，可下载原文件', 'warn')
          }}
        />
      ) : live ? (
        <Live run={run!} n={episode.number} report={setTransport} />
      ) : snap?.frame_ms ? (
        <img
          className="feed"
          src={`/v1/runs/${run}/frame?episode=${episode.number}&attempt=${snap.attempt}`}
          alt="末次观测"
        />
      ) : missing ? (
        <div className="missing">
          <ImageOff size={32} />
          数据集未提供此起点的静态图
        </div>
      ) : (
        <img className="feed preview" alt={episode.scene + ' 起始画面'} src={preview(episode.number)} />
      )}
      {!showGrid && <div className="shade" />}
      <div className="hud-top">
        <div className="media-badge">
          <Dot
            color={
              showGrid || hold
                ? 'amber'
                : live && !stale
                  ? 'mint'
                  : (still && episode.preview === 'historical') || stale
                    ? 'amber'
                    : 'white'
            }
            pulse={live && !stale && !hold}
          />
          {mediaName}
        </div>
        {!showGrid && !replay && (
          <div className="media-badge glass">
            {live ? <Radio size={14} /> : <Aperture size={14} />}
            {live ? transport : 'RGB'}
          </div>
        )}
        <div className="spacer" />
        {replay && files.some((f) => f.name === 'third_person.mp4') && (
          <IconButton label="切换录像视角" onClick={() => setThird((v) => !v)}>
            <Video size={16} />
          </IconButton>
        )}
        {!showGrid && !third && (
          <IconButton
            label={track ? '隐藏局部轨迹' : '显示局部轨迹'}
            className={track ? 'selected' : ''}
            onClick={() => setTrack(!track)}
          >
            <Layers size={17} />
          </IconButton>
        )}
        <IconButton label={full ? '退出全屏' : '全屏查看'} onClick={toggle}>
          {full ? <Minimize2 size={17} /> : <Maximize2 size={17} />}
        </IconButton>
      </div>
      {!loading && !showGrid && !replay && (
        <div className="sight" aria-hidden="true">
          <i />
          <i />
          <i />
          <i />
          <Crosshair size={17} strokeWidth={1.4} />
        </div>
      )}
      {loading && (
        <div className="waiting">
          <div>
            <Spinner />
            <strong>{!snap ? '正在建立会话' : debug ? '正在计算栅格路径' : '正在加载仿真场景'}</strong>
            <span>{debug ? '仅用于连通性诊断' : '等待首帧 · 已等待 ' + elapsedWait + ' 秒'}</span>
          </div>
        </div>
      )}
      {!loading && !replay && !showGrid && (
        <div className="hud-bottom">
          <div>
            {stale ? (
              <b className="stale">
                <WifiOff size={15} />{' '}
                {status === 'offline' ? '控制通道重连中' : '距上帧 ' + Math.floor(age) + ' 秒'}
              </b>
            ) : null}
            <div className="feed-label">
              <ScanLine size={17} />
              {still ? '第一视角' : active ? actionText : '最后画面'}
            </div>
            <span className="feed-subtitle">
              {still
                ? episode.preview === 'historical'
                  ? '历史拍摄位姿与当前起点不同'
                  : debug
                    ? '预览图 · 启动后显示占据图'
                    : episode.preview === 'sdk'
                      ? 'G1+  /  STEP 0'
                      : 'G1+  /  HEAD CAM'
                : active
                  ? `STEP ${state?.step_id}   /   SIM ${elapsed}`
                  : frameStatus}
            </span>
          </div>
          {track && !debug && <Radar p={prediction} />}
        </div>
      )}
      {focus && live && <FocusControls {...focus} channel={channel} full={full} />}
      {replay && track && !third && (
        <div className="replay-overlay">
          <Radar p={prediction} />
        </div>
      )}
    </div>
  )
}
export function Metrics({
  channel,
  playTime,
  replay,
}: {
  channel: Channel
  playTime: number
  replay: boolean
}) {
  const s = channel.snap?.state
  const last = replay
    ? channel.events.findLast(
        (e) =>
          e.kind === 'nav.prediction' &&
          !e.payload.stale &&
          e.sim_time_s != null &&
          e.sim_time_s <= playTime,
      )
    : null
  const lag = replay ? last?.payload.latency_ms : s?.prediction?.latency_ms
  const g = s?.grid
  return (
    <div className="metrics">
      <div>
        <CircleDot size={15} />
        <span>{g ? '栅格步数' : '当前帧'}</span>
        <strong>{replay ? Math.round(playTime * 10) * 5 : (s?.step_id ?? '—')}</strong>
      </div>
      <div>
        <BetweenHorizontalStart size={15} />
        <span>{g ? '抵达区域' : '决策帧'}</span>
        <strong>
          {replay ? (last?.step_id ?? '—') : (g?.completed.length ?? s?.decision_step ?? '—')}
        </strong>
      </div>
      <div>
        <Expand size={15} />
        <span>{g ? '路径长度' : '仿真时间'}</span>
        <strong>
          {g
            ? ((g.points.length - 1) * g.step_m).toFixed(1) + ' m'
            : duration(replay ? playTime : s?.sim_time_s)}
        </strong>
      </div>
      <div>
        <Navigation2 size={15} />
        <span>{g ? '分辨率' : '导航延迟'}</span>
        <strong>{g ? g.step_m + ' m' : typeof lag === 'number' ? Math.round(lag) + ' ms' : '—'}</strong>
      </div>
    </div>
  )
}
