import { useState } from 'react'
import { ArrowRight, ChevronLeft, ChevronRight, Check, Images, ListChecks, Search, X } from 'lucide-react'
import { families, pad, presets } from './model'
import type { Catalog, Episode } from './model'
import { preview } from './api'
import { IconButton, Select } from './ui'

function Thumb({ episode }: { episode: Episode }) {
  const [error, setError] = useState(false)
  return (
    <div className="thumb">
      {episode.preview === 'missing' || error ? (
        <Images size={19} />
      ) : (
        <img
          decoding="async"
          loading="lazy"
          src={preview(episode.number, true)}
          alt=""
          onError={() => setError(true)}
        />
      )}
      {episode.preview === 'historical' && <small>历史</small>}
    </div>
  )
}
export function Shortcuts({
  catalog,
  number,
  select,
  all,
  disabled,
}: {
  catalog: Catalog
  number: number
  select: (n: number) => void
  all: () => void
  disabled: boolean
}) {
  return (
    <section className="shortcuts">
      <div className="short-head">
        <h2>典型任务</h2>
        <span>HOME10</span>
        <div className="spacer" />
        <button onClick={all}>
          全部 {catalog.episodes.length} 个任务 <ArrowRight size={15} />
        </button>
      </div>
      <div className="short-list">
        {presets.map((n) => {
          const e = catalog.episodes.find((v) => v.number === n)
          if (!e) return null
          return (
            <button
              key={n}
              disabled={disabled}
              aria-pressed={n === number}
              title={e.instruction_zh || e.instruction}
              onClick={() => select(n)}
            >
              <Thumb episode={e} />
              <div>
                <span>{families[e.family]}</span>
                <code>#{pad(n)}</code>
              </div>
              {n === number && (
                <div className="thumb-tick">
                  <Check size={10} strokeWidth={3} />
                </div>
              )}
            </button>
          )
        })}
      </div>
    </section>
  )
}
export function SearchField({
  label,
  text,
  setText,
}: {
  label: string
  text: string
  setText: (s: string) => void
}) {
  return (
    <div className="search-field">
      <Search size={16} />
      <input
        aria-label={label}
        value={text}
        placeholder={label}
        onChange={(e) => setText(e.target.value)}
      />
      {text && (
        <IconButton label="清空搜索" onClick={() => setText('')}>
          <X size={15} />
        </IconButton>
      )}
    </div>
  )
}
export function Pages({
  count,
  page,
  change,
  size,
}: {
  count: number
  page: number
  change: (n: number) => void
  size: number
}) {
  const max = Math.ceil(count / size)
  if (max < 2) return null
  return (
    <div className="pagination">
      <IconButton label="上一页" disabled={!page} onClick={() => change(page - 1)}>
        <ChevronLeft size={16} />
      </IconButton>
      <code>
        {page + 1} <span>/</span> {max}
      </code>
      <IconButton label="下一页" disabled={page === max - 1} onClick={() => change(page + 1)}>
        <ChevronRight size={16} />
      </IconButton>
    </div>
  )
}

