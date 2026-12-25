import { Crosshair, Maximize, Minus, Plus } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { layerOf, type Box, type Category, type Finding, type Item, type Layer } from './types'

const LAYERS: [Layer, string][] = [
  ['instrument', 'Instruments'], ['line', 'Lines'], ['valve', 'Valves'], ['equipment', 'Equipment'], ['flag', 'Issues'],
]
const BASE = 1000 // width of the sheet at zoom 1, in CSS pixels

interface View { x: number; y: number; k: number }
interface Props {
  src: string
  items: Item[]
  findings: Finding[]
  selected: Item | null
  /** Changing `key` moves the view to `boxes`, even if they are the same as before. */
  focus: { boxes: Box[]; key: number } | null
  flagged: Box[]
  /** The list being reviewed; other kinds are drawn faintly. */
  active: Layer | null
  adding: boolean
  onAdding: (on: boolean) => void
  onSelect: (item: Item) => void
  onAdd: (category: Category, tag: string, x: number, y: number) => Promise<void>
}

export function Viewer({ src, items, findings, selected, focus, flagged, active, adding, onAdding, onSelect, onAdd }: Props) {
  const frame = useRef<HTMLDivElement>(null)
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null)
  const [size, setSize] = useState<{ w: number; h: number } | null>(null)
  const [view, setView] = useState<View>({ x: 0, y: 0, k: 1 })
  const [flying, setFlying] = useState(false)
  const [hidden, setHidden] = useState<Set<Layer>>(new Set(['flag']))
  const [pin, setPin] = useState<{ x: number; y: number } | null>(null)
  const height = size ? (BASE * size.h) / size.w : 0

  /** Centre a region of the sheet, keeping some of its surroundings in view. */
  const show = useCallback((box: Box, margin = 0) => {
    const el = frame.current
    if (!el || !height) return
    const { clientWidth: w, clientHeight: h } = el
    const bw = Math.max((box[2] - box[0]) * BASE * (1 + margin), margin ? BASE * 0.17 : 0)
    const bh = Math.max((box[3] - box[1]) * height * (1 + margin), margin ? BASE * 0.12 : 0)
    const k = Math.min(w / bw, h / bh, 14)
    setFlying(true)
    setView({ k, x: w / 2 - ((box[0] + box[2]) / 2) * BASE * k, y: h / 2 - ((box[1] + box[3]) / 2) * height * k })
  }, [height])
  const fit = useCallback(() => show([-0.01, -0.01, 1.01, 1.01]), [show])

  useLayoutEffect(fit, [fit])
  useEffect(() => {
    if (!focus?.boxes.length) return
    const b = focus.boxes
    show([Math.min(...b.map((v) => v[0])), Math.min(...b.map((v) => v[1])), Math.max(...b.map((v) => v[2])), Math.max(...b.map((v) => v[3]))], 0.6)
  }, [focus, show])

  const zoom = useCallback((factor: number, cx?: number, cy?: number) => {
    const el = frame.current!
    const px = cx ?? el.clientWidth / 2, py = cy ?? el.clientHeight / 2
    setFlying(cx === undefined)
    setView((v) => {
      const k = Math.min(20, Math.max(0.3, v.k * factor))
      return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k }
    })
  }, [])

  useEffect(() => {
    const el = frame.current!
    const wheel = (e: WheelEvent) => {
      if ((e.target as Element).closest('[data-ui]')) return
      e.preventDefault()
      const r = el.getBoundingClientRect()
      zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY)) * (e.ctrlKey ? 0.012 : 0.004)), e.clientX - r.left, e.clientY - r.top)
    }
    el.addEventListener('wheel', wheel, { passive: false }) // React's own listener is passive
    return () => el.removeEventListener('wheel', wheel)
  }, [zoom])

  useEffect(() => { if (!adding) setPin(null) }, [adding])

  const toggle = (l: Layer) => setHidden((h) => { const n = new Set(h); if (!n.delete(l)) n.add(l); return n })
  const rect = (b: Box) => ({ x: b[0] * BASE, y: b[1] * height, width: (b[2] - b[0]) * BASE, height: (b[3] - b[1]) * height })
  const flagBox = selected?.locations[0]
  const near = view.k > 2 // zoomed out, dashes would hide the small labels

  return (
    <section aria-label="Drawing" className="relative min-h-0 overflow-hidden bg-desk">
      <div
        ref={frame}
        className={`absolute inset-0 touch-none select-none ${adding ? 'cursor-crosshair' : 'cursor-grab active:cursor-grabbing'}`}
        onPointerDown={(e) => { if (e.button === 0) drag.current = { x: e.clientX, y: e.clientY, moved: false } }}
        onPointerMove={(e) => {
          const d = drag.current
          if (!d) return
          const dx = e.clientX - d.x, dy = e.clientY - d.y
          if (!d.moved && Math.hypot(dx, dy) < 4) return
          if (!d.moved) e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = { x: e.clientX, y: e.clientY, moved: true }
          setFlying(false)
          setView((v) => ({ ...v, x: v.x + dx, y: v.y + dy }))
        }}
        onPointerUp={(e) => {
          const d = drag.current
          drag.current = null
          if (!d || d.moved || !height) return
          const r = frame.current!.getBoundingClientRect()
          const x = (e.clientX - r.left - view.x) / view.k / BASE, y = (e.clientY - r.top - view.y) / view.k / height
          if (adding) {
            if (x >= 0 && x <= 1 && y >= 0 && y <= 1) setPin({ x, y })
            return
          }
          const id = (e.target as Element).getAttribute('data-item')
          const hit = id && items.find((i) => i.id === id)
          if (hit) onSelect(hit)
        }}
        onPointerCancel={() => { drag.current = null }}
      >
        <div className={`stage ${flying ? 'flying' : ''}`} style={{ width: BASE, height: height || undefined, transform: `translate(${view.x}px,${view.y}px) scale(${view.k})` }}>
          <img src={src} alt="P&ID sheet" draggable={false} className="block w-full bg-white" onLoad={(e) => setSize({ w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight })} />
          {size && (
            <svg className="absolute inset-0 overflow-visible" width={BASE} height={height} style={{ '--k': view.k } as React.CSSProperties}>
              {items.filter((i) => i.review_status !== 'rejected' && !hidden.has(layerOf(i.category))).flatMap((i) => i.locations.map((b, n) => {
                const done = i.review_status === 'approved'
                const quiet = active !== null && active !== layerOf(i.category)
                return (
                  <rect
                    key={`${i.id}-${n}`} data-item={i.id} {...rect(b)}
                    className={`${done ? 'mark' : ''} ${adding ? '' : 'cursor-pointer'}`}
                    fill={done ? 'var(--color-marker)' : `var(--color-${layerOf(i.category)})`} fillOpacity={done ? 0.85 : quiet ? 0.02 : 0.12}
                    stroke={`var(--color-${layerOf(i.category)})`} strokeOpacity={done ? 0 : quiet ? 0.25 : 1} strokeWidth={(near ? 1.6 : 0.8) / view.k}
                    strokeDasharray={near && i.confidence === 'low' && !done ? `${4 / view.k} ${3 / view.k}` : undefined}
                  ><title>{i.tag}</title></rect>
                )
              }))}
              {!hidden.has('flag') && findings.flatMap((f) => f.locations.map((b, n) => (
                <rect key={`${f.id}-${n}`} {...rect(b)} pointerEvents="none" fill="var(--color-flag)" fillOpacity={0.14} stroke="#e11d48" strokeWidth={1.8 / view.k} />
              )))}
              {(selected?.locations ?? flagged).map((b, n) => (
                <g key={n} pointerEvents="none" fill="none" stroke={selected ? '#0b6fa4' : '#e11d48'}>
                  <rect {...rect(b)} className="ring" />
                  <rect {...rect(b)} strokeWidth={2.5 / view.k} />
                </g>
              ))}
              {pin && <circle cx={pin.x * BASE} cy={pin.y * height} r={7 / view.k} fill="#e11d48" stroke="#fff" strokeWidth={2 / view.k} />}
            </svg>
          )}
          {selected && flagBox && (
            <div className="flag pointer-events-none" style={{ left: flagBox[0] * BASE, bottom: height - flagBox[1] * height, transform: `scale(${1 / view.k})` }}>
              <span className="mb-1.5 block rounded-sm bg-hull px-2 py-1 font-mono text-xs font-bold whitespace-nowrap text-ink shadow-lg">{selected.tag}</span>
            </div>
          )}
        </div>
      </div>

      <div data-ui className="absolute top-3 left-3 flex flex-wrap gap-1 rounded-md bg-hull/95 p-1 shadow-lg" role="group" aria-label="Layers">
        {LAYERS.map(([l, label]) => (
          <button key={l} aria-pressed={!hidden.has(l)} onClick={() => toggle(l)} className={`flex items-center gap-1.5 rounded px-2 py-1 text-xs ${hidden.has(l) ? 'text-dim hover:text-ink' : 'bg-raised text-ink'}`}>
            <span className="size-2.5 rounded-[2px] border" style={{ borderColor: `var(--color-${l})`, background: hidden.has(l) ? 'none' : `var(--color-${l})` }} />{label}
          </button>
        ))}
      </div>

      <div data-ui className="absolute bottom-3 left-3 flex items-center gap-1 rounded-md bg-hull/95 p-1 shadow-lg">
        <Tool label="Zoom out" onClick={() => zoom(1 / 1.5)}><Minus size={16} /></Tool>
        <Tool label="Zoom in" onClick={() => zoom(1.5)}><Plus size={16} /></Tool>
        <Tool label="Show whole sheet" onClick={fit}><Maximize size={15} /></Tool>
        <button onClick={() => onAdding(!adding)} aria-pressed={adding} className={`flex h-7 items-center gap-1.5 rounded px-2.5 text-xs ${adding ? 'bg-ink text-hull' : 'hover:bg-raised'}`}>
          <Crosshair size={15} />{adding ? 'Click the missed item' : 'Add missed item'}
        </button>
      </div>
      {pin && <AddForm key={`${pin.x}${pin.y}`} onCancel={() => onAdding(false)} onSave={(c, t) => onAdd(c, t, pin.x, pin.y)} />}
    </section>
  )
}

