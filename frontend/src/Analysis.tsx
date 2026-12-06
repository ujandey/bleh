import {useState} from 'react'
import {api, count, label, query, type Claim, type Comparison, type Detail, type Evidence, type Finding, type Graph, type Node, type Row} from './api'
import {Badge, Empty, ErrorLine, EvidenceButton, FindingsTable, Json, Modal, Panel, Table, useData} from './ui'

type Navigation = {open: (id: number) => void; source: (e: Evidence) => void}
type Props = Navigation & {base: string; tick: number}
const statuses = ['NEW', 'UNDER_REVIEW', 'CONFIRMED', 'REJECTED', 'NEEDS_MORE_EVIDENCE', 'RESOLVED']
const severities = ['CRITICAL', 'MAJOR', 'MINOR', 'ADVISORY']

export function FindingDialog({id, close, source, writable, refresh}: {id: number; close: () => void; source: Navigation['source']; writable: boolean; refresh: () => void}) {
  const [tick, setTick] = useState(0)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const data = useData<Detail>('/findings/' + id, tick)
  const f = data.data
  return <Modal title={f?.code || 'Audit observation'} close={close}><ErrorLine message={error || data.error}/>{f && <div className="dialog-body">
    <div className="row"><Badge value={f.severity}/><Badge value={f.reviewer_status}/><span>{f.class_label}</span></div>
    <h2>{f.title}</h2><p>{f.description}</p><h3>Why it was flagged</h3><p>{f.why_flagged}</p>
    <h3>Source evidence</h3>{f.evidence.map((e, i) => <article key={i} className="evidence"><strong>{e.document || e.role}</strong><EvidenceButton source={e} open={source}/>{e.excerpt && <p>{e.excerpt}</p>}</article>)}
    {f.conflicting_values != null && <details open><summary>Extracted and expected values</summary><Json value={f.conflicting_values}/></details>}
    {f.calculation != null && <details><summary>Calculation and tolerances</summary><Json value={f.calculation}/></details>}
    {f.rule_ref != null && <details><summary>Requirement and verification status</summary><Json value={f.rule_ref}/></details>}
    {!!f.missing_evidence?.length && <p>Evidence to request · {f.missing_evidence.join(', ')}</p>}
    {f.financial_exposure_inr != null && <p>Estimated exposure · INR {count(f.financial_exposure_inr)}</p>}
    <h3>Suggested reviewer action</h3><p>{f.suggested_action}</p>
    {writable && <form key={tick} className="review-form" onSubmit={async e => {
      e.preventDefault(); setWorking(true); setError('')
      try {const body = Object.fromEntries(new FormData(e.currentTarget)); await api('/findings/' + id + '/review', {method:'POST',body:JSON.stringify(body)}); setTick(n => n + 1); refresh()}
      catch (err) {setError((err as Error).message)} finally {setWorking(false)}
    }}><label>Review status<select aria-label="Review status" name="status" defaultValue={f.reviewer_status}>{statuses.map(x => <option value={x} key={x}>{label(x)}</option>)}</select></label><label>Severity<select aria-label="Review severity" name="severity" defaultValue={f.severity}>{severities.map(x => <option key={x}>{x}</option>)}</select></label>
      <label className="wide">Reviewer comment<textarea name="comment" defaultValue={f.reviewer_comment || ''}/></label><label className="wide">Resolution<textarea name="resolution" defaultValue={f.resolution || ''}/></label><button className="primary" disabled={working}>Save decision</button></form>}
    <h3>Review history</h3>{f.decisions.length ? f.decisions.map((d,i) => <p key={i}>{d.reviewer} · {label(d.to)} · {new Date(d.at).toLocaleString()} {d.comment && '· ' + d.comment}</p>) : <p>Awaiting a recorded decision.</p>}
  </div>}</Modal>
}

export function Findings({base, tick, open}: Props) {
  const [search,setSearch] = useState('')
  const [severity,setSeverity] = useState('')
  const [status,setStatus] = useState('')
  const data = useData<Finding[]>(base + '/findings' + query({q:search || undefined, severity:severity || undefined, status:status || undefined}), tick)
  return <Panel title="Review observations"><div className="toolbar"><input aria-label="Search observations" placeholder="Search observations" value={search} onChange={e => setSearch(e.target.value)}/><select aria-label="Severity filter" value={severity} onChange={e => setSeverity(e.target.value)}><option value="">All severities</option>{severities.map(s => <option key={s}>{s}</option>)}</select><select aria-label="Review status filter" value={status} onChange={e => setStatus(e.target.value)}><option value="">All review statuses</option>{statuses.map(s => <option value={s} key={s}>{label(s)}</option>)}</select></div><ErrorLine message={data.error}/><FindingsTable items={data.data || []} open={open}/></Panel>
}

