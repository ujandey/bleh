import {useState, type FormEvent} from 'react'
import {Download, FileUp, Search, ChevronLeft, ChevronRight, ZoomIn, ZoomOut} from 'lucide-react'
import {api, query, type Document, type Evidence, type Row} from './api'
import {Badge, Empty, ErrorLine, Panel, Table, useData} from './ui'

type Page = {text: string; renderable: boolean; claims: {id: number; parameter: string; raw_value: string; bbox?: number[]}[]; findings: {id: number; title: string}[]}
type Sheet = {sheet: string; sheets: string[]; columns: string[]; grid: {row: number; cells: {ref: string; value: unknown; formula?: string}[]}[]}
type DocDetail = Document & {pages: {page_no: number; label?: string}[]; extraction_summary?: {warnings?: string[]}}

export function Upload({id, refresh}: {id: number; refresh: () => void}) {
  const [busy, setBusy] = useState(false)
  const [results, setResults] = useState<{filename: string; accepted: boolean; error?: string}[]>([])
  const [error, setError] = useState('')
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    setBusy(true); setError('')
    try {
      const data = await api<{results: typeof results}>(`/projects/${id}/documents`, {method: 'POST', body: new FormData(form)})
      setResults(data.results); form.reset(); refresh()
    } catch (err) {setError((err as Error).message)} finally {setBusy(false)}
  }
  return <form className="upload" onSubmit={submit}><label><FileUp size={18}/> Project documents <input aria-label="Project documents" type="file" name="files" multiple required accept=".pdf,.xlsx,.xlsm,.csv,.docx,.pptx,.png,.jpg,.jpeg,.kml,.kmz"/></label><button className="primary" disabled={busy}>{busy ? 'Uploading…' : 'Upload documents'}</button><ErrorLine message={error}/>{results.map(r => <small key={r.filename}>{r.filename} · {r.accepted ? 'Queued' : r.error}</small>)}</form>
}

export function Documents({id, refresh, tick, source, open, openFinding, writable}: {id: number; refresh: () => void; tick: number; source?: Evidence; open: (source: Evidence) => void; openFinding: (id: number) => void; writable: boolean}) {
  const docs = useData<Document[]>(`/projects/${id}/documents`, tick, true)
  const queue = useData<(Row & {id: number; document_id: number; page_no?: number; bbox?: number[]; status: string})[]>(`/projects/${id}/review-queue`, tick)
  const [error, setError] = useState('')
  async function action(path: string, body?: unknown) {
    try {await api(path, {method:'POST', body: body ? JSON.stringify(body) : undefined}); refresh()}
    catch (err) {setError((err as Error).message)}
  }
  return <><ErrorLine message={error || docs.error}/>{writable && <Upload id={id} refresh={refresh}/>}
    {source?.document_id && <Viewer key={JSON.stringify(source)} source={source} openFinding={openFinding}/>}
    <Panel title="Submitted documents">{docs.data?.length ? <Table head={['Document', 'Revision', 'Pages / sheets', 'Imported', 'Status']}>{docs.data.map(d => <tr key={d.id}>
      <td><button className="text-button" onClick={() => open({document_id: d.id, page_no: 1})}>{d.filename}</button><small>{d.doc_type_label} · {d.summary?.claims ?? 0} claims</small></td>
      <td>{d.revision_label || 'Unspecified'}</td><td>{d.page_count}</td><td>{new Date(d.uploaded_at).toLocaleDateString()}</td>
      <td><Badge value={d.status}/>{d.status_message && <small>{d.status_message}</small>}{writable && d.status === 'FAILED' && <button className="secondary" onClick={() => void action(`/documents/${d.id}/reprocess`)}>Retry extraction</button>}</td>
    </tr>)}</Table> : <Empty>{docs.data ? 'Upload PDFs, workbooks or supporting documents to start.' : 'Loading documents…'}</Empty>}</Panel>
    {!!queue.data?.length && <Panel title="Extraction review queue"><Table head={['Source', 'Reason', 'Status', 'Review']}>
      {queue.data.slice(0, 100).map(q => <tr key={q.id}><td><button className="text-button" onClick={() => open(q)}>Open source</button></td><td>{String(q.reason)}<small>{String(q.raw_text ?? '').slice(0, 200)}</small></td><td><Badge value={q.status}/></td><td>{writable && q.status === 'PENDING' && <button className="secondary" onClick={() => void action(`/review-queue/${q.id}`, {status:'VERIFIED'})}>Mark checked</button>}</td></tr>)}</Table></Panel>}
  </>
}

