import { SendHorizontal } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from './api'
import type { AiStatus } from './types'

const LOOKED: Record<string, string> = { search_engineering_items: 'the lists', get_sheet_summary_and_nozzles: 'the sheet summary', get_qa_findings: 'the drawing issues', trace_connections: 'connections', inspect_drawing_region: 'the drawing itself' }
export interface Message { tools?: string[]; role: 'user' | 'assistant'; content: string; verified?: boolean; failed?: boolean }
const STARTERS = ['Which relief valves have no set pressure?', 'List the shutdown valves and their fail positions', 'Which values are still TBA?', 'What does this sheet show?']

export function Chat({ sheetId, messages, setMessages, onTag, ai, onCheckAi }: {
  ai: AiStatus | null; onCheckAi: () => void
  sheetId: string; messages: Message[]; setMessages: React.Dispatch<React.SetStateAction<Message[]>>; onTag: (tag: string) => void
}) {
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [messages, busy])

  const ask = async (question: string) => {
    if (!question.trim() || busy) return
    const history = messages.filter((m) => !m.failed).map(({ role, content }) => ({ role, content }))
    setText('')
    setBusy(true)
    setMessages((m) => [...m, { role: 'user', content: question }])
    try {
      const r = await api.chat(sheetId, question, history)
      setMessages((m) => [...m, { role: 'assistant', content: r.answer, verified: r.verified, tools: r.tools }])
    } catch (e) {
      // Drop the failed pair from history so the next question starts clean.
      setMessages((m) => [...m.slice(0, -1), { role: 'user', content: question, failed: true }, { role: 'assistant', content: (e as Error).message, failed: true }])
    }
    setBusy(false)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-4 overflow-auto p-4" aria-live="polite">
        {!messages.length && (
          <div className="mx-auto max-w-sm pt-8">
            <h2 className="text-base font-bold">Ask about this drawing</h2>
            <p className="mt-1 text-dim">Answers come only from the lists and the drawing. Click a tag in an answer to see it.</p>
            {ai && !ai.ready && <p className="mt-3 rounded-lg border border-line/50 bg-line/10 p-3">Asking needs Claude, which isn't available: {ai.problem}. <button onClick={onCheckAi} className="font-bold underline underline-offset-2">Check connection</button></p>}
            <div className="mt-4 grid gap-2">{STARTERS.map((s) => <button key={s} disabled={!ai?.ready} onClick={() => ask(s)} className="rounded border border-rule px-3 py-2 text-left hover:bg-raised">{s}</button>)}</div>
          </div>
        )}
        {messages.map((m, n) => m.role === 'user'
          ? <p key={n} className="ml-auto w-fit max-w-[85%] rounded-lg bg-raised px-3 py-2">{m.content}</p>
          : (
            <div key={n} className="max-w-[95%]">
              <div className={`leading-relaxed whitespace-pre-wrap ${m.failed ? 'text-flag' : ''}`}>{render(m.content, onTag)}</div>
              {m.tools && m.tools.length > 0 && <p className="mt-1 text-xs text-dim">Looked at {[...new Set(m.tools.map((t) => LOOKED[t] ?? t))].join(', ')}</p>}
              {m.verified === false && <p className="mt-1 text-xs text-flag">Part of this answer couldn't be matched to the lists. Check it against the drawing.</p>}
            </div>
          ))}
        {busy && <p className="text-dim">Checking the lists…</p>}
        <div ref={end} />
      </div>
      <form className="flex gap-2 border-t border-rule p-3" onSubmit={(e) => { e.preventDefault(); ask(text) }}>
        <input aria-label="Question" value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask about a tag, line or loop" className="flex-1 rounded border border-rule bg-hull px-3 py-2 placeholder:text-dim" />
        <button aria-label="Ask" disabled={busy || !text.trim() || !ai?.ready} className="rounded bg-ink px-3 text-hull"><SendHorizontal size={16} /></button>
      </form>
    </div>
  )
}

function render(text: string, onTag: (t: string) => void) {
  return text.split(/(\[\[.+?\]\]|\*\*.+?\*\*)/).map((part, n) => {
    if (part.startsWith('[[')) {
      const tag = part.slice(2, -2)
      return <button key={n} onClick={() => onTag(tag)} className="mx-0.5 rounded-sm bg-raised px-1.5 font-mono text-xs text-ink underline decoration-instrument underline-offset-2 hover:bg-rule">{tag}</button>
    }
    return part.startsWith('**') ? <strong key={n}>{part.slice(2, -2)}</strong> : part
  })
}