export function Explorer({base,tick,source}: Props) {
  const [search,setSearch] = useState('')
  const [domain,setDomain] = useState('')
  const [sort,setSort] = useState('entity')
  const data = useData<Claim[]>(base + '/claims' + query({domain: domain || undefined, q: search || undefined, limit: 10000}), tick)
  const rows = [...(data.data || [])].sort((a,b) => sort === 'confidence' ? a.confidence-b.confidence : a.entity.localeCompare(b.entity))
  return <Panel title="Extracted engineering claims"><div className="toolbar"><input aria-label="Search claims" placeholder="Search entity or parameter" value={search} onChange={e => setSearch(e.target.value)}/><select aria-label="Engineering domain" value={domain} onChange={e => setDomain(e.target.value)}><option value="">All domains</option>{['project','structures','geometry','pavement','materials','traffic','geotechnical','cost','tolling'].map(d => <option key={d}>{d}</option>)}</select><select aria-label="Sort claims" value={sort} onChange={e => setSort(e.target.value)}><option value="entity">Sort by entity</option><option value="confidence">Lowest extraction score first</option></select></div><ErrorLine message={data.error}/>
    {rows.length ? <><p className="inset">Showing {Math.min(rows.length,250)} of {rows.length} returned claims. Filter by entity or domain to narrow the view.</p><Table head={['Entity / parameter','Normalized value','Extraction','Source']}>{rows.slice(0,250).map(c => <tr key={c.id}><td>{c.entity}<small>{c.parameter_name}</small></td><td>{c.display}<small>Raw · {c.raw_value}</small></td><td>{c.method} · {c.confidence?.toFixed(2)}{c.needs_review && <small>Requires verification</small>}</td><td>{c.document}<small><EvidenceButton source={c} open={source}/></small></td></tr>)}</Table></> : <Empty>No claims in this view.</Empty>}</Panel>
}

export function CrossDoc({base,tick,source,open}: Props) {
  const data = useData<Comparison>(base + '/crossdoc', tick)
  const [mismatches,setMismatches] = useState(false)
  const rows = data.data?.rows.filter(r => !mismatches || r.status !== 'CONSISTENT') || []
  return <Panel title="Source comparison matrix"><div className="toolbar"><label><input type="checkbox" checked={mismatches} onChange={e => setMismatches(e.target.checked)}/> Discrepancies only</label></div><ErrorLine message={data.error}/>
    {rows.length && data.data ? <Table head={['Engineering parameter', ...data.data.columns, 'Result']}>{rows.map(r => <tr key={r.check_key}><td><strong>{r.parameter_name}</strong><small>{r.entity}</small></td>{data.data!.columns.map(col => <td key={col}>{r.cells[col]?.map((s,i) => <div className="cell-source" key={i}><strong>{s.display ?? s.value ?? s.normalized_value ?? '—'}</strong><small><EvidenceButton source={s} open={source}/></small></div>) || '—'}</td>)}<td><Badge value={r.status}/>{r.meci != null && <small>MECI {r.meci.toFixed(2)}</small>}{r.finding && <button className="text-button" onClick={() => open(r.finding!.id)}>{r.finding.code}</button>}</td></tr>)}</Table> : <Empty>Run validation after uploading related documents to compare their claims.</Empty>}</Panel>
}

