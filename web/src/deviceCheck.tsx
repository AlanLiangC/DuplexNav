import { useCallback, useEffect, useRef, useState } from 'react'
import { AudioLines, Check, Headphones, Mic, Square, TriangleAlert } from 'lucide-react'
import { captureMic, captureProblem } from './audio'

type Test = {
  ctx: AudioContext
  timer: number
  stream?: MediaStream
  input?: AudioWorkletNode
  source?: AudioBufferSourceNode
}
type Phase = 'idle' | 'prompt' | 'record' | 'play' | 'error' | 'done'
const count = 38 // 3.04 seconds from the same input processor used in live calls.

export function DeviceCheck({ busy }: { busy: boolean }) {
  const [phase, setPhase] = useState<Phase>('idle')
  const [message, setMessage] = useState('')
  const [samples, setSamples] = useState<number[]>([])
  const [cursor, setCursor] = useState(0)
  const pending = useRef<Test | null>(null)
  const active = phase === 'record' || phase === 'play' || phase === 'prompt'

  const release = useCallback(() => {
    const item = pending.current
    if (!item) return
    pending.current = null
    clearTimeout(item.timer)
    item.input?.disconnect()
    item.input?.port.close()
    item.stream?.getTracks().forEach((track) => track.stop())
    item.source?.disconnect()
    void item.ctx.close().catch(() => {})
  }, [])
  useEffect(() => release, [release])
  const problem = (text: string) => {
    release()
    setMessage(text)
    setPhase('error')
  }

  const begin = async () => {
    if (pending.current) {
      release()
      setPhase('idle')
      setSamples([])
      return
    }
    if (busy) return
    if (!isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      problem('请通过本机端口转发或 HTTPS 使用麦克风。')
      return
    }
    let ctx: AudioContext
    setSamples([])
    setCursor(0)
    try {
      ctx = new AudioContext({ latencyHint: 'interactive' })
    } catch {
      problem('无法开启音频，请检查浏览器的声音设置。')
      return
    }
    const item: Test = { ctx, timer: 0 }
    pending.current = item
    const deadline = (ms: number) => {
      clearTimeout(item.timer)
      item.timer = window.setTimeout(() => {
        if (pending.current === item) problem('未收到音频，请检查麦克风权限和设备。')
      }, ms)
    }
    try {
      setPhase('prompt')
      deadline(30000)
      await ctx.resume()
      if (pending.current !== item) return
      const stream = await captureMic()
      if (pending.current !== item) {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      item.stream = stream
      stream.getAudioTracks()[0].onended = () => {
        if (pending.current === item && item.stream) problem('输入设备已断开，请重新连接。')
      }
      await ctx.audioWorklet.addModule('/mic.js')
      if (pending.current !== item) return
      const node = (item.input = new AudioWorkletNode(ctx, 'duplex-input', {
        numberOfInputs: 1,
        numberOfOutputs: 1,
        outputChannelCount: [1],
      }))
      const batch = ctx.createBuffer(1, count * 1280, 16000)
      const pcm = batch.getChannelData(0)
      const levels: number[] = []
      setPhase('record')
      deadline(7500)
      node.port.onmessage = ({ data }) => {
        if (pending.current !== item || levels.length >= count) return
        const values = new Int16Array(data.buffer)
        const offset = levels.length * 1280
        for (let i = 0; i < values.length; i++) pcm[offset + i] = values[i] / 32768
        levels.push(data.level)
        setSamples([...levels])
        if (levels.length !== count) return
        item.stream = undefined
        stream.getTracks().forEach((t) => t.stop())
        node.disconnect()
        node.port.close()
        if (Math.max(...levels) < 0.003) {
          problem('没有检测到明显声音，请调高输入音量后重试。')
          return
        }
        const speaker = (item.source = ctx.createBufferSource())
        speaker.buffer = batch
        speaker.connect(ctx.destination)
        speaker.onended = () => {
          if (pending.current !== item) return
          release()
          setCursor(count)
          setPhase('done')
        }
        const started = ctx.currentTime
        const tick = () => {
          if (pending.current !== item) return
          setCursor(Math.min(count, Math.floor((ctx.currentTime - started) / 0.08) + 1))
          if (ctx.currentTime - started < batch.duration) requestAnimationFrame(tick)
        }
        deadline(6500)
        setPhase('play')
        speaker.start()
        requestAnimationFrame(tick)
      }
      const mute = ctx.createGain()
      mute.gain.value = 0
      ctx.createMediaStreamSource(stream).connect(node).connect(mute).connect(ctx.destination)
    } catch (err) {
      if (pending.current === item) problem(captureProblem(err))
    }
  }
  const hints: Record<Phase, string> = {
    idle: '录下 3 秒并回放，仅在本机处理，不上传。',
    prompt: '请在浏览器提示中允许麦克风。',
    record: '对着麦克风说一句话…',
    play: '回放中，麦克风已关闭。',
    done: '已完成回放并清除录音。没听见时请检查输出设备。',
    error: message,
  }
  const Icon =
    phase === 'play' ? Headphones : phase === 'done' ? Check : phase === 'error' ? TriangleAlert : Mic
  return (
    <section className={'device-check ' + phase} aria-label="本机音频测试">
      <div className="device-row">
        <Icon size={15} />
        <strong>麦克风与扬声器</strong>
        <div className="spacer" />
        <button className="text-button" type="button" onClick={begin} disabled={busy && !active}>
          {active ? <Square size={12} /> : <AudioLines size={15} />}
          {active ? '停止测试' : phase === 'idle' ? '本机试音' : '重新试音'}
        </button>
      </div>
      {(phase === 'record' || phase === 'play') && (
        <div className="sample-strip" aria-hidden>
          {Array.from({ length: count }, (_, i) => (
            <i
              key={i}
              className={i < (phase === 'play' ? cursor : samples.length) ? 'lit' : ''}
              style={{ height: `${Math.min(32, 3 + Math.sqrt(samples[i] || 0) * 72)}px` }}
            />
          ))}
        </div>
      )}
      <p role="status">{busy ? '正在使用全双工语音，关闭麦克风后可试音。' : hints[phase]}</p>
    </section>
  )
}
