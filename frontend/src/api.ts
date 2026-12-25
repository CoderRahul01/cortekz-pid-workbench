import type { AiStatus, Answer, Category, Item, Review, Sheet, SheetSummary } from './types'

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let r: Response
  try {
    r = await fetch(`/api${path}`, init)
  } catch {
    throw new Error("Can't reach the server. Check that ./run.sh is still running.")
  }
  if (!r.ok) {
    const body = await r.json().catch(() => null)
    throw new Error(typeof body?.detail === 'string' ? body.detail : `The server returned an error (${r.status}).`)
  }
  return r.status === 204 ? (undefined as T) : r.json()
}

const json = (method: string, body: unknown): RequestInit => ({
  method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})

export type Patch = Partial<Pick<Item, 'tag' | 'data' | 'review_status' | 'engineer_note'>>

export const api = {
  ai: (fresh = false) => call<AiStatus>(`/ai${fresh ? '?fresh=true' : ''}`),
  reviewMany: (sheet: string, ids: string[], review_status: Review) => call<void>(`/sheets/${sheet}/review`, json('POST', { ids, review_status })),
  sheets: () => call<{ sheets: SheetSummary[] }>('/sheets').then((r) => r.sheets),
  sheet: (id: string) => call<Sheet>(`/sheets/${id}`),
  upload(file: File, page: number) {
    const form = new FormData()
    form.append('file', file)
    form.append('page', String(page))
    return call<{ sheet_id: string }>('/sheets/upload', { method: 'POST', body: form }).then((r) => r.sheet_id)
  },
  extract: (id: string) => call(`/sheets/${id}/extract`, { method: 'POST' }),
  patch: (id: string, patch: Patch) => call<Item>(`/items/${id}`, json('PATCH', patch)),
  add: (sheet: string, item: { category: Category; tag: string; x: number; y: number }) => call<Item>(`/sheets/${sheet}/items`, json('POST', item)),
  chat: (sheet: string, question: string, history: { role: string; content: string }[]) => call<Answer>(`/sheets/${sheet}/chat`, json('POST', { question, history })),
}
