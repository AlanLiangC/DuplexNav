import { useEffect, useRef, useState } from 'react'
import { ArrowUpRight, Pause, Play, RotateCcw, RotateCw } from 'lucide-react'
import { api, fileUrl } from './api'
import type { Target } from './api'
import { duration, pad, profiles, reason } from './model'
import type { Artifact, Run } from './model'
import type { Pair } from './history'
import { Dialog, IconButton, Spinner } from './ui'

type Props = { runs: [Run, Run]; pair: Pair; close: () => void; open: (target: Target) => void }
type Slot = { src?: string; length: number; error?: string; waiting: boolean }
const empty: Slot = { length: 0, waiting: true }

export function PairPlayer({ runs, pair, close, open }: Props) {
  const [a, b] = runs.map((r) => r.run_id)
  const [slots, setSlots] = useState<Slot[]>([empty, empty])
  const [at, setAt] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState(1)
  const [problem, setProblem] = useState('')
  const [generation, retry] = useState(0)
  const videos = useRef<Array<HTMLVideoElement | null>>([])
  const update = (i: number, patch: Partial<Slot>) =>
    setSlots((old) => old.map((s, k) => (i === k ? { ...s, ...patch } : s)))
  useEffect(() => {
    let left = false
    ;[a, b].forEach((id, i) => {
      api<{ files: Artifact[] }>(`/runs/${id}/artifacts?episode=${pair.n}`)
        .then((info) => {
          if (left) return
          const f = info.files.find((x) => x.name === 'playback.mp4')
          update(i, f ? { src: fileUrl(id, f.path) } : { error: '此局没有归档视频' })
        })
        .catch(() => {
          if (!left) update(i, { error: '无法读取录像清单' })
        })
    })
    return () => {
      left = true
    }
  }, [a, b, pair.n, generation])
  const length = Math.max(...slots.map((s) => s.length))
  const lead = slots[1].length > slots[0].length ? 1 : 0
  const ready = slots.every((s) => s.length > 0 && !s.error)
  const pastShorter = ready && at >= slots[1 - lead].length
  const waiting = slots.some((s) => s.waiting && !s.error && (!s.length || at < s.length - 0.04))
  const failed = slots.some((s) => !!s.error)
  const time = useRef(0)
  const end = (next: number) => {
    time.current = next
    setAt(next)
  }
  const jump = (seconds: number) => {
    const next = Math.max(0, Math.min(seconds, length))
    videos.current.forEach((v) => {
      if (v && Number.isFinite(v.duration)) v.currentTime = Math.min(next, v.duration)
    })
    end(next)
  }
  const toggle = () => {
    setProblem('')
    if (!playing && at >= length - 0.04) jump(0)
    setPlaying((v) => !v)
  }
  // A shared media clock keeps the videos aligned in seconds. Do not
  // stretch the shorter episode or let it restart when its peer catches up.
  useEffect(() => {
    const items = videos.current.slice()
    if (!ready || !playing || waiting) {
      items.forEach((v) => v?.pause())
      return
    }
    let disposed = false
    const active = items.filter((v): v is HTMLVideoElement => !!v && v.duration > time.current + 0.02)
    for (const v of active) v.playbackRate = speed
    Promise.all(active.map((v) => v.play())).catch((e) => {
      if (disposed || e?.name === 'AbortError') return
      setPlaying(false)
      setProblem('浏览器未能播放录像，请重新播放或打开单局。')
    })
    const clock = items[lead],
      follower = items[1 - lead]
    const id = window.setInterval(() => {
      if (!clock || clock.seeking || clock.readyState < 2) return
      const now = clock.currentTime
      end(now)
      if (clock.ended) {
        setPlaying(false)
        return
      }
      if (!follower || follower.seeking) return
      if (now >= follower.duration) {
        if (!follower.ended) {
          follower.pause()
          follower.currentTime = follower.duration
        }
      } else if (Math.abs(follower.currentTime - now) > 0.23) {
        follower.currentTime = now
      }
    }, 100)
    return () => {
      disposed = true
      clearInterval(id)
      items.forEach((v) => v?.pause())
    }
  }, [ready, playing, waiting, lead, speed, generation, pastShorter])
  const reset = () => {
    setPlaying(false)
    end(0)
    setSlots([empty, empty])
    setProblem('')
    retry((v) => v + 1)
  }
  return (
    <Dialog wide title={'并排回放 · #' + pad(pair.n) + ' / ' + pair.episode.scene} close={close}>
      <p className="paired-instruction">{pair.episode.instruction_zh || pair.episode.instruction}</p>
      <div className="video-pair">
        {slots.map((slot, i) => {
          const row = i ? pair.b : pair.a
          const label = i ? 'B' : 'A'
          return (
            <article key={i}>
              <header>
                <b>{label}</b>
                <strong title={runs[i].run_id}>{profiles[runs[i].profile]}</strong>
                <button
                  className="text-button"
                  onClick={() => {
                    close()
                    open({ id: runs[i].run_id, n: pair.n })
                  }}
                >
                  单局 <ArrowUpRight size={13} />
                </button>
              </header>
              <div className="pair-film">
                {slot.src && !slot.error && (
                  <video
                    key={generation}
                    ref={(v) => {
                      videos.current[i] = v
                    }}
                    src={slot.src}
                    muted
                    playsInline
                    preload="auto"
                    aria-label={'运行 ' + label + ' 的录像'}
                    onLoadedMetadata={(e) => update(i, { length: e.currentTarget.duration })}
                    onCanPlay={() => update(i, { waiting: false })}
                    onWaiting={() => update(i, { waiting: true })}
                    onError={() => update(i, { error: '录像无法解码或读取失败' })}
                    onEnded={() => {
                      if (lead === i) {
                        end(length)
                        setPlaying(false)
                      }
                    }}
                  />
                )}
                {slot.error ? (
                  <p className="video-warning">{slot.error}</p>
                ) : slot.length > 0 && at >= slot.length - 0.04 ? (
                  <span>已结束</span>
                ) : slot.waiting ? (
                  <span>
                    <Spinner />
                    正在缓冲
                  </span>
                ) : null}
              </div>
              <footer>
                <b className={row.success ? 'earned' : 'lost'}>
                  {row.earned} / {row.possible}
                </b>
                <span title={reason(row.reason)}>{row.success ? '完整成功' : reason(row.reason)}</span>
                <code>{slot.length > 0 ? duration(slot.length) : '—'}</code>
              </footer>
            </article>
          )
        })}
      </div>
      <div className="paired-controls">
        <IconButton label="后退五秒" disabled={!ready} onClick={() => jump(at - 5)}>
          <RotateCcw size={16} />
        </IconButton>
        <IconButton
          label={playing ? '同步暂停' : '同步播放'}
          className="dual-play"
          disabled={!ready}
          onClick={toggle}
        >
          {playing ? <Pause size={18} /> : <Play size={18} />}
        </IconButton>
        <IconButton label="前进五秒" disabled={!ready} onClick={() => jump(at + 5)}>
          <RotateCw size={16} />
        </IconButton>
        <input
          type="range"
          aria-label="同步播放进度"
          disabled={!ready}
          min={0}
          step=".05"
          max={length || 1}
          value={at}
          onChange={(e) => jump(Number(e.target.value))}
        />
        <code>
          {duration(at)} / {duration(length)}
        </code>
        <button
          className="secondary"
          aria-label="切换播放速度"
          onClick={() => setSpeed((v) => (v === 1 ? 2 : v === 2 ? 0.5 : 1))}
        >
          {speed}×
        </button>
      </div>
      <div className="paired-caption" role="status">
        {failed || problem ? (
          <>
            {problem || '暂时无法同步播放，可打开单局检查产物。'}
            <button onClick={reset} className="text-button">
              重试
            </button>
          </>
        ) : waiting ? (
          '等待两段录像就绪…'
        ) : (
          '按录像秒数对齐，较短的一侧会停在最后一帧。'
        )}
      </div>
    </Dialog>
  )
}
