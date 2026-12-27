import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { reason, ongoing, commandText } from './model'
import type { Command, LogEvent, Notify, Snapshot } from './model'

function id() {
  return [...crypto.getRandomValues(new Uint8Array(16))]
    .map((n) => n.toString(16).padStart(2, '0'))
    .join('')
}
export const uid = id
// A cloned browser tab must not inherit an existing controller.
export const tab = id()
export class APIError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}
export async function api<T>(path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { 'X-Duplex-Tab': tab }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const r = await fetch('/v1' + path, {
    headers,
    method: body !== undefined ? 'POST' : 'GET',
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: 'no-store',
  })
  const data = await r.json().catch(() => ({}))
  if (!r.ok) {
    if (r.status === 401 && path != '/login') window.dispatchEvent(new Event('locked'))
    throw new APIError(data.detail || `请求失败 · ${r.status}`, r.status)
  }
  return data as T
}
export const wsUrl = (path: string) =>
  `${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/v1${path}`
export const fileUrl = (run: string, name: string) => `/v1/runs/${run}/files/${name}`
export const preview = (n: number, small = false) => `/v1/episodes/${n}/preview${small ? '?small=1' : ''}`

type Connection = 'idle' | 'connecting' | 'connected' | 'offline' | 'closed'
export type Target = { id: string; n: number; attempt?: number }
export function useChannel(target: Target | null, notify: Notify) {
  const [snap, setSnap] = useState<Snapshot | null>(null)
  const [entries, setEvents] = useState<LogEvent[]>([])
  const [speech, setSpeech] = useState<LogEvent[]>([])
  const events = useMemo(
    () =>
      speech.length
        ? [...entries, ...speech].sort(
            (a, b) => a.wall_time_ms - b.wall_time_ms || a.wall_monotonic_ns - b.wall_monotonic_ns,
          )
        : entries,
    [entries, speech],
  )
  const [status, setStatus] = useState<Connection>('idle')
  const [control, setControl] = useState(false)
  const [claimable, setClaimable] = useState(false)
  const [waiting, setWaiting] = useState(0)
  const ws = useRef<WebSocket | null>(null)
  const pending = useRef(new Map<string, Command>())
  const runId = target?.id,
    number = target?.n,
    attempt = target?.attempt
  useEffect(() => {
    let stop = false,
      retries = 0,
      seq = 0,
      seqAttempt = 0,
      reconnect = 0,
      beat = 0,
      audioOffset = 0
    const requests = pending.current
    requests.clear()
    setSnap(null)
    setEvents([])
    setSpeech([])
    setControl(false)
    setClaimable(false)
    setWaiting(0)
    if (!runId || !number) {
      setStatus('idle')
      return
    }
    const url = '/runs/' + runId
    function accept(event: LogEvent, old = false) {
      if (!event.payload.event_id) return
      const wasPending = requests.delete(event.payload.event_id)
      if (wasPending) setWaiting(requests.size)
      if (!wasPending || old) return
      if (event.kind === 'command.rejected') notify(reason(event.payload.reason) || '命令未生效', 'warn')
      else if (event.kind === 'command.accepted') {
        if (event.payload.clarification) {
          notify('请指明观察对象，原任务保持不变', 'warn')
          return
        }
        const intent = event.payload.intent
        const name = commandText[intent || '']
        notify(
          intent === 'hold'
            ? '已收到暂停请求'
            : intent === 'query'
              ? '已收到提问'
              : name
                ? name + '指令已确认'
                : '命令已确认',
          'ok',
        )
      }
    }
    function addAudio(batch: LogEvent[]) {
      if (stop) return
      setSpeech((previous) => {
        const items = batch.filter(
          (item) => !['stats', 'mic.stats', 'tool.notice', 'reply.suppressed'].includes(item.kind),
        )
        const more = items.map((item, i) => ({
          ...item,
          kind: 'audio.' + item.kind,
          seq: -(previous.length + i + 1),
        }))
        return [...previous, ...more]
      })
    }
    function connect() {
      if (stop) return
      setStatus(retries ? 'offline' : 'connecting')
      const link = (ws.current = new WebSocket(wsUrl(url + '/events')))
      let finished = false,
        last = Date.now(),
        resent = false
      link.onopen = () => {
        link.send(
          JSON.stringify({
            type: 'hello',
            tab,
            number,
            last_event_seq: seq,
            attempt: seqAttempt,
            audio_offset: audioOffset,
          }),
        )
        beat = window.setInterval(() => {
          if (Date.now() - last > 14500) link.close()
          else if (link.readyState === 1) link.send(JSON.stringify({ type: 'heartbeat' }))
        }, 3200)
      }
      link.onmessage = ({ data }) => {
        if (stop) return
        last = Date.now()
        const msg = JSON.parse(data)
        if (msg.type === 'events') {
          const more = (msg.events as LogEvent[]).filter((e) => e.seq > seq)
          if (more.length) {
            for (const ev of more)
              if (ev.kind === 'command.accepted' || ev.kind === 'command.rejected') accept(ev)
            if (seq && more.some((e) => e.kind === 'motion.held') && more.at(-1)?.wall_time_ms)
              notify('已到动作边界，导航已暂停', 'ok')
            seq = more[more.length - 1].seq
            setEvents((v) => [...v, ...more])
          }
        } else if (msg.type === 'audio') {
          audioOffset = msg.offset
          addAudio(msg.events)
        } else if (msg.type === 'audio.reset') {
          audioOffset = 0
          setSpeech([])
        } else if (msg.type === 'reset') {
          seq = 0
          seqAttempt = msg.attempt
          setEvents([])
          audioOffset = 0
          setSpeech([])
        } else if (msg.type === 'snapshot') {
          const s: Snapshot = msg.data
          setStatus('connected')
          setSnap(s)
          setControl(msg.control)
          setClaimable(msg.can_claim)
          if (msg.control && !resent) {
            resent = true
            requests.forEach((command) => link.send(JSON.stringify({ type: 'command', command })))
          }
          retries = 0
        } else if (msg.type === 'heartbeat') setControl(msg.control)
        else if (msg.type === 'receipt') accept(msg.event)
        else if (msg.type === 'error') {
          notify(msg.detail, 'warn')
          requests.clear()
          setWaiting(0)
        } else if (msg.type === 'done') {
          finished = true
          setStatus('closed')
          setControl(false)
          setWaiting(0)
          link.close()
        }
      }
      link.onclose = (e) => {
        clearInterval(beat)
        if (stop || finished) return
        setStatus('offline')
        setControl(false)
        setClaimable(false)
        if (e.code === 4401) {
          window.dispatchEvent(new Event('locked'))
          return
        }
        reconnect = window.setTimeout(connect, Math.min(6000, 500 * 2 ** retries++))
      }
    }
    setStatus('connecting')
    api<Snapshot>(`${url}?episode=${number}${attempt ? '&attempt=' + attempt : ''}`)
      .then(async (v) => {
        if (stop) return
        setSnap(v)
        if (!ongoing(v.run) || attempt) {
          if (v.attempt) {
            const p = `episodes/${String(number).padStart(4, '0')}/attempts/${String(v.attempt).padStart(4, '0')}/events.jsonl`
            if (v.has_audio) {
              const trace = await fetch(fileUrl(runId, p.replace('events.jsonl', 'audio-events.jsonl')))
              if (trace.ok)
                addAudio(
                  (await trace.text())
                    .split('\n')
                    .filter(Boolean)
                    .map((line) => JSON.parse(line)),
                )
            }
            const res = await fetch(fileUrl(runId, p))
            if (res.ok) {
              const lines = await res.text()
              if (!stop)
                setEvents(
                  lines
                    .split('\n')
                    .filter(Boolean)
                    .map((line) => JSON.parse(line)),
                )
            }
          }
          if (!stop) setStatus('closed')
        } else connect()
      })
      .catch((err) => {
        if (!stop) {
          notify(err.message, 'warn')
          setStatus('offline')
        }
      })
    return () => {
      stop = true
      clearInterval(beat)
      clearTimeout(reconnect)
      ws.current?.close()
      ws.current = null
    }
  }, [runId, number, attempt, notify])

  const submit = useCallback(
    (value: Command) => {
      if (!control || ws.current?.readyState !== 1 || !snap?.state) {
        notify('当前未取得控制权，命令未发送', 'warn')
        return false
      }
      const event_id = uid()
      const command: Command = { protocol: 'duplex.v1', ...value, epoch: snap.state.epoch, event_id }
      pending.current.set(event_id, command)
      setWaiting(pending.current.size)
      ws.current.send(JSON.stringify({ type: 'command', command }))
      return true
    },
    [control, notify, snap?.state],
  )
  const claim = useCallback(() => {
    if (ws.current?.readyState === 1) ws.current.send(JSON.stringify({ type: 'claim' }))
  }, [])
  const active = snap?.run.run_id === runId && snap?.number === number ? snap : null
  return { snap: active, events, status, control, claimable, submit, claim, waiting }
}
export type Channel = ReturnType<typeof useChannel>