function Tool({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return <button aria-label={label} title={label} onClick={onClick} className="grid size-7 place-items-center rounded hover:bg-raised">{children}</button>
}

function AddForm({ onSave, onCancel }: { onSave: (c: Category, tag: string) => Promise<void>; onCancel: () => void }) {
  const [category, setCategory] = useState<Category>('instrument')
  const [tag, setTag] = useState('')
  const [busy, setBusy] = useState(false)
  return (
    <form data-ui className="absolute bottom-14 left-3 flex w-72 flex-col gap-3 rounded-md bg-hull p-3 shadow-xl"
      onSubmit={async (e) => { e.preventDefault(); setBusy(true); await onSave(category, tag.trim()); setBusy(false) }}
      onKeyDown={(e) => { if (e.key === 'Escape') onCancel() }}>
      <label className="grid gap-1 text-xs text-dim">List
        <select value={category} onChange={(e) => setCategory(e.target.value as Category)} className="rounded border border-rule bg-panel px-2 py-1.5 text-sm text-ink">
          <option value="instrument">Instruments</option><option value="line">Lines</option><option value="valve">Valves</option><option value="equipment">Equipment</option><option value="nozzle">Nozzles</option>
        </select>
      </label>
      <label className="grid gap-1 text-xs text-dim">Tag
        <input autoFocus required value={tag} onChange={(e) => setTag(e.target.value)} className="rounded border border-rule bg-panel px-2 py-1.5 font-mono text-sm text-ink" />
      </label>
      <div className="flex justify-end gap-2">
        <button type="button" onClick={onCancel} className="rounded px-3 py-1.5 text-dim hover:text-ink">Cancel</button>
        <button disabled={busy || !tag.trim()} className="rounded bg-ink px-3 py-1.5 font-bold text-hull">Add item</button>
      </div>
    </form>
  )
}
