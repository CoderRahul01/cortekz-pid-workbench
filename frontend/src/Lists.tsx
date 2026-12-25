import { Check, ChevronLeft, ChevronRight, RotateCcw, Search, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Patch } from './api'
import { Symbol } from './Symbol'
import type { Item, Review } from './types'

export type Filter = 'all' | 'pending' | 'low' | 'approved' | 'rejected'
export type Column = [key: string, label: string, width: string]
const FILTERS: [Filter, string][] = [['pending', 'To check'], ['low', 'Low confidence'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['all', 'All']]
export const matches = (i: Item, f: Filter) => f === 'all' || (f === 'low' ? i.confidence === 'low' && i.review_status === 'pending' : i.review_status === f)


const READ_BY = { ai: 'Saw it on the drawing', audit: 'Found it on the second look', text: 'Has not looked at it', manual: 'Not involved, an engineer added it' }

interface Props {
  rows: Item[]
  all: Item[]
  columns: Column[]
  filter: Filter
  onFilter: (f: Filter) => void
  query: string
  onQuery: (q: string) => void
  selected: Item | null
  onSelect: (i: Item) => void
  onPatch: (i: Item, p: Patch) => void
  onReview: (i: Item, s: Review) => void
  onApproveAll: (items: Item[]) => void
  /** The next list that still has rows to check. */
  next: { label: string; count: number; open: () => void } | null
}

export function Lists({ rows, all, columns, filter, onFilter, query, onQuery, selected, onSelect, onPatch, onReview, onApproveAll, next }: Props) {
  const body = useRef<HTMLDivElement>(null)
  // A column nobody has filled in is noise; its field is still editable in the details below.
  const used = columns.filter(([k]) => all.some((i) => i.data[k] && i.data[k] !== 'Unknown'))
  const sure = rows.filter((i) => i.review_status === 'pending' && i.confidence === 'high')
  const checked = filter === 'pending' && !query && all.length > 0 && !rows.length
  useEffect(() => {
    body.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' })
  }, [selected?.id, rows])

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-1 gap-y-2 border-b border-rule px-3 py-2">
        {FILTERS.map(([f, label]) => (
          <button key={f} aria-pressed={filter === f} onClick={() => onFilter(f)} className={`rounded px-2 py-1 text-xs ${filter === f ? 'bg-raised text-ink' : 'text-dim hover:text-ink'}`}>
            {label} <span className="font-mono tabular-nums">{all.filter((i) => matches(i, f)).length}</span>
          </button>
        ))}
        <label className="ml-auto flex items-center gap-1.5 rounded border border-rule bg-hull px-2 focus-within:border-dim">
          <Search size={13} className="text-dim" />
          <input id="search" aria-label="Search this list" placeholder="Search ( / )" value={query} onChange={(e) => onQuery(e.target.value)} className="w-28 bg-transparent py-1 text-xs outline-none placeholder:text-dim" />
        </label>
      </div>
      {sure.length > 1 && (
        <div className="flex items-center gap-3 border-b border-rule bg-hull/50 px-3 py-2 text-xs">
          <span className="flex-1 text-dim">{sure.length} tags match the drawing's text exactly. Their other details are Claude's reading only.</span>
          <button onClick={() => onApproveAll(sure)} className="shrink-0 font-bold underline underline-offset-2 hover:text-marker">Approve these {sure.length}</button>
        </div>
      )}
      <div ref={body} className="min-h-0 flex-1 overflow-auto">
        {rows.length > 0 && <table className="w-full border-collapse text-left text-xs">
          <thead className="sticky top-0 z-10 bg-panel text-dim">
            <tr>
              <th className="py-2 pr-2 pl-3 font-normal">Tag</th>
              {used.map(([k, label]) => <th key={k} className="px-2 py-2 font-normal">{label}</th>)}
              <th className="px-2 py-2 font-normal">Confidence</th><th className="py-2 pr-3 pl-2 text-right font-normal">Review</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((i) => {
              const active = i.id === selected?.id
              return (
                <tr key={i.id} aria-selected={active} onClick={() => onSelect(i)} className={`cursor-pointer border-t border-rule/50 ${active ? 'bg-raised' : 'hover:bg-raised/50'} ${i.review_status === 'rejected' ? 'text-dim line-through' : ''}`}>
                  <td className="relative py-1 pr-2 pl-3">
                    {i.review_status === 'approved' && <span className="absolute inset-y-0 left-0 w-1 bg-marker" />}
                    <div className="flex items-center gap-2"><Symbol item={i} />
                      <Cell mono value={i.tag} label={`Tag of ${i.tag}`} onSave={(tag) => tag && onPatch(i, { tag })} />
                    </div>
                  </td>
                  {used.map(([k, label, width]) => (
                    <td key={k} className="px-2 py-1"><Cell width={width} value={i.data[k] ?? ''} label={`${label} of ${i.tag}`} onSave={(v) => onPatch(i, { data: { [k]: v } })} /></td>
                  ))}
                  <td className="px-2 py-1"><Confidence item={i} /></td>
                  <td className="py-1 pr-3 pl-2"><Verdict item={i} onReview={onReview} /></td>
                </tr>
              )
            })}
          </tbody>
        </table>}
        {checked ? (
          <div className="px-6 py-14 text-center">
            <span className="mx-auto grid size-11 place-items-center rounded-full bg-marker text-hull"><Check size={22} strokeWidth={3} /></span>
            <h2 className="mt-3 text-base font-bold">This list is checked</h2>
            {next && <button onClick={next.open} className="mt-4 rounded bg-ink px-4 py-2 font-bold text-hull hover:bg-white">{next.label}</button>}
          </div>
        ) : !rows.length && (
          <p className="px-6 py-12 text-center text-dim">
            {all.length ? 'Nothing matches this filter.' : 'Nothing was found for this list. If you can see one on the drawing, use “Add missed item”.'}
            {all.length > 0 && <button className="ml-2 text-ink underline" onClick={() => { onFilter('all'); onQuery('') }}>Show all</button>}
          </p>
        )}
      </div>
      {!selected && rows.length > 0 && (
        <p className="flex flex-wrap gap-x-4 gap-y-1 border-t border-rule px-3 py-2 text-xs text-dim">
          {[['↑ ↓', 'move'], ['A', 'approve'], ['R', 'reject'], ['U', 'undo'], ['/', 'search']].map(([k, what]) => <span key={k}><kbd className="rounded bg-raised px-1.5 py-0.5 font-mono text-ink">{k}</kbd> {what}</span>)}
          <span>Double-click a cell to edit</span>
        </p>
      )}
    </>
  )
}

