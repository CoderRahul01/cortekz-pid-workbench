import { Check, TriangleAlert, Upload as UploadIcon } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, type Patch } from './api'
import { Chat, type Message } from './Chat'
import { Export } from './Export'
import { Evidence, Lists, matches, type Column, type Filter } from './Lists'
import { Read } from './Read'
import { normalize, type AiStatus, type Box, type Category, type Finding, type Item, type Layer, type Progress, type Review, type Sheet, type SheetSummary } from './types'
import { Upload } from './Upload'
import { Viewer } from './Viewer'

type Tab = 'instrument' | 'line' | 'valve' | 'equipment' | 'qa' | 'chat'
const TABS: [Tab, string][] = [['instrument', 'Instruments'], ['line', 'Lines'], ['valve', 'Valves'], ['equipment', 'Equipment'], ['qa', 'Issues'], ['chat', 'Ask']]
const COLUMNS: Record<'instrument' | 'line' | 'valve' | 'equipment', Column[]> = {
  instrument: [['function', 'Function', '9rem'], ['mounting_location', 'Location', '7rem'], ['connected_to', 'Connected to', '8rem']],
  line: [['size', 'Size', '4rem'], ['from_location', 'From', '8rem'], ['to_location', 'To', '8rem']],
  valve: [['valve_type', 'Type', '7rem'], ['size', 'Size', '4rem'], ['fail_position', 'Fail', '4rem'], ['special_requirements', 'Special', '7rem']],
  equipment: [['name', 'Name', '8rem'], ['size', 'Size', '4rem'], ['service', 'Service', '10rem']],
}
type Step = 'read' | 'review' | 'export'
const STEPS: [Step, string][] = [['read', 'Read'], ['review', 'Review'], ['export', 'Export']]
const RISK = { low: 0, medium: 1, high: 2 }
const tabOf = (c: Category): keyof typeof COLUMNS => (c === 'nozzle' ? 'equipment' : c)