export function Compliance({base,tick,source,open}: Props) {
  const data = useData<{rules: Row[]; results: (Row & {id:number; status:string; document_id?:number; page?:number; finding_id?:number})[]}>(base + '/compliance',tick)
  return <><ErrorLine message={data.error}/><Panel title="Technical validation">{data.data?.results.length ? <Table head={['Check','Expected','Actual','Result / evidence']}>{data.data.results.map(r => <tr key={r.id}><td>{String(r.subject)}<small>{String(r.rule_key || '')}</small></td><td>{String(r.expected ?? '—')}</td><td>{String(r.actual ?? '—')}</td><td><Badge value={r.status}/><small>{String(r.note || '')}</small>{r.document_id && <EvidenceButton source={{document_id:r.document_id,page_no:r.page}} open={source}/>} {r.finding_id && <button className="text-button" onClick={() => open(r.finding_id!)}>Observation</button>}</td></tr>)}</Table> : <Empty>No technical validation results are available.</Empty>}</Panel>
    <Panel title="Engineering rule library"><div className="inset">{data.data?.rules.map(r => <details key={String(r.rule_key)}><summary>{String(r.title)}</summary><p>{String(r.review_status)}</p><p>{String(r.source_document)} · {String(r.clause_id)}</p><p>{String(r.validation_logic)}</p><Json value={r.versions}/></details>)}</div></Panel></>
}

export function Quantity({base,tick,source,open}: Props) {
  const items = useData<(Row & {id:number; document_id:number; sheet:string; cell_refs?:Record<string,string>; arithmetic_status?:string})[]>(base+'/boq-items',tick)
  const calcs = useData<Row[]>(base+'/calculations',tick)
  const findings = useData<(Finding & {check_family?:string})[]>(base+'/findings',tick)
  return <><ErrorLine message={items.error || calcs.error || findings.error}/><Panel title="Independent quantity reconstruction"><div className="inset">{calcs.data?.length ? calcs.data.map(c => <details key={String(c.id)}><summary>{String(c.title)} · {label(String(c.status))}</summary><p>{String(c.method)}</p><Json value={{result:c.result, assumptions:c.assumptions, qualifications:c.qualifications, missing_inputs:c.missing_inputs, inputs:c.inputs}}/></details>) : <Empty>No reconstruction is available for the submitted inputs.</Empty>}</div></Panel><Panel title="BOQ and reconstruction observations"><FindingsTable open={open} items={(findings.data || []).filter(f => ['boq','boqneg','boqzero','recon','dup','unit','total'].includes(f.check_family || ''))}/></Panel>
  <Panel title="Bill of quantities">{items.data?.length ? <Table head={['Item','Unit','Quantity','Rate','Amount','Arithmetic','Source']}>{items.data.map(i => <tr key={i.id}><td>{String(i.description ?? '')}<small>{String(i.item_no ?? '')}</small></td>{['unit','quantity','rate','amount'].map(k => <td key={k}>{typeof i[k] === 'number' ? count(i[k]) : String(i[k] ?? '—')}</td>)}<td><Badge value={i.arithmetic_status || 'REVIEW REQUIRED'}/><small>{i.computed_amount != null ? 'Computed ' + count(Number(i.computed_amount)) : ''}</small></td><td><EvidenceButton source={{document_id:i.document_id,sheet:i.sheet,cell:i.cell_refs?.amount,location_ref:i.sheet + ' · row ' + i.row}} open={source}/></td></tr>)}</Table> : <Empty>No BOQ line items extracted.</Empty>}</Panel></>
}

export function Integrity({base,tick,open}: Props) {
  const data = useData<{findings: Detail[]; results: Row[]}>(base+'/integrity',tick)
  return <><ErrorLine message={data.error}/><Panel title="Integrity and revision observations"><FindingsTable items={data.data?.findings || []} open={open}/></Panel>{!!data.data?.results.length && <Panel title="Scope and revision checks"><div className="inset">{data.data.results.map((r,i) => <details key={i}><summary>{String(r.subject)} · {label(String(r.status))}</summary><Json value={r.details}/></details>)}</div></Panel>}</>
}