function Verdict({ item, onReview }: { item: Item; onReview: Props['onReview'] }) {
  const button = (s: 'approved' | 'rejected', label: string, on: string, icon: React.ReactNode) => (
    <button aria-label={`${label} ${item.tag}`} aria-pressed={item.review_status === s} title={`${label} (${label[0]})`}
      onClick={(e) => { e.stopPropagation(); onReview(item, item.review_status === s ? 'pending' : s) }}
      className={`grid size-6 place-items-center rounded ${item.review_status === s ? on : 'text-dim hover:bg-rule hover:text-ink'}`}>{icon}</button>
  )
  return <div className="flex justify-end gap-1">{button('approved', 'Approve', 'bg-marker text-hull', <Check size={14} strokeWidth={3} />)}{button('rejected', 'Reject', 'bg-flag text-hull', <X size={14} strokeWidth={3} />)}</div>
}

function Confidence({ item }: { item: Item }) {
  const level = { low: 1, medium: 2, high: 3 }[item.confidence]
  return (
    <span className="flex items-center gap-1.5" title={item.confidence_reason}>
      <svg width="14" height="12" aria-hidden="true">
        {[1, 2, 3].map((n) => <rect key={n} x={(n - 1) * 5} y={12 - n * 4} width="3.500" height={n * 4} fill={n <= level ? (level === 1 ? 'var(--color-flag)' : 'var(--color-ink)') : 'var(--color-rule)'} />)}
      </svg>
      <span className="capitalize">{item.confidence}</span>
    </span>
  )
}

function Cell({ value, label, onSave, mono, width }: { value: string; label: string; onSave: (v: string) => void; mono?: boolean; width?: string }) {
  const [editing, setEditing] = useState(false)
  if (editing) {
    return (
      <input autoFocus defaultValue={value} aria-label={label} onClick={(e) => e.stopPropagation()} onFocus={(e) => e.target.select()}
        className={`w-full min-w-24 rounded bg-hull px-1 py-0.5 outline outline-marker ${mono ? 'font-mono' : ''}`}
        onBlur={(e) => { setEditing(false); const v = e.target.value.trim(); if (v !== value) onSave(v) }}
        onKeyDown={(e) => {
          if (e.key === 'Enter') e.currentTarget.blur()
          if (e.key === 'Escape') { e.currentTarget.value = value; e.currentTarget.blur() }
        }} />
    )
  }
  return (
    <span title={value ? `${value}\nDouble-click to edit` : 'Double-click to add'} onDoubleClick={() => setEditing(true)}
      className={`block truncate py-0.5 ${mono ? 'font-mono text-[13px] whitespace-nowrap' : ''} ${value ? '' : 'text-rule'}`} style={{ maxWidth: width }}>{value || '–'}</span>
  )
}