function Viewer({source, openFinding}: {source: Evidence; openFinding: (id: number) => void}) {
  const base = `/documents/${source.document_id}`
  const [page, setPage] = useState(source.page_no || 1)
  const [selectedSheet, setSheet] = useState(source.sheet)
  const [cell, setCell] = useState(source.cell)
  const [zoom, setZoom] = useState(1)
  const [bbox, setBbox] = useState<number[][]>(source.bbox ? [source.bbox] : [])
  const [search, setSearch] = useState('')
  const [term, setTerm] = useState('')
  const doc = useData<DocDetail>(base)
  const spreadsheet = doc.data?.file_format === 'xlsx'
  const sheetName = selectedSheet ?? doc.data?.pages[page - 1]?.label
  const sheet = useData<Sheet>(spreadsheet && sheetName ? base + '/sheet' + query({name: sheetName, cell}) : undefined)
  const details = useData<Page>(doc.data && !spreadsheet && doc.data.page_count > 0 ? base + '/pages/' + page : undefined)
  const hits = useData<{hits: {page_no: number; snippet: string; bboxes: number[][]}[]}>(term ? base + '/search' + query({q: term}) : undefined)
  function go(n: number, boxes: number[][] = []) {setPage(n); setBbox(boxes)}
  return <Panel title={doc.data?.filename || 'Source evidence'} action={<a className="secondary" href={'/api' + base + '/file'}><Download size={16}/> Original file</a>}>
    <ErrorLine message={doc.error || details.error || sheet.error || hits.error}/>
    {!!doc.data?.extraction_summary?.warnings?.length && <div className="inset"><details><summary>Extraction qualifications</summary><ul>{doc.data.extraction_summary.warnings.map((w,i) => <li key={i}>{w}</li>)}</ul></details></div>}
    {source.location_ref && <p className="inset"><strong>{source.location_ref}</strong> {source.excerpt}</p>}
    {spreadsheet && sheet.data && <><div className="toolbar"><label>Worksheet <select value={sheetName} onChange={e => {setSheet(e.target.value); setCell(undefined)}}>{sheet.data.sheets.map(name => <option key={name}>{name}</option>)}</select></label>
      <form onSubmit={e => {e.preventDefault(); setCell(String(new FormData(e.currentTarget).get('cell')).toUpperCase())}}><input name="cell" aria-label="Cell reference" placeholder="A1" pattern="[A-Za-z]{1,3}[1-9][0-9]*" required/><button className="secondary">Go to cell</button></form></div>
      <Table head={['Row', ...sheet.data.columns]}>{sheet.data.grid.map(row => <tr key={row.row}><td>{row.row}</td>{row.cells.map(c => <td key={c.ref} className={c.ref === cell ? 'selected-cell' : ''} title={c.formula || c.ref}>{String(c.value ?? '')}{c.formula && <small>{c.formula}</small>}</td>)}</tr>)}</Table></>}
    {!spreadsheet && doc.data && <><div className="toolbar"><button className="icon" aria-label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}><ChevronLeft size={18}/></button>
      <label>Page <input key={page} aria-label="Page number" type="number" min={1} max={doc.data.page_count} defaultValue={page} onBlur={e => {const n = +e.target.value; if (Number.isInteger(n) && n >= 1 && n <= doc.data!.page_count && n !== page) go(n)}} onKeyDown={e => {if (e.key === 'Enter') e.currentTarget.blur()}}/> of {doc.data.page_count}</label>
      <button className="icon" aria-label="Next page" disabled={page >= doc.data.page_count} onClick={() => go(page + 1)}><ChevronRight size={18}/></button>
      <button className="icon" aria-label="Zoom out" disabled={zoom <= .6} onClick={() => setZoom(z => Math.max(.6, z - .2))}><ZoomOut size={18}/></button>
      <button className="icon" aria-label="Zoom in" disabled={zoom >= 2.4} onClick={() => setZoom(z => Math.min(2.4, z + .2))}><ZoomIn size={18}/></button>
      <form onSubmit={e => {e.preventDefault(); setTerm(search.trim())}}><input aria-label="Search document" placeholder="Search document" value={search} onChange={e => setSearch(e.target.value)} minLength={2} required/><button className="icon" aria-label="Search"><Search size={17}/></button></form></div>
      {hits.data && <div className="search-hits">{hits.data.hits.length ? hits.data.hits.map((h, i) => <button className="text-button" key={i} onClick={() => go(h.page_no, h.bboxes)}>Page {h.page_no} · {h.snippet}</button>) : <span>No text matches.</span>}</div>}
      {details.data?.renderable ? <div className="pdf-canvas"><img alt={`Source page ${page}`} src={'/api' + base + '/pages/' + page + '/image' + query({zoom: zoom.toFixed(2), highlight: bbox.map(b => b.join(',')).join(';') || undefined})}/></div> : details.data && <pre className="json">{details.data.text || 'No extracted text for this page.'}</pre>}
      {details.data && <div className="inset"><h3>Page claims</h3>{details.data.claims.map(c => <button key={c.id} className="text-button source-claim" onClick={() => setBbox(c.bbox ? [c.bbox] : [])}>{c.parameter} · {c.raw_value}</button>)}<h3>Related findings</h3>{details.data.findings.map(f => <button key={f.id} className="text-button source-claim" onClick={() => openFinding(f.id)}>{f.title}</button>)}</div>}</>}
  </Panel>
}