export function GraphView({base,tick,source,open}: Props) {
  const [search,setSearch] = useState('')
  const [focus,setFocus] = useState<string>()
  const [selected,setSelected] = useState<Node>()
  const [depth,setDepth] = useState(1)
  const [edge,setEdge] = useState('')
  const [trace,setTrace] = useState(false)
  const data = useData<Graph>(base + '/graph' + query({focus,depth,max_nodes:24,edge_types:edge || undefined}), tick)
  const matches = useData<Node[]>(search.trim() ? base+'/graph/search'+query({q:search.trim()}) : undefined,tick)
  const paths = useData<Graph>(trace && selected ? base+'/graph/trace'+query({node:selected.id}) : undefined,tick)
  const nodes = [...(data.data?.nodes || [])].sort((a,b) => a.id.localeCompare(b.id))
  const center = focus ?? nodes[0]?.id
  const others = nodes.filter(n => n.id !== center)
  const positions = new Map(nodes.map(n => {
    const k = others.indexOf(n), theta = k / Math.max(1,others.length) * 2*Math.PI
    return [n.id, n.id === center ? [400,245] : [400 + 293*Math.cos(theta),245 + 177*Math.sin(theta)]]
  }))
  function inspect(n: Node) {setSelected(n);setTrace(false)}
  function expand(n: Node) {setFocus(n.id);inspect(n);setSearch('')}
  return <Panel title="Engineering provenance graph"><div className="toolbar"><input aria-label="Search graph" placeholder="Search bridge, chainage or finding ID" value={search} onChange={e => setSearch(e.target.value)}/><select aria-label="Graph depth" value={depth} onChange={e => setDepth(+e.target.value)}>{[1,2,3].map(n => <option key={n} value={n}>{n} hop{n>1?'s':''}</option>)}</select><select aria-label="Relationship filter" value={edge} onChange={e => setEdge(e.target.value)}><option value="">All relationships</option>{['EXTRACTED_FROM','DESCRIBES','SUPPORTS','CONTRADICTS','DERIVED_FROM','GOVERNED_BY','SUPERSEDES','CONTRIBUTES_TO_COST','AFFECTS'].map(s => <option key={s}>{s}</option>)}</select><button className="secondary" onClick={() => {setFocus(undefined);setSelected(undefined);setTrace(false)}}>Reset view</button></div>
    <ErrorLine message={data.error || matches.error || paths.error}/>{matches.data && <div className="search-hits">{matches.data.length ? matches.data.map(n => <button className="text-button" onClick={() => expand(n)} key={n.id}>{n.label} · {n.type}</button>) : 'No matching nodes.'}</div>}
    {nodes.length ? <><p className="inset">{nodes.length} of {count(data.data?.stats?.total_nodes)} nodes · Select a node to inspect it.</p><svg role="group" aria-label="Provenance network" className="graph" viewBox="0 0 800 490">
      <defs><marker id="arrow" viewBox="0 0 10 10" refX="23" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="#8095ab"/></marker></defs>
      {data.data?.edges.map((e,i) => {const [x1,y1] = positions.get(e.source)!, [x2,y2] = positions.get(e.target)!; return <line key={i} x1={x1} y1={y1} x2={x2} y2={y2} markerEnd="url(#arrow)" className={e.type==='CONTRADICTS'?'contradicts':''}><title>{e.type}</title></line>})}
      {nodes.map(n => {const [x,y] = positions.get(n.id)!;return <g key={n.id} transform={`translate(${x} ${y})`} role="button" tabIndex={0} aria-label={n.label} onClick={() => inspect(n)} onKeyDown={e => {if (e.key === 'Enter' || e.key === ' ') {e.preventDefault();inspect(n)}}}><title>{n.type}: {n.label}</title><circle r={n.id === selected?.id ? 11 : 8} className={'node-'+n.type}/><text y={23} textAnchor="middle">{n.label.slice(0,26)}</text></g>})}</svg></> : <Empty>Run validation to build the graph. Search for a specific entity to inspect it.</Empty>}
    {selected && <div className="inset"><h3>{selected.label}</h3><p>{selected.type} · {selected.hidden_neighbours ?? 0} neighbours outside this view</p><div className="row"><button className="secondary" onClick={() => expand(selected)}>Expand around node</button><button className="secondary" onClick={() => setTrace(v => !v)}>Trace downstream</button>{typeof selected.attributes.document_id === 'number' && <EvidenceButton source={{document_id:selected.attributes.document_id,page_no:Number(selected.attributes.page_no || 1)}} open={source}/>} {typeof selected.attributes.finding_id === 'number' && <button className="text-button" onClick={() => open(Number(selected.attributes.finding_id))}>Open observation</button>}</div><details><summary>Node attributes</summary><Json value={selected.attributes}/></details>{trace && paths.data && <><h3>Downstream links</h3>{paths.data.nodes.length ? <ul>{paths.data.nodes.slice(0,50).map(n => <li key={n.id}><button className="text-button" onClick={() => expand(n)}>{n.label}</button></li>)}</ul> : <p>No downstream links were recorded for this node.</p>}</>}</div>}
  </Panel>
}
