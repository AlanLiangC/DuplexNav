import { useEffect, useState, useRef } from 'react'
import { createPortal } from 'react-dom'
import {
  ArrowUp,
  ChevronUp,
  MessageSquareText,
  Mic,
  MicOff,
  Pause,
  Play,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import type { Channel } from './api'
import type { Speech } from './audio'
import { commandText, motionText, pad } from './model'
import { emptyDraft, type Draft } from './opening'
import { Dot, IconButton, Spinner } from './ui'

/** Controls stay on the same command channel as the workbench. */
export type FocusProps = {
  voice: Speech
  micReady: boolean
  voiceBusy: boolean
  pause: () => void
  canPause: boolean
  draft: Draft
  changeDraft: (value: Draft) => void
}

function QuickText({
  channel,
  draft,
  changeDraft,
  close,
}: {
  channel: Channel
  draft: Draft
  changeDraft: (value: Draft) => void
  close: () => void
}) {
  const field = useRef<HTMLTextAreaElement>(null)
  const state = channel.snap!.state!
  const enabled =
    channel.control &&
    channel.status === 'connected' &&
    ['RUNNING', 'HELD', 'HOLD_PENDING', 'IDLE'].includes(state.state)
  const last = state.dialogue?.at(-1)
  useEffect(() => {
    field.current?.focus()
  }, [])
  const send = () => {
    if (!enabled || !draft.text.trim()) return
    if (channel.submit({ kind: draft.kind, text: draft.text.trim() })) {
      changeDraft(emptyDraft)
      field.current?.focus()
    }
  }
  return (
    <section className="quick-turn" aria-label="全屏文字对话">
      <header>
        <MessageSquareText size={15} />
        <b>文字插话</b>
        <span role="status">{channel.waiting > 0 ? '正在发送…' : enabled ? '回车发送' : '暂时只读'}</span>
        <IconButton label="收起文字输入" onClick={close}>
          <X size={16} />
        </IconButton>
      </header>
      {last && (
        <div className="quick-line" role="log">
          <b>{last.role === 'user' ? '你' : 'DuplexNav'}</b>
          {last.text}
        </div>
      )}
      <div className="quick-field">
        <select
          aria-label="全屏指令类型"
          value={draft.kind}
          onChange={(e) => changeDraft({ ...draft, kind: e.currentTarget.value as Draft['kind'] })}
        >
          {['text', 'query', 'monitor', 'replace', 'append', 'interrupt'].map((k) => (
            <option key={k} value={k}>
              {commandText[k]}
            </option>
          ))}
        </select>
        <textarea
          aria-label="全屏导航指令"
          ref={field}
          disabled={!enabled}
          rows={1}
          maxLength={1500}
          placeholder="输入指令或问题…"
          value={draft.text}
          onChange={(e) => changeDraft({ ...draft, text: e.currentTarget.value })}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing) return
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              send()
            }
            if (e.key === 'Escape') {
              e.preventDefault()
              close()
            }
          }}
        />
        <IconButton label="全屏发送指令" disabled={!enabled || !draft.text.trim()} onClick={send}>
          <ArrowUp size={18} />
        </IconButton>
      </div>
    </section>
  )
}

