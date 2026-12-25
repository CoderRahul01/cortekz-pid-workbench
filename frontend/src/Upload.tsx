import { FileUp } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from './api'

export function Upload({ onClose, onDone }: { onClose: () => void; onDone: (id: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [page, setPage] = useState(1)
  const [over, setOver] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => { dialog.current?.showModal() }, [])

  const send = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!file) return
    setBusy(true)
    setError('')
    try { onDone(await api.upload(file, page)) } catch (x) { setError((x as Error).message); setBusy(false) }
  }

  return (
    <dialog ref={dialog} onClose={onClose} className="m-auto w-[min(30rem,92vw)] rounded-lg bg-panel p-5 text-ink shadow-2xl backdrop:bg-hull/70">
      <form onSubmit={send} className="grid gap-4">
        <h2 className="text-lg font-bold">Upload a P&ID</h2>
        <label onDragOver={(e) => { e.preventDefault(); setOver(true) }} onDragLeave={() => setOver(false)}
          onDrop={(e) => { e.preventDefault(); setOver(false); setFile(e.dataTransfer.files[0] ?? null) }}
          className={`grid cursor-pointer justify-items-center gap-2 rounded-md border-2 border-dashed px-4 py-9 text-center focus-within:border-marker ${over ? 'border-marker bg-raised' : 'border-rule hover:border-dim'}`}>
          <FileUp size={26} className="text-dim" />
          <span className="max-w-full truncate">{file ? file.name : 'Drop a file here, or click to choose'}</span>
          <span className="text-xs text-dim">PDF, PNG or JPG up to 50 MB. Scans work too.</span>
          <input type="file" accept=".pdf,.png,.jpg,.jpeg" className="sr-only" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </label>
        <label className="flex items-center gap-2 text-dim">Page
          <input type="number" min={1} value={page} onChange={(e) => setPage(Math.max(1, Number(e.target.value)))} className="w-16 rounded border border-rule bg-hull px-2 py-1 text-ink" />
        </label>
        {error && <p role="alert" className="text-flag">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose} className="rounded px-3 py-2 text-dim hover:text-ink">Cancel</button>
          <button disabled={!file || busy} className="rounded bg-ink px-4 py-2 font-bold text-hull">{busy ? 'Uploading…' : 'Extract lists'}</button>
        </div>
      </form>
    </dialog>
  )
}