export default function App() {
  const [sheets, setSheets] = useState<SheetSummary[]>([])
  const [sheetId, setSheetId] = useState<string | null>(null)
  const [sheet, setSheet] = useState<Sheet | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [tab, setTab] = useState<Tab>('instrument')
  const [filter, setFilter] = useState<Filter>('pending')
  const [step, setStep] = useState<Step>('read')
  const [ai, setAi] = useState<AiStatus | null>(null)
  const [done, setDone] = useState<{ text: string; undo: () => void } | null>(null)
  const lastUndo = useRef<(() => void) | null>(null) // U still works after the message has gone
  useEffect(() => { if (done) lastUndo.current = done.undo }, [done])
  useEffect(() => { lastUndo.current = null }, [sheetId])
  const [query, setQuery] = useState('')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [finding, setFinding] = useState<Finding | null>(null)
  const [focus, setFocus] = useState<{ boxes: Box[]; key: number } | null>(null)
  const [adding, setAdding] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [messages, setMessages] = useState<Message[]>([])
  const [error, setError] = useState('')
  const saving = useRef(0)
  const current = useRef<string | null>(null)
  current.current = sheetId

  const fail = (e: unknown) => setError((e as Error).message)
  const refreshSheets = useCallback(async () => { const s = await api.sheets(); setSheets(s); return s }, [])
  const load = useCallback(async (id: string) => {
    const s = await api.sheet(id)
    if (current.current === id && !saving.current) setSheet(s) // never overwrite an edit still being saved
    return s
  }, [])

  useEffect(() => { refreshSheets().then((s) => setSheetId((id) => id ?? s.at(-1)?.id ?? null)).catch(fail) }, [refreshSheets])
  useEffect(() => {
    setSheet(null); setSelectedId(null); setFinding(null); setFocus(null); setMessages([]); setAdding(false); setProgress(null); setQuery(''); setFilter('pending'); setDone(null)
    if (sheetId) load(sheetId).then((s) => setStep(s.status === 'ready' && s.items.some((i) => i.review_status !== 'pending') ? 'review' : 'read')).catch(fail)
  }, [sheetId, load])

  const checkAi = useCallback((fresh = false) => api.ai(fresh).then(setAi).catch(() => setAi(null)), [])
  useEffect(() => {
    checkAi()
    const timer = setInterval(checkAi, 30_000)
    return () => clearInterval(timer)
  }, [checkAi])
  useEffect(() => {
    if (!done) return
    const timer = setTimeout(() => setDone(null), 6000)
    return () => clearTimeout(timer)
  }, [done])

  const processing = sheet?.status === 'processing'
  useEffect(() => {
    if (!sheetId || !processing) return
    const events = new EventSource(`/api/sheets/${sheetId}/events`)
    events.onmessage = (m) => {
      const p: Progress = JSON.parse(m.data)
      setProgress(p)
      if (p.stage === 'done' || p.stage === 'failed') {
        events.close()
        load(sheetId).then(refreshSheets).then(() => checkAi()).catch(fail)
      }
    }
    return () => events.close()
  }, [sheetId, processing, load, refreshSheets, checkAi])

  const items = useMemo(() => sheet?.items ?? [], [sheet])
  const list = tab === 'qa' || tab === 'chat' ? null : tab
  const inTab = useMemo(() => items.filter((i) => tabOf(i.category) === list), [items, list])
  const rows = useMemo(() => {
    const words = query.toLowerCase().split(/\s+/).filter(Boolean)
    const hits = inTab.filter((i) => matches(i, filter) && words.every((w) => `${i.tag} ${Object.values(i.data).join(' ')}`.toLowerCase().includes(w)))
    // While checking, the least certain rows come first.
    return filter === 'pending' ? hits.toSorted((a, b) => RISK[a.confidence] - RISK[b.confidence]) : hits
  }, [inTab, filter, query])
  const selected = items.find((i) => i.id === selectedId) ?? null

  const fly = (boxes: Box[]) => setFocus((f) => ({ boxes, key: (f?.key ?? 0) + 1 }))
  const select = useCallback((i: Item) => {
    setFinding(null)
    setSelectedId(i.id)
    if (i.locations.length) fly([i.locations[0]])
  }, [])
  const open = (i: Item) => { setStep('review'); setTab(tabOf(i.category)); if (!matches(i, filter)) setFilter('all'); setQuery(''); select(i) }
  const openTag = (tag: string) => { const i = items.find((x) => normalize(x.tag) === normalize(tag)); if (i) open(i) }

  const patch = useCallback(async (item: Item, p: Patch) => {
    const id = current.current!
    saving.current++
    setError('')
    setSheet((s) => s && { ...s, items: s.items.map((i) => (i.id === item.id ? { ...i, ...p, data: { ...i.data, ...p.data } } : i)) })
    try { await api.patch(item.id, p) } catch (e) { fail(e) }
    saving.current--
    if (!saving.current) load(id).catch(fail) // checks depend on the rows, so read both back
  }, [load])
  const review = useCallback((item: Item, status: Review) => {
    if (status !== 'pending' && item.id === selectedId) {
      const n = rows.findIndex((r) => r.id === item.id)
      const next = [...rows.slice(n + 1), ...rows.slice(0, n)].find((r) => r.review_status === 'pending')
      if (next) select(next)
      else setSelectedId(null)
    }
    if (status !== 'pending') setDone({ text: `${item.tag} ${status}`, undo: () => { patch(item, { review_status: item.review_status }); open(item) } })
    patch(item, { review_status: status })
  }, [rows, selectedId, select, patch])

  const approveAll = async (group: Item[]) => {
    const id = sheetId!, ids = group.map((i) => i.id)
    try {
      await api.reviewMany(id, ids, 'approved')
      setSelectedId(null)
      await load(id)
      setDone({ text: `${ids.length} rows approved`, undo: () => api.reviewMany(id, ids, 'pending').then(() => load(id)).catch(fail) })
    } catch (e) { fail(e) }
  }

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || (e.target as Element).closest('input,select,textarea,dialog')) return
      if (e.key === 'Escape') { setSelectedId(null); setFinding(null); setAdding(false); return }
      if (!list || step !== 'review') return
      if (e.key === '/') { e.preventDefault(); document.getElementById('search')?.focus(); return }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        const n = rows.findIndex((r) => r.id === selectedId)
        const next = rows[n < 0 ? 0 : Math.min(rows.length - 1, Math.max(0, n + (e.key === 'ArrowDown' ? 1 : -1)))]
        if (next) select(next)
        return
      }
      const status = ({ a: 'approved', r: 'rejected', u: 'pending' } as Record<string, Review>)[e.key.toLowerCase()]
      // Deciding a row opens the next one, so U normally means the decision just made.
      if (status === 'pending' && selected?.review_status !== 'approved' && selected?.review_status !== 'rejected') {
        lastUndo.current?.()
        lastUndo.current = null
        setDone(null)
      } else if (status && selected) review(selected, status)
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [list, step, rows, selected, selectedId, select, review])

  const extractAgain = async () => {
    if (!sheetId) return
    try { await api.extract(sheetId); lastUndo.current = null; setProgress(null); setSelectedId(null); setStep('read'); await load(sheetId) } catch (e) { fail(e) }
  }
  const live = items.filter((i) => i.review_status !== 'rejected')
  const approved = live.filter((i) => i.review_status === 'approved').length
  const left = live.length - approved
  const toCheck = (t: Tab) => items.filter((i) => tabOf(i.category) === t && i.review_status === 'pending').length
  const goTo = (t: Tab) => { setStep('review'); setTab(t); setFilter('pending'); setQuery(''); setFinding(null); setSelectedId(null) }
  const nextTab = TABS.find(([t]) => t !== tab && t !== 'qa' && t !== 'chat' && toCheck(t) > 0)
  const next = nextTab ? { label: `Check ${nextTab[1].toLowerCase()}, ${toCheck(nextTab[0])} left`, count: toCheck(nextTab[0]), open: () => goTo(nextTab[0]) }
    : { label: 'Go to export', count: 0, open: () => setStep('export') }
  const hasImage = sheet && (sheet.status === 'ready' || (progress && progress.progress >= 0.1 && progress.stage !== 'failed'))

  return (
    <div className="grid h-full grid-rows-[auto_1fr]">
      <header className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-rule bg-hull px-4 py-2.5">
        <h1 className="flex items-center gap-2 text-[15px] font-bold">
          <svg viewBox="0 0 24 24" className="size-6" aria-hidden="true"><rect x="1" y="1" width="22" height="22" fill="var(--color-marker)" /><g fill="none" stroke="var(--color-hull)" strokeWidth="1.8"><circle cx="12" cy="12" r="8" /><path d="M4 12h16" /></g></svg>
          P&ID Workbench
        </h1>
        <select aria-label="Sheet" value={sheetId ?? ''} onChange={(e) => setSheetId(e.target.value)} className="max-w-56 rounded border border-rule bg-panel px-2 py-1.5">
          {!sheets.length && <option value="">No sheets yet</option>}
          {sheets.map((s) => <option key={s.id} value={s.id}>{s.name}{s.status === 'processing' ? ' (reading)' : s.status === 'failed' ? ' (failed)' : ''}</option>)}
        </select>
        <button onClick={() => setUploading(true)} className="flex items-center gap-1.5 rounded border border-rule px-3 py-1.5 hover:bg-raised"><UploadIcon size={14} />Upload P&ID</button>
        {sheet && (
          <nav aria-label="Steps" className="mx-auto flex items-center max-lg:order-last max-lg:mx-0 max-lg:w-full max-lg:justify-center">
            {STEPS.map(([s, name], n) => {
              const finished = s === 'read' ? sheet.status === 'ready' && sheet.report.ai === 'full' : s === 'review' && live.length > 0 && left === 0
              return (
                <div key={s} className="flex items-center">
                  {n > 0 && <span className="h-px w-6 bg-rule" />}
                  <button aria-current={step === s ? 'step' : undefined} disabled={s !== 'read' && sheet.status !== 'ready'} onClick={() => setStep(s)}
                    className={`flex items-center gap-2 rounded-full py-1 pr-3.5 pl-1 ${step === s ? 'bg-raised font-bold' : 'text-dim enabled:hover:text-ink'}`}>
                    <span className={`grid size-6 place-items-center rounded-full text-xs ${finished ? 'bg-marker text-hull' : step === s ? 'bg-ink text-hull' : 'border border-rule'}`}>{finished ? <Check size={13} strokeWidth={3.5} /> : n + 1}</span>
                    {name}{s === 'review' && live.length > 0 && <span className="font-normal text-dim tabular-nums">{approved} / {live.length}</span>}
                  </button>
                </div>
              )
            })}
          </nav>
        )}
        <button onClick={() => checkAi(true)} title={`${ai?.ready ? 'Claude is ready' : `Claude isn't available: ${ai?.problem ?? 'checking'}`}. ${sheet?.tokens.toLocaleString('en') ?? 0} tokens used on this sheet. $${(ai?.spent_usd ?? 0).toFixed(2)} of $${(ai?.budget_usd ?? 0).toFixed(0)} spent in total. Click to check again.`}
          className="flex items-center gap-2 rounded px-2 py-1.5 text-dim hover:bg-raised hover:text-ink">
          <span className={`size-2 rounded-full ${ai?.ready ? 'bg-valve' : 'bg-flag'}`} />{ai?.ready ? 'Claude connected' : 'Claude offline'}
          {sheet && <span className="text-ink tabular-nums">${sheet.cost_usd.toFixed(2)}</span>}
        </button>
      </header>

      <main className="grid min-h-0 grid-cols-[minmax(0,58fr)_minmax(0,42fr)] max-lg:grid-cols-1 max-lg:grid-rows-[45%_55%]">
        {hasImage ? (
          <Viewer key={sheet.id} src={`/api/sheets/${sheet.id}/image`} items={items} findings={sheet.qa} selected={selected} focus={focus} flagged={finding?.locations ?? []} active={step === 'review' ? (list as Layer | null) : null}
            adding={adding} onAdding={setAdding} onSelect={open}
            onAdd={async (category, tag, x, y) => {
              try {
                const made = await api.add(sheet.id, { category, tag, x, y })
                await load(sheet.id)
                setAdding(false); setStep('review'); setTab(tabOf(category)); setFilter('all'); setQuery(''); setSelectedId(made.id)
              } catch (e) { fail(e) }
            }} />
        ) : <div className="grid place-items-center bg-desk p-6 text-center text-hull">{sheets.length ? (sheet?.status === 'failed' ? 'This drawing could not be shown.' : 'Opening the drawing…') : 'Upload a P&ID to begin.'}</div>}

        <section aria-label="Engineering lists" className="relative flex min-h-0 min-w-0 flex-col border-l border-rule bg-panel">
          {error && <p role="alert" className="flex items-center gap-2 bg-flag px-3 py-2 text-hull"><TriangleAlert size={15} className="shrink-0" /><span className="flex-1">{error}</span><button className="font-bold" onClick={() => setError('')}>Dismiss</button></p>}
          {sheet?.status === 'failed' ? (
              <div className="m-auto max-w-sm p-6 text-center"><h2 className="text-base font-bold">This sheet couldn't be read</h2><p className="mt-1 text-dim">{sheet.error}</p><button onClick={extractAgain} className="mt-4 rounded bg-ink px-4 py-2 font-bold text-hull">Try again</button></div>
            ) : sheet && (processing || step === 'read') ? <Read sheet={sheet} progress={progress} ai={ai} onRead={extractAgain} onCheckAi={() => checkAi(true)} onReview={() => (nextTab && !toCheck(tab) ? goTo(nextTab[0]) : goTo(list ?? 'instrument'))} onIssues={() => goTo('qa')} />
            : sheet && step === 'export' ? <Export sheet={sheet} onReview={() => goTo(nextTab && !toCheck(tab) ? nextTab[0] : list ?? 'instrument')} />
            : sheet && <>
              {sheet.report.ai !== 'full' && <button onClick={() => setStep('read')} className="flex items-center gap-2 border-b border-rule bg-line/10 px-3 py-1.5 text-left text-xs"><TriangleAlert size={13} className="shrink-0 text-line" />{sheet.report.ai === 'partial' ? 'Claude read only part of this sheet.' : "Claude hasn't checked these rows yet."}<span className="underline underline-offset-2">Why?</span></button>}
              <div role="tablist" aria-label="Lists" className="flex overflow-x-auto border-b border-rule">
                {TABS.map(([t, name]) => {
                  const count = t === 'chat' ? null : t === 'qa' ? sheet.qa.length : toCheck(t)
                  const clear = t !== 'qa' && count === 0 && items.some((i) => tabOf(i.category) === t)
                  return (
                    <button key={t} role="tab" aria-selected={tab === t} onClick={() => goTo(t)}
                      className={`shrink-0 border-b-2 px-3 py-2.5 ${tab === t ? 'border-marker text-ink' : 'border-transparent text-dim hover:text-ink'}`}>
                      {name}{clear ? <Check size={13} strokeWidth={3.5} className="ml-1.5 inline text-marker" aria-label="checked" /> : count !== null && <span title={t === 'qa' ? undefined : 'Left to check'} className={`ml-1.5 text-xs tabular-nums ${t === 'qa' && count ? 'text-flag' : 'text-dim'}`}>{count}</span>}
                    </button>
                  )
                })}
              </div>
              {list && <Lists rows={rows} all={inTab} columns={COLUMNS[list]} filter={filter} onFilter={setFilter} query={query} onQuery={setQuery} selected={selected} onSelect={select} onPatch={patch} onReview={review} onApproveAll={approveAll} next={next} />}
              {list && selected && <Evidence key={selected.id} item={selected} sheetId={sheet.id} fields={COLUMNS[list].map(([k]) => k).filter((k) => selected.category !== 'nozzle' || k !== 'name')} onPatch={patch} onReview={review} onLocate={(n) => fly([selected.locations[n]])} />}
              {tab === 'qa' && <Issues findings={sheet.qa} active={finding} onOpen={(f) => { setSelectedId(null); setFinding(f); if (f.locations.length) fly(f.locations) }} onTag={openTag} />}
              {tab === 'chat' && <Chat sheetId={sheet.id} messages={messages} setMessages={setMessages} onTag={openTag} ai={ai} onCheckAi={() => checkAi(true)} />}
            </>}
          {done && <div role="status" className="fixed bottom-3 left-[29%] z-20 flex -translate-x-1/2 items-center max-lg:bottom-[57%] max-lg:left-1/2 gap-4 rounded-md bg-ink px-4 py-2 text-hull shadow-xl"><span>{done.text}</span><button onClick={() => { done.undo(); lastUndo.current = null; setDone(null) }} className="font-bold underline underline-offset-2">Undo</button></div>}
        </section>
      </main>
      {uploading && <Upload onClose={() => setUploading(false)} onDone={async (id) => { setUploading(false); await refreshSheets().catch(fail); setSheetId(id) }} />}
    </div>
  )
}

