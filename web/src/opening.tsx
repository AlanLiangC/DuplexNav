import { useEffect, useState } from 'react'
import { ArrowRight, CirclePause, MapPin, Play, Route, ShieldCheck, TriangleAlert } from 'lucide-react'
import { api, uid } from './api'
import type { Command, Episode, Profile } from './model'
import { commandText, pad, profiles } from './model'
import type { Intent } from './contracts'
import { Dialog, Spinner } from './ui'
import './opening.css'

export type Draft = {
  kind: 'text' | 'query' | 'interrupt' | 'monitor' | 'replace' | 'append'
  text: string
}
export const emptyDraft: Draft = { kind: 'text', text: '' }
type Review = { intent: Intent; command: Command | null; stages: string[] }
const effects: Record<Intent, string> = {
  query: '第一帧到达后提问，机器人继续执行原任务。',
  monitor: '从第一帧开始观察。保留原目标，有图像证据时再汇报。',
  append: '先执行原任务，当前任务结束后再前往新目标。',
  replace: '使用所选任务的起点，直接导航到你指定的目标。',
  interrupt: '先完成临时任务，再从原任务的第一阶段继续。',
  hold: '停留在出发点，等你发出继续指令。等待上限为 75 秒。',
  ack: '这句是回应。请写下目标、问题或观察条件。',
  resume: '当前还没有暂停的任务。可直接开始导航。',
  cancel: '当前没有可取消的任务。',
  end: '当前没有运行中的实验。',
}
export function OpeningDialog({
  ep,
  profile,
  draft,
  close,
  submit,
  busy,
  blocker,
}: {
  ep: Episode
  profile: Profile
  draft: Draft
  close: () => void
  submit: (c: Command) => Promise<string | undefined>
  busy: boolean
  blocker: string
}) {
  const [eventId] = useState(uid)
  const [review, setReview] = useState<Review | null>(null)
  const [error, setError] = useState('')
  const [kind, setKind] = useState(draft.kind)
  useEffect(() => {
    let current = true
    setReview(null)
    setError('')
    api<Review>('/turns/preview?policy_profile=' + profile, {
      event_id: eventId,
      kind,
      text: draft.text.trim(),
    })
      .then((r) => {
        if (current) setReview(r)
      })
      .catch((e) => {
        if (current) setError((e as Error).message)
      })
    return () => {
      current = false
    }
  }, [profile, eventId, kind, draft.text])
  const send = async () => {
    if (!review?.command || busy || blocker) return
    setError('')
    const err = await submit(review.command)
    if (err) setError(err)
  }
  const preview = ep.preview === 'matched' || ep.preview === 'sdk'
  const warning = error || blocker
  return (
    <Dialog
      title="确认出发指令"
      close={() => {
        if (!busy) close()
      }}
    >
      <div className="opening-card">
        <div className="opening-start">
          {preview ? (
            <img src={`/v1/episodes/${ep.number}/preview?small=true`} alt="所选起点" />
          ) : (
            <MapPin />
          )}
          <div>
            <b>
              #{pad(ep.number)} · {ep.scene}
            </b>
            <small>交互实验 · {profiles[profile]}</small>
          </div>
          <span className="chip">起点</span>
        </div>
        <div className="opening-track">
          <i />
          <span>首帧到达时</span>
        </div>
        <section className="opening-plan" aria-live="polite">
          {!review ? (
            error ? (
              <span>指令预览暂不可用</span>
            ) : (
              <span>
                <Spinner /> 正在解析文字
              </span>
            )
          ) : (
            <>
              <header>
                {review.intent === 'hold' ? <CirclePause size={16} /> : <Route size={16} />}{' '}
                <b>{commandText[review.intent]}</b>
                <small>{kind === 'text' ? '自动识别' : '手动指定'}</small>
              </header>
              {review.stages.length > 1 ? (
                <ol>
                  {review.stages.map((s, i) => (
                    <li key={i}>{s}</li>
                  ))}
                </ol>
              ) : (
                <strong>{review.command?.text || draft.text}</strong>
              )}
              <p>{effects[review.intent]}</p>
            </>
          )}
        </section>
        <div className="opening-types" role="group" aria-label="调整出发指令">
          {(['text', 'replace', 'append', 'interrupt', 'monitor', 'query'] as const).map((k) => (
            <button
              key={k}
              aria-pressed={kind === k}
              disabled={busy}
              onClick={() => {
                if (k !== kind) {
                  setReview(null)
                  setKind(k)
                }
              }}
            >
              {k === 'text' ? '自动' : commandText[k]}
            </button>
          ))}
        </div>
        <div className="opening-note">
          <ShieldCheck size={16} />
          官方评分仍以原任务为准，指令和执行过程可回放。
        </div>
        {warning && (
          <div role="alert" className="opening-warning">
            <TriangleAlert size={16} />
            {warning}
          </div>
        )}
        <div className="dialog-buttons">
          <button className="secondary" onClick={close} disabled={busy}>
            返回编辑
          </button>
          <button className="primary" disabled={busy || !!blocker || !review?.command} onClick={send}>
            {busy ? (
              <Spinner />
            ) : review?.intent === 'hold' ? (
              <CirclePause size={15} />
            ) : (
              <Play size={15} fill="currentColor" />
            )}
            {busy ? '提交中' : review?.intent === 'hold' ? '载入并暂停' : '确认并出发'}
            {!busy && <ArrowRight size={14} />}
          </button>
        </div>
      </div>
    </Dialog>
  )
}
