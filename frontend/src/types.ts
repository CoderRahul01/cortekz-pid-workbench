export type Category = 'instrument' | 'line' | 'valve' | 'equipment' | 'nozzle'
export type Review = 'pending' | 'approved' | 'rejected'
export type Box = [number, number, number, number]

export interface Item {
  id: string
  category: Category
  tag: string
  data: Record<string, string>
  locations: Box[]
  approximate: number
  confidence: 'high' | 'medium' | 'low'
  confidence_reason: string
  source_text: string[]
  origin: 'ai' | 'audit' | 'text' | 'manual'
  review_status: Review
  engineer_note: string
  edited: number
}

export interface Finding {
  id: string
  code: string
  severity: 'high' | 'medium' | 'low'
  title: string
  detail: string
  tags: string[]
  locations: Box[]
}

export interface SheetSummary {
  id: string
  name: string
  status: 'processing' | 'ready' | 'failed'
  error: string | null
  items: number
  approved: number
}

export interface Sheet {
  id: string
  name: string
  status: SheetSummary['status']
  error: string | null
  text_source: string | null
  plan: Record<string, string>
  warnings: string[]
  items: Item[]
  qa: Finding[]
  report: Partial<Report>
  cost_usd: number
  tokens: number
}

/** What each step of the reading actually did, for the Read screen. */
export interface Report { ai: 'none' | 'partial' | 'full'; labels: number; areas: [number, number]; leftover: number; added: number; planned: boolean }
export interface AiStatus { ready: boolean; problem: string | null; spent_usd: number; budget_usd: number }
export interface Progress { stage: string; message: string; progress: number }
export interface Answer { answer: string; tags: string[]; verified: boolean; tools: string[] }

export type Layer = 'instrument' | 'line' | 'valve' | 'equipment' | 'flag'
export const layerOf = (c: Category): Layer => (c === 'nozzle' ? 'equipment' : c)

/** Same comparison the server uses, so chat citations find their rows. */
export const normalize = (tag: string) => tag.toUpperCase().replace(/[^A-Z0-9/]/g, '')