export function Library({
  catalog,
  number,
  select,
  batch,
  brief = false,
}: {
  catalog: Catalog
  number: number
  select: (n: number) => void
  batch?: (ids: number[]) => void
  brief?: boolean
}) {
  const [query, setQuery] = useState('')
  const [family, setFamily] = useState('')
  const [scene, setScene] = useState('')
  const [page, setPage] = useState(0)
  const [en, setEn] = useState(false)
  const [selection, setSelection] = useState<Set<number> | null>(null)
  const q = query.trim().toLowerCase().replace(/^#/, '')
  const visible = catalog.episodes.filter(
    (e) =>
      (!scene || scene === e.scene) &&
      (!family || family === e.family) &&
      (!q ||
        (/^\d+$/.test(q)
          ? e.number === Number(q)
          : [e.instruction, e.instruction_zh, e.scene, families[e.family]]
              .join(' ')
              .toLowerCase()
              .includes(q))),
  )
  const size = brief ? 6 : 12
  const offset = page * size
  const choose = (n: number) => {
    if (selection === null) {
      select(n)
      return
    }
    const next = new Set(selection)
    if (next.has(n)) next.delete(n)
    else next.add(n)
    setSelection(next)
  }
  function move(p: number) {
    setPage(p)
    if (!brief) window.scrollTo({ top: 0 })
  }
  return (
    <section className={brief ? 'library brief' : 'library page'}>
      {!brief && (
        <div className="title-row">
          <div>
            <h1>任务库</h1>
            <p>
              {catalog.episodes.length} 个任务 · {Object.keys(catalog.scenes).length} 个场景 · Home10
            </p>
          </div>
          <div className="spacer" />
          {batch && (
            <button className="secondary" onClick={() => setSelection(selection ? null : new Set())}>
              <ListChecks size={16} />
              {selection ? '取消多选' : '批量评测'}
            </button>
          )}
        </div>
      )}
      <div className="filters">
        <SearchField
          label="搜索关键词或任务 ID"
          text={query}
          setText={(v) => {
            setQuery(v)
            move(0)
          }}
        />
        <Select
          label="筛选场景"
          value={scene}
          choices={[
            { id: '', name: '全部场景' },
            ...Object.entries(catalog.scenes).map(([id, count]) => ({ id, name: id + ' · ' + count })),
          ]}
          onSelect={(v) => {
            setScene(v)
            move(0)
          }}
        />
        <Select
          label="筛选类型"
          value={family}
          choices={[
            { id: '', name: '全部类型' },
            ...Object.entries(catalog.families).map(([id, count]) => ({
              id,
              name: families[id] + ' · ' + count,
            })),
          ]}
          onSelect={(v) => {
            setFamily(v)
            move(0)
          }}
        />
        <button
          className="lang-button"
          onClick={() => setEn(!en)}
          title={en ? '显示中文译文' : '显示英文原文'}
        >
          {en ? '中文' : 'EN'}
        </button>
        <div className="spacer" />
        <small>{visible.length} 条结果</small>
      </div>
      {selection && (
        <div className="selection-bar">
          <b>已选 {selection.size} 条</b>
          <button
            className="text-button"
            onClick={() => setSelection(new Set([...selection, ...visible.map((e) => e.number)]))}
          >
            选中所有结果
          </button>
          <button className="text-button" onClick={() => setSelection(new Set())}>
            清空
          </button>
          <div className="spacer" />
          <button
            className="primary"
            disabled={!selection.size}
            onClick={() => batch?.([...selection].sort((a, b) => a - b))}
          >
            配置评测 <ArrowRight size={15} />
          </button>
        </div>
      )}
      <div className="library-grid">
        {visible.slice(offset, offset + size).map((e) => (
          <button
            key={e.number}
            className="library-item"
            onClick={() => choose(e.number)}
            aria-pressed={selection ? selection.has(e.number) : e.number === number}
            title={en ? e.instruction : e.instruction_zh || e.instruction}
          >
            <Thumb episode={e} />
            <div className="lib-cell">
              <div className="row">
                <code>#{pad(e.number)}</code>
                <span className="chip">{families[e.family]}</span>
                <span className="spacer" />
                <small>{e.scene}</small>
                {selection && <i className="check">{selection.has(e.number) && <Check size={13} />}</i>}
              </div>
              <p>{en ? e.instruction : e.instruction_zh || e.instruction}</p>
              {!brief && (
                <div className="lib-foot">
                  <small>
                    {en
                      ? '英文原文'
                      : e.zh_source === 'model'
                        ? '机器翻译'
                        : e.instruction_zh
                          ? '中文译文'
                          : '英文原文'}
                  </small>
                  <ArrowRight size={14} />
                </div>
              )}
            </div>
          </button>
        ))}
      </div>
      {!visible.length && (
        <div className="empty-box">
          没有匹配任务
          <button
            className="text-button"
            onClick={() => {
              setScene('')
              setQuery('')
              setFamily('')
              move(0)
            }}
          >
            清空筛选条件
          </button>
        </div>
      )}
      <Pages count={visible.length} size={size} page={page} change={move} />
    </section>
  )
}
