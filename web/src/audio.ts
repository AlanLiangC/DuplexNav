import { useCallback, useEffect, useRef, useState } from 'react'
import type { Notify } from './model'
import { tab, wsUrl } from './api'

export const captureMic = () =>
  navigator.mediaDevices.getUserMedia({
    video: false,
    audio: { channelCount: 1, noiseSuppression: true, echoCancellation: true, autoGainControl: true },
  })

export function captureProblem(error: unknown) {
  switch ((error as Error)?.name) {
    case 'NotAllowedError':
      return '麦克风权限未开启，可在地址栏授权'
    case 'NotFoundError':
      return '没有找到麦克风，请连接输入设备'
    case 'NotReadableError':
      return '无法读取麦克风，请检查是否被其他应用独占'
    default:
      return '无法连接麦克风，请检查输入设备和浏览器音频支持'
  }
}

class SoundQueue {
  nodes = new Set<AudioBufferSourceNode>()
  until = 0
  began = 0
  revision = 0
  turn = 0
  scheduled = false
  muted = false
  cancelled = false
  socket: WebSocket
  ctx: AudioContext
  constructor(ctx: AudioContext, socket: WebSocket) {
    this.ctx = ctx
    this.socket = socket
  }
  play(raw: ArrayBuffer) {
    if (this.muted || this.cancelled) return
    const ctx = this.ctx
    const samples = new Int16Array(raw)
    const buffer = ctx.createBuffer(1, samples.length, 48000)
    const y = buffer.getChannelData(0)
    for (let i = 0; i < y.length; i++) y[i] = samples[i] / 32768
    const node = ctx.createBufferSource()
    node.buffer = buffer
    node.connect(ctx.destination)
    node.onended = () => {
      this.nodes.delete(node)
      node.disconnect()
    }
    this.nodes.add(node)
    this.scheduled = true
    const start = Math.max(ctx.currentTime + 0.018, this.until)
    if (!this.began || this.until < ctx.currentTime) this.began = start
    node.start(start)
    this.until = start + buffer.duration
  }
  send(msg: object) {
    if (this.socket.readyState === 1) this.socket.send(JSON.stringify(msg))
  }
  drained(id: string) {
    const remaining = Math.max(0, this.until - this.ctx.currentTime) * 1000
    const revision = this.revision,
      end = this.until
    const heard = this.scheduled && !this.muted && !this.cancelled && end > 0
    this.scheduled = false
    setTimeout(() => {
      this.send({
        type: 'playback.drained',
        id,
        heard:
          heard &&
          this.ctx.state === 'running' &&
          this.ctx.currentTime >= end &&
          revision === this.revision &&
          !this.cancelled &&
          !this.muted,
      })
      if (end === this.until && this.ctx.currentTime >= end) this.began = 0
    }, remaining + 25)
  }
  finish(done: () => void) {
    const turn = this.turn
    const remaining = Math.max(0, this.until - this.ctx.currentTime) * 1000
    setTimeout(() => {
      if (turn === this.turn) done()
    }, remaining + 40)
  }
  flush() {
    const dropped_ms = Math.max(0, Math.round((this.until - this.ctx.currentTime) * 1000))
    const played_ms = this.began
      ? Math.max(0, Math.round((Math.min(this.ctx.currentTime, this.until) - this.began) * 1000))
      : 0
    this.revision++
    this.turn++
    this.scheduled = false
    this.began = 0
    this.cancelled = true
    for (const node of this.nodes) {
      node.stop()
      node.disconnect()
    }
    this.nodes.clear()
    this.until = 0
    if (dropped_ms) this.send({ type: 'playback.flushed', dropped_ms, played_ms })
  }
}
type VoicePhase = 'off' | 'connecting' | 'listening' | 'speaking'
type Session = {
  ctx: AudioContext
  stream?: MediaStream
  link?: WebSocket
  queue?: SoundQueue
  worklet?: AudioWorkletNode
}
export function useSpeech(runId: string | undefined, enabled: boolean, notify: Notify) {
  const [phase, setPhase] = useState<VoicePhase>('off')
  const [partial, setPartial] = useState('')
  const [spoken, setSpoken] = useState('')
  const [muted, setMuted] = useState(false)
  const [meter, setMeter] = useState(0)
  const [lag, setLag] = useState(0)
  const session = useRef<Session | null>(null)
  const muteRef = useRef(false)
  const stop = useCallback(() => {
    const s = session.current
    session.current = null
    s?.queue?.flush()
    s?.stream?.getTracks().forEach((t) => t.stop())
    s?.worklet?.disconnect()
    if (s?.link?.readyState === 1) s.link.send(JSON.stringify({ type: 'session.end' }))
    s?.link?.close()
    void s?.ctx.close()
    setPhase('off')
    setPartial('')
    setSpoken('')
    setMeter(0)
    setLag(0)
  }, [])
  useEffect(() => {
    if (!enabled) stop()
    return stop
  }, [enabled, runId, stop])

  const start = async () => {
    if (session.current) {
      stop()
      return
    }
    if (!runId || !enabled) {
      notify('请先启动交互实验并取得控制权', 'warn')
      return
    }
    if (!navigator.mediaDevices?.getUserMedia || !isSecureContext) {
      notify('麦克风需要 HTTPS 或本机端口转发', 'warn')
      return
    }
    let s: Session
    try {
      s = { ctx: new AudioContext({ latencyHint: 'interactive' }) }
    } catch (err) {
      notify(captureProblem(err), 'warn')
      return
    }
    setPhase('connecting')
    session.current = s
    try {
      await s.ctx.resume()
      if (session.current !== s) return
      const stream = await captureMic()
      if (session.current !== s) {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      s.stream = stream
      await s.ctx.audioWorklet.addModule('/mic.js')
      if (session.current !== s) return
      const input = s.ctx.createMediaStreamSource(stream)
      const worker = (s.worklet = new AudioWorkletNode(s.ctx, 'duplex-input', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
      }))
      const silent = s.ctx.createGain()
      silent.gain.value = 0
      const socket = (s.link = new WebSocket(wsUrl('/runs/' + runId + '/audio')))
      socket.binaryType = 'arraybuffer'
      const queue = (s.queue = new SoundQueue(s.ctx, socket))
      queue.muted = muteRef.current
      let packets = 0,
        skipped = 0,
        ready = false
      socket.onopen = () => socket.send(JSON.stringify({ type: 'hello', tab }))
      socket.onmessage = (e) => {
        if (session.current !== s) return
        if (e.data instanceof ArrayBuffer) {
          queue.play(e.data)
          return
        }
        const m = JSON.parse(e.data)
        switch (m.type) {
          case 'session.ready':
            ready = true
            input.connect(worker)
            worker.connect(silent)
            silent.connect(s.ctx.destination)
            setPhase('listening')
            notify('麦克风已开启，可以边走边说', 'ok')
            break
          case 'speech.begin':
            setPartial('')
            break
          case 'speech.rejected':
            setPartial('')
            notify(m.reason === 'too_long' ? '这句话太长，请拆成短句重试' : '没有听清，请重说一遍', 'warn')
            break
          case 'speech.ignored':
            setPartial('')
            notify(
              m.reason === 'possible_echo'
                ? '检测到可能的回声，未发送指令'
                : m.reason === 'duplicate_caption'
                  ? '已忽略重复转写'
                  : '没有可识别的指令',
            )
            break
          case 'user.text':
            setPartial((v) => (m.final ? '' : (v + m.delta).slice(-200)))
            break
          case 'reply.started':
            queue.turn++
            queue.cancelled = queue.muted
            queue.scheduled = false
            setSpoken('')
            setPhase(queue.muted ? 'listening' : 'speaking')
            break
          case 'reply.text':
            if (!queue.cancelled) setSpoken((v) => (v + (m.delta || '')).slice(-180))
            break
          case 'audio.end':
            queue.drained(m.id)
            break
          case 'yield':
            queue.flush()
            setSpoken('')
            setPhase('listening')
            break
          case 'reply.done':
            queue.finish(() => {
              if (session.current === s) {
                setSpoken('')
                setPhase('listening')
              }
            })
            break
          case 'stats':
            setLag(Math.round(m.input_lag_ms ?? 0))
            break
          case 'session.continued':
            notify('语音会话已续接')
            break
          case 'error':
            notify(m.message, 'warn')
            stop()
            break
        }
      }
      worker.port.onmessage = ({ data }) => {
        if (!ready || session.current !== s || socket.readyState !== 1) return
        setMeter(Math.min(1, data.level * 8))
        if (socket.bufferedAmount > 64000) {
          skipped++
          queue.send({ type: 'mic.stats', skipped })
          stop()
          notify('输入网络积压，已关闭麦克风以避免断句错误', 'warn')
          return
        }
        socket.send(data.buffer)
        if (++packets % 50 === 0) queue.send({ type: 'mic.stats', skipped })
      }
      socket.onclose = () => {
        if (session.current === s) {
          stop()
          notify('语音已断开，文字控制仍可用', 'warn')
        }
      }
      stream.getAudioTracks()[0].onended = () => {
        if (session.current === s) {
          stop()
          notify('麦克风已断开，仍可发送文字指令', 'warn')
        }
      }
    } catch (err) {
      if (session.current !== s) return
      stop()
      notify(captureProblem(err), 'warn')
    }
  }
  const toggleSound = () => {
    const next = !muteRef.current
    const q = session.current?.queue
    if (q) {
      q.muted = next
      // Unmute at the next confirmed response. A truncated suffix is not a
      // complete receipt, even though the browser played its final sample.
      if (next) {
        q.flush()
        setSpoken('')
        setPhase((v) => (v === 'speaking' ? 'listening' : v))
      }
    }
    setMuted(next)
    muteRef.current = next
    notify(next ? '已停止语音播放，机器人运动不受影响' : '已开启语音播放')
  }
  return { phase, muted, meter, lag, partial, spoken, start, stop, toggleSound }
}
export type Speech = ReturnType<typeof useSpeech>