export function FocusControls({
  channel,
  full,
  voice,
  micReady,
  voiceBusy,
  pause,
  canPause,
  draft,
  changeDraft,
}: FocusProps & { channel: Channel; full: boolean }) {
  const [away, setAway] = useState(false)
  const [typing, setTyping] = useState(false)
  useEffect(() => {
    if (!full) setTyping(false)
  }, [full])
  useEffect(() => {
    // requestFullscreen() can still be pending when the first key is pressed.
    // Register before entering, then leave text editing and IME input alone.
    const press = (e: KeyboardEvent) => {
      if (
        (!document.fullscreenElement?.classList.contains('camera') &&
          !document.querySelector('.camera[data-entering]')) ||
        e.key !== '/' ||
        e.metaKey ||
        e.ctrlKey ||
        e.altKey ||
        e.repeat ||
        e.isComposing ||
        (e.target instanceof Element && e.target.closest('textarea, input, select, dialog'))
      )
        return
      e.preventDefault()
      setTyping(true)
    }
    window.addEventListener('keydown', press)
    return () => window.removeEventListener('keydown', press)
  }, [])
  useEffect(() => {
    if (full) return
    const bar = document.querySelector('.stage-card .action-bar')
    if (!bar) return
    // An instant jump may skip the entire bar in one frame. Both endpoints
    // can then be non-intersecting, with no IntersectionObserver notification.
    let pending = 0
    const measure = () => {
      pending = 0
      setAway(bar.getBoundingClientRect().bottom <= 0)
    }
    const schedule = () => {
      if (!pending) pending = requestAnimationFrame(measure)
    }
    const observer = new IntersectionObserver(schedule)
    observer.observe(bar)
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    schedule()
    return () => {
      observer.disconnect()
      cancelAnimationFrame(pending)
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
    }
  }, [full])

  const state = channel.snap?.state
  if ((!full && !away) || !state || !channel.control) return null
  const open = voice.phase !== 'off'
  const held = state.state === 'HELD'
  const holding = state.state === 'HOLD_PENDING'
  const label = open ? '关闭麦克风' : voiceBusy ? '语音通道使用中' : micReady ? '开启麦克风' : '语音未就绪'
  const speech = voice.partial || voice.spoken
  const phase =
    voice.phase === 'connecting'
      ? '语音连接中'
      : voice.phase === 'speaking'
        ? voice.muted
          ? '回复已静音'
          : '播报中 · 可打断'
        : open
          ? '正在聆听'
          : ''
  const controls = (
    <div
      role="group"
      aria-label={full ? '全屏控制' : '导航快捷控制'}
      className={full ? 'focus-controls in-view' : 'focus-controls floating'}
    >
      {!full && (
        <IconButton
          label="回到导航画面"
          onClick={() => document.querySelector('.stage-card')?.scrollIntoView({ block: 'start' })}
        >
          <ChevronUp size={18} />
        </IconButton>
      )}
      <div className="focus-state">
        <div>
          <Dot color={held || holding ? 'amber' : 'mint'} pulse={!held} />
          <span>#{pad(channel.snap!.number)}</span>
          <b>{motionText[state.state] ?? state.state}</b>
        </div>
        {open && <small>{phase}</small>}
      </div>
      <div className="spacer" />
      {full && (
        <IconButton
          label="全屏文字输入"
          aria-expanded={typing}
          className={typing || draft.text ? 'mint-btn' : ''}
          onClick={() => setTyping(!typing)}
        >
          <MessageSquareText size={18} />
        </IconButton>
      )}
      {full && (
        <IconButton label={voice.muted ? '全屏开启语音播放' : '全屏静音'} onClick={voice.toggleSound}>
          {voice.muted ? <VolumeX size={18} /> : <Volume2 size={18} />}
        </IconButton>
      )}
      <IconButton
        label={(full ? '全屏' : '快捷') + label}
        className={open ? 'mint-btn' : ''}
        aria-pressed={open}
        disabled={!open && (!micReady || voiceBusy)}
        onClick={voice.start}
      >
        {voice.phase === 'connecting' ? <Spinner /> : open ? <MicOff size={18} /> : <Mic size={18} />}
      </IconButton>
      <button
        className={'primary ' + (held ? '' : 'pause')}
        disabled={!canPause}
        onClick={pause}
        aria-label={(full ? '全屏' : '快捷') + (held ? '继续导航' : holding ? '等待边界' : '暂停')}
      >
        {holding ? (
          <Spinner />
        ) : held ? (
          <Play size={15} fill="currentColor" />
        ) : (
          <Pause size={15} fill="currentColor" />
        )}
        {held ? '继续' : holding ? '等待' : '暂停'}
      </button>
      {full && typing && (
        <QuickText
          draft={draft}
          changeDraft={changeDraft}
          channel={channel}
          close={() => setTyping(false)}
        />
      )}
      {full && !typing && speech && (
        <div className="focus-captions" aria-live="polite">
          <b>{voice.partial ? '转写中' : '播报'}</b> {speech}
        </div>
      )}
    </div>
  )
  return full ? controls : createPortal(controls, document.body)
}
