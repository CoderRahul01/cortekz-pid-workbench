import { Check, Minus, TriangleAlert } from 'lucide-react'
import type { AiStatus, Progress, Sheet } from './types'

const ORDER = ['read', 'plan', 'tiles', 'audit']
const SOURCE: Record<string, string> = { native: "the PDF's own text", vector: 'the lettering drawn on the sheet', ocr: 'the scanned image' }
type State = 'done' | 'active' | 'waiting' | 'skipped' | 'partial'

/** Step 1: what happened to the drawing, live while it runs and as a record afterwards. */
export function Read({ sheet, progress, ai, onRead, onCheckAi, onReview, onIssues }: {
  sheet: Sheet; progress: Progress | null; ai: AiStatus | null; onRead: () => void; onCheckAi: () => void; onReview: () => void; onIssues: () => void
}) {
  const busy = sheet.status === 'processing'
  const r = sheet.report
  const at = ORDER.indexOf(progress?.stage ?? 'read')
  const live = sheet.items.filter((i) => i.review_status !== 'rejected')
  const pending = live.filter((i) => i.review_status === 'pending')
  const [read, total] = r.areas ?? [0, 0]

  const state = (n: number, after: State): State => (busy ? (n < at ? 'done' : n === at ? 'active' : 'waiting') : after)
  const now = (n: number, during: string, after: string) => (busy ? (n === at && progress ? progress.message : during) : after)
  const steps: [string, State, string][] = [
    ['Read the text', state(0, 'done'), now(0, 'Find every label and where it sits', r.labels ? `Found ${r.labels} labels in ${SOURCE[sheet.text_source ?? ''] ?? 'the drawing'}.` : 'Found the labels on the drawing.')],
    ['Understand the sheet', state(1, r.planned ? 'done' : 'skipped'), now(1, 'Claude works out the tag rules, equipment and nozzles', r.planned ? sheet.plan.tag_conventions || 'Claude worked out the tag rules, equipment and nozzles.' : 'Not done. This needs Claude.')],
    ['Look at each area', state(2, !read ? 'skipped' : read < total ? 'partial' : 'done'), now(2, 'Claude zooms in area by area and lists what it sees', read ? `Claude read ${read} of ${total} areas up close.` : 'Not done. This needs Claude.')],
    ['Check for misses', state(3, r.ai === 'full' ? 'done' : r.ai === 'partial' ? 'partial' : 'skipped'), now(3, 'Labels nobody claimed get a second look', r.ai && r.ai !== 'none' ? (r.leftover ? `${r.leftover} unclaimed labels got a second look, and ${r.added ?? 0} became rows.` : 'Every label that looks like a tag already had a row.') : 'Not done. This needs Claude.')],
  ]
  const levels = [
    ['high', 'High', "Claude's tag matches the text on the drawing", 'var(--color-valve)'],
    ['medium', 'Medium', 'They match, but something is unusual', 'var(--color-line)'],
    ['low', 'Low', r.ai === 'none' ? 'Text only, not seen by Claude' : 'They disagree, or only one of them found it', 'var(--color-flag)'],
  ] as const

  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <div className="mx-auto grid max-w-xl gap-7 px-6 py-7">
        <header>
          <h2 className="text-xl font-bold">{busy ? 'Reading the drawing' : sheet.plan.title || sheet.name}</h2>
          <p className="mt-1 text-dim">{busy ? 'You can look around the drawing while this runs.' : sheet.plan.summary || `${live.length} items found. ${pending.length} still need your check.`}</p>
          {busy && <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-raised"><div className="h-full bg-marker transition-[width] duration-500" style={{ width: `${(progress?.progress ?? 0) * 100}%` }} /></div>}
        </header>

        {!busy && r.ai !== 'full' && (
          <div className="grid gap-3 rounded-lg border border-line/50 bg-line/10 p-4">
            <div className="flex gap-3"><TriangleAlert size={18} className="mt-0.5 shrink-0 text-line" />
              <div>
                <h3 className="font-bold">{r.ai === 'partial' ? 'Claude read only part of this sheet' : "Claude hasn't read this sheet yet"}</h3>
                <p className="mt-0.5 text-dim">{ai?.ready ? 'Claude is connected now. Reading again keeps your edits and decisions.' : `Rows so far come from the drawing's text, so types, connections and equipment are missing. Claude isn't available: ${ai?.problem ?? 'checking the connection'}.`}</p>
              </div>
            </div>
            <button onClick={ai?.ready ? onRead : onCheckAi} className={`ml-7.5 w-fit rounded px-3 py-1.5 font-bold ${ai?.ready ? 'bg-ink text-hull hover:bg-white' : 'border border-rule hover:bg-raised'}`}>{ai?.ready ? 'Read with Claude' : 'Check connection'}</button>
          </div>
        )}

        <section aria-live="polite">
          <h3 className="mb-3 font-bold">{busy ? 'What happens' : 'How it was read'}</h3>
          <ol>
            {steps.map(([name, s, text], n) => (
              <li key={name} className="relative flex gap-3 pb-4 last:pb-0">
                {n < steps.length - 1 && <span className={`absolute top-6 bottom-0 left-[11px] w-0.5 ${s === 'done' ? 'bg-marker/60' : 'bg-rule'}`} />}
                <Dot state={s} />
                <div><p className={s === 'waiting' || s === 'skipped' ? 'text-dim' : 'font-bold'}>{name}</p><p className="text-dim">{text}</p></div>
              </li>
            ))}
          </ol>
          {!busy && sheet.warnings.length > 0 && r.ai !== 'none' && <ul className="mt-3 grid gap-1 text-xs text-line">{sheet.warnings.map((w) => <li key={w}>{w}</li>)}</ul>}
        </section>

        {!busy && live.length > 0 && (
          <section>
            <h3 className="mb-3 font-bold">How sure each row is</h3>
            <div className="flex h-2.5 gap-0.5 overflow-hidden rounded-full">
              {levels.map(([k, , , color]) => { const n = live.filter((i) => i.confidence === k).length; return n > 0 && <span key={k} style={{ flexGrow: n, background: color }} /> })}
            </div>
            <dl className="mt-3 grid grid-cols-[auto_auto_1fr] items-baseline gap-x-3 gap-y-1.5">
              {levels.map(([k, label, meaning, color]) => (
                <div key={k} className="contents">
                  <dt className="flex items-center gap-2"><span className="size-2.5 rounded-full" style={{ background: color }} />{label}</dt>
                  <dd className="text-right font-mono tabular-nums">{live.filter((i) => i.confidence === k).length}</dd>
                  <dd className="text-dim">{meaning}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}

        {!busy && (
          <div className="flex flex-wrap items-center gap-3 border-t border-rule pt-5">
            <button onClick={onReview} className="rounded bg-marker px-5 py-2.5 font-bold text-hull hover:brightness-105">{!pending.length ? 'Open the lists' : pending.length === live.length ? `Start checking ${pending.length} rows` : `Continue, ${pending.length} left to check`}</button>
            {sheet.qa.length > 0 && <button onClick={onIssues} className="rounded px-3 py-2.5 text-dim underline underline-offset-2 hover:text-ink">See {sheet.qa.length} drawing issues</button>}
          </div>
        )}
      </div>
    </div>
  )
}

function Dot({ state }: { state: State }) {
  const look = { done: 'border-marker bg-marker text-hull', active: 'border-marker bg-panel', waiting: 'border-rule bg-panel', skipped: 'border-rule bg-panel text-dim', partial: 'border-line bg-panel text-line' }[state]
  return (
    <span className={`z-10 grid size-6 shrink-0 place-items-center rounded-full border-2 ${look}`}>
      {state === 'done' && <Check size={13} strokeWidth={3.5} />}
      {state === 'active' && <span className="size-2 animate-pulse rounded-full bg-marker" />}
      {(state === 'skipped' || state === 'partial') && <Minus size={12} strokeWidth={3} />}
    </span>
  )
}