function Issues({ findings, active, onOpen, onTag }: { findings: Finding[]; active: Finding | null; onOpen: (f: Finding) => void; onTag: (t: string) => void }) {
  if (!findings.length) return <p className="p-12 text-center text-dim">The automatic checks found no issues on this sheet.</p>
  return (
    <ul className="min-h-0 flex-1 overflow-auto">
      {findings.map((f) => (
        <li key={f.id} className={`flex gap-3 border-b border-rule/50 px-3 py-2.5 ${active?.id === f.id ? 'bg-raised' : 'hover:bg-raised/50'}`}>
          <button onClick={() => onOpen(f)} className="flex-1 text-left">
            <span className="block font-bold">{f.title}</span>
            <span className="block text-xs text-dim">{f.detail}</span>
          </button>
          <div className="flex shrink-0 flex-col items-end gap-1 text-xs">
            <span className={f.severity === 'high' ? 'font-bold text-flag' : f.severity === 'medium' ? 'text-line' : 'text-dim'}>{{ high: 'High', medium: 'Medium', low: 'Low' }[f.severity]}</span>
            {f.tags.length > 0 && <button onClick={() => onTag(f.tags[0])} className="underline underline-offset-2 hover:text-marker">Open row</button>}
          </div>
        </li>
      ))}
    </ul>
  )
}
