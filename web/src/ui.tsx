import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { ReactNode, ButtonHTMLAttributes } from 'react'
import { Check, ChevronDown, X, AlertTriangle, Info, LoaderCircle } from 'lucide-react'

export function IconButton({
  label,
  className = '',
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button className={'icon-button ' + className} aria-label={label} title={label} {...props}>
      {children}
    </button>
  )
}
export function Brand() {
  return (
    <div className="brand">
      <img src="/logo.svg" width={36} alt="" />
      <span>
        Duplex<span>Nav</span>
      </span>
    </div>
  )
}
export function Dot({ color = 'mint', pulse = false }: { color?: string; pulse?: boolean }) {
  return <i aria-hidden="true" className={`dot ${color} ${pulse ? 'pulse' : ''}`} />
}
export function Spinner() {
  return <LoaderCircle className="spin" size={17} />
}
export function Toast({ value, clear }: { value: { text: string; type: string }; clear: () => void }) {
  const Icon = value.type === 'ok' ? Check : value.type === 'warn' ? AlertTriangle : Info
  const [host, setHost] = useState(document.fullscreenElement)
  useEffect(() => {
    const track = () => setHost(document.fullscreenElement)
    document.addEventListener('fullscreenchange', track)
    return () => document.removeEventListener('fullscreenchange', track)
  }, [])
  const toast = (
    <div className={`toast ${value.type}`} role="status">
      <Icon size={17} />
      <span>{value.text}</span>
      <IconButton label="关闭通知" onClick={clear}>
        <X size={15} />
      </IconButton>
    </div>
  )
  return host?.classList.contains('camera') ? createPortal(toast, host) : toast
}
export function Dialog({
  title,
  children,
  close,
  wide = false,
}: {
  title: string
  children: ReactNode
  close: () => void
  wide?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const d = ref.current
    d?.showModal()
    return () => {
      d?.close()
    }
  }, [])
  return (
    <dialog
      className={wide ? 'wide' : ''}
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault()
        close()
      }}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
    >
      <div className="dialog-inner">
        <header>
          <h2>{title}</h2>
          <IconButton label="关闭" onClick={close}>
            <X size={18} />
          </IconButton>
        </header>
        {children}
      </div>
    </dialog>
  )
}
type Choice<T extends string> = { id: T; name: string; detail?: string; icon?: ReactNode }
export function Select<T extends string>({
  label,
  choices,
  value,
  onSelect,
  disabled,
  align = 'left',
  above = false,
  compact = false,
}: {
  label: string
  choices: Choice<T>[]
  value: T
  onSelect: (value: T) => void
  disabled?: boolean
  align?: 'left' | 'right'
  above?: boolean
  compact?: boolean
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const current = choices.find((o) => o.id === value)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false)
    }
    window.addEventListener('pointerdown', outside)
    return () => window.removeEventListener('pointerdown', outside)
  }, [open])
  return (
    <div
      className={`select ${compact ? 'compact' : ''}`}
      ref={ref}
      onBlur={(e) => {
        if (!ref.current?.contains(e.relatedTarget)) setOpen(false)
      }}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation()
          setOpen(false)
          ref.current?.querySelector('button')?.focus()
        }
        if (['ArrowDown', 'ArrowUp'].includes(e.key)) {
          e.preventDefault()
          if (!open) {
            setOpen(true)
            return
          }
          const list = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>('.option') ?? [])
          const at = list.indexOf(document.activeElement as HTMLButtonElement)
          list[(at + (e.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length]?.focus()
        }
      }}
    >
      <button
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        className="select-trigger"
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {current?.icon}
        <span>{current?.name ?? label}</span>
        <ChevronDown size={14} />
      </button>
      {open && !disabled && (
        <div role="listbox" aria-label={label} className={`options ${align} ${above ? 'above' : ''}`}>
          {choices.map((o) => (
            <button
              key={o.id}
              role="option"
              aria-selected={o.id === value}
              className="option"
              onClick={() => {
                setOpen(false)
                onSelect(o.id)
                ref.current?.querySelector('button')?.focus()
              }}
            >
              {o.icon}
              <span>
                {o.name}
                {o.detail && <small>{o.detail}</small>}
              </span>
              {o.id === value && <Check size={15} />}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

// A projected, rippling spherical lattice. No camera data or microphone samples are drawn.
export function Orb({ intensity = 0, active = false }: { intensity?: number; active?: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null)
  const level = useRef(intensity)
  level.current = intensity
  useEffect(() => {
    const c = ref.current!
    const ctx = c.getContext('2d')!
    const reduced = matchMedia('(prefers-reduced-motion: reduce)')
    let raf = 0,
      previous = -1e4,
      energy = 0
    function draw(t: number) {
      raf = requestAnimationFrame(draw)
      if (document.hidden || (reduced.matches && previous > 0) || t - previous < 42) return
      previous = t
      energy += ((active ? level.current : 0) - energy) * 0.2
      const w = 224,
        dpr = Math.min(devicePixelRatio, 2)
      if (c.width !== Math.round(w * dpr)) c.width = c.height = Math.round(w * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      ctx.clearRect(0, 0, w, w)
      ctx.translate(112, 112)
      const s = t * 0.00052,
        r = 64 + energy * 12
      const color = ctx.createLinearGradient(-68, -44, 54, 60)
      color.addColorStop(0, '#34EBCB')
      color.addColorStop(0.38, '#94FFED')
      color.addColorStop(0.66, '#40CFFA')
      color.addColorStop(1, '#657BFF')
      ctx.strokeStyle = color
      ctx.fillStyle = color
      ctx.globalCompositeOperation = 'lighter'
      for (let i = 0; i < 44; i++) {
        const a = (Math.PI * (i + 0.2)) / 44
        ctx.beginPath()
        for (let j = 0; j <= 100; j++) {
          const b = (Math.PI * 2 * j) / 100
          const k =
            r *
            (1 +
              0.12 * Math.sin(3 * b + 2 * s + 3 * a) * Math.sin(a) ** 2 +
              0.048 * Math.sin(b * 5 - a * 4 + s))
          const x = k * Math.cos(b) * Math.sin(a)
          const z = k * Math.sin(b) * Math.sin(a)
          const y = k * Math.cos(a) + Math.sin(s * 1.6 + b * 2 + a * 3) * 9 * Math.sin(a)
          const v = y * 0.93 + z * 0.367 + Math.sin(x * 0.049 + s) * 10 * Math.sin(a)
          const h = x * 0.97 - v * 0.24
          const vert = x * 0.24 + v * 0.97
          if (j === 0) ctx.moveTo(h, vert)
          else ctx.lineTo(h, vert)
          if (j % 2 === 0 && z > 0) {
            ctx.globalAlpha = 0.45 + 0.4 * (z / r)
            ctx.fillRect(h, vert, 1, 1)
          }
        }
        ctx.globalAlpha = 0.22 + 0.21 * Math.abs(Math.cos(a + s * 0.5))
        ctx.lineWidth = 0.68
        ctx.stroke()
      }
      for (let i = 0; i < 110; i++) {
        const theta = i * 2.4 + s * 0.2,
          dist = 78 + ((i * 523) % 91) * 0.24
        ctx.globalAlpha = 0.22 + 0.2 * Math.cos(i * 13 + s)
        ctx.fillRect(Math.cos(theta) * dist, Math.sin(theta) * dist, 0.95, 0.95)
      }
      ctx.globalAlpha = 1
      ctx.globalCompositeOperation = 'source-over'
    }
    draw(1)
    return () => cancelAnimationFrame(raf)
  }, [active])
  return (
    <div className={`orb ${active ? 'active' : ''}`} aria-hidden="true">
      <canvas ref={ref} />
    </div>
  )
}