const FIELD_LABELS: Record<string, string> = { fluid_service: 'Service', from_location: 'From', to_location: 'To', visual_evidence: 'What Claude saw', loop_id: 'Loop' }
const label = (k: string) => FIELD_LABELS[k] ?? k.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase())

export function Evidence({ item, sheetId, fields, onPatch, onReview, onLocate }: {
  item: Item; sheetId: string; fields: string[]; onPatch: Props['onPatch']; onReview: Props['onReview']; onLocate: (n: number) => void
}) {
  const [place, setPlace] = useState(0)
  const count = item.locations.length
  const go = (n: number) => { const p = (n + count) % count; setPlace(p); onLocate(p) }
  const shown = [...new Set([...fields, ...Object.keys(item.data)])].filter((k) => k !== 'visual_evidence')
  return (
    <section aria-label={`Evidence for ${item.tag}`} className="flex h-[42%] min-h-60 shrink-0 border-t-2 border-rule bg-hull">
      <div className="flex w-[44%] shrink-0 flex-col">
        {count ? <img src={`/api/sheets/${sheetId}/crop/${item.id}?location=${place}`} alt={`Drawing around ${item.tag}`} className="min-h-0 flex-1 bg-white object-contain" />
          : <p className="grid flex-1 place-items-center p-6 text-center text-dim">No position is known for this item. Find it on the drawing before approving.</p>}
        {count > 1 && (
          <div className="flex items-center justify-center gap-2 py-1 text-xs text-dim">
            <button aria-label="Previous place" onClick={() => go(place - 1)}><ChevronLeft size={16} /></button>
            Place {place + 1} of {count}
            <button aria-label="Next place" onClick={() => go(place + 1)}><ChevronRight size={16} /></button>
          </div>
        )}
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-auto p-3">
          <h2 className="mb-1 flex items-center gap-2 font-mono text-base font-bold break-all"><Symbol item={item} />{item.tag}</h2>
          <dl className="my-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
            <dt className="text-dim">Text on drawing</dt><dd className="font-mono break-all">{[...new Set(item.source_text)].join(', ') || <span className="font-sans text-flag">Not found</span>}</dd>
            <dt className="text-dim">Claude</dt><dd>{READ_BY[item.origin]}{item.edited ? '. Edited by an engineer since' : ''}</dd>
          </dl>
          <p className="flex items-start gap-2 text-xs"><Confidence item={item} /><span className="text-dim">{item.origin === 'text' ? 'Compare the tag with the drawing' : item.confidence_reason}.</span></p>
          {item.data.visual_evidence && <p className="mt-1 text-xs text-dim">What Claude saw: <span className="text-ink">{item.data.visual_evidence}</span></p>}
          <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2">
            {shown.map((k) => <Field key={k} label={label(k)} value={item.data[k] ?? ''} onSave={(v) => onPatch(item, { data: { [k]: v } })} />)}
            <div className="col-span-2"><Field label="Engineer note" value={item.engineer_note} onSave={(v) => onPatch(item, { engineer_note: v })} /></div>
          </div>
        </div>
        <div className="flex gap-2 border-t border-rule p-2">
          {item.review_status === 'pending' ? <>
            <button onClick={() => onReview(item, 'approved')} className="flex flex-1 items-center justify-center gap-2 rounded bg-marker py-1.5 font-bold text-hull hover:brightness-105"><Check size={15} strokeWidth={3} />Approve <kbd className="font-mono font-normal">A</kbd></button>
            <button onClick={() => onReview(item, 'rejected')} className="flex flex-1 items-center justify-center gap-2 rounded border border-rule py-1.5 hover:bg-raised"><X size={15} />Reject <kbd className="font-mono text-dim">R</kbd></button>
          </> : <button onClick={() => onReview(item, 'pending')} className="flex flex-1 items-center justify-center gap-2 rounded border border-rule py-1.5 hover:bg-raised"><RotateCcw size={14} />{item.review_status === 'approved' ? 'Approved' : 'Rejected'}, undo <kbd className="font-mono text-dim">U</kbd></button>}
        </div>
      </div>
    </section>
  )
}

function Field({ label, value, onSave }: { label: string; value: string; onSave: (v: string) => void }) {
  return (
    <label className="grid gap-0.5 text-[11px] text-dim">{label}
      <input key={value} defaultValue={value} className="w-full rounded border border-rule bg-panel px-1.5 py-1 text-xs text-ink"
        onBlur={(e) => { const v = e.target.value.trim(); if (v !== value) onSave(v) }}
        onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); if (e.key === 'Escape') { e.currentTarget.value = value; e.currentTarget.blur() } }} />
    </label>
  )
}
