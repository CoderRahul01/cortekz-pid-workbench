import { Download } from 'lucide-react'
import { useState } from 'react'
import type { Sheet } from './types'

/** Step 3: say exactly what the file will contain before downloading it. */
export function Export({ sheet, onReview }: { sheet: Sheet; onReview: () => void }) {
  const [rejected, setRejected] = useState(false)
  const count = (s: string) => sheet.items.filter((i) => i.review_status === s).length
  const pending = count('pending')
  const rows: [string, number, string][] = [
    ['Approved', count('approved'), 'Included'],
    ['Not checked', pending, 'Included, and marked “pending” in the file'],
    ['Rejected', count('rejected'), rejected ? 'On a separate audit sheet' : 'Left out'],
  ]
  return (
    <div className="min-h-0 flex-1 overflow-auto">
      <div className="mx-auto grid max-w-xl gap-6 px-6 py-7">
        <header>
          <h2 className="text-xl font-bold">{pending ? 'Export a working copy' : 'Ready to export'}</h2>
          <p className="mt-1 text-dim">One Excel file with a tab for each list, plus an overview and the drawing issues.</p>
        </header>
        <table className="w-full text-left">
          <tbody>{rows.map(([name, n, what]) => (
            <tr key={name} className="border-t border-rule last:border-b"><th className="py-3 font-normal">{name}</th><td className="px-4 text-right font-mono text-base tabular-nums">{n}</td><td className="text-dim">{what}</td></tr>
          ))}</tbody>
        </table>
        <label className="flex items-center gap-2"><input type="checkbox" checked={rejected} onChange={(e) => setRejected(e.target.checked)} className="size-4 accent-marker" />Add rejected rows on an audit sheet</label>
        <div className="flex flex-wrap items-center gap-3">
          <a href={`/api/sheets/${sheet.id}/export.xlsx${rejected ? '?include_rejected=true' : ''}`} className="flex items-center gap-2 rounded bg-marker px-5 py-2.5 font-bold text-hull hover:brightness-105"><Download size={16} />Download Excel</a>
          {pending > 0 && <button onClick={onReview} className="px-3 py-2.5 text-dim underline underline-offset-2 hover:text-ink">Check the {pending} remaining rows first</button>}
        </div>
      </div>
    </div>
  )
}
