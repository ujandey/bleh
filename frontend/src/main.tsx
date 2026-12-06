import {useEffect, useState, type FormEvent} from 'react'
import {createRoot} from 'react-dom/client'
import {Activity, ArrowDownToLine, ArrowLeft, ArrowRight, Calculator, ChartNoAxesCombined, ClipboardCheck, FileStack, GitCompareArrows, LayoutDashboard, Network, Plus, Settings2, ShieldCheck, TriangleAlert, Workflow} from 'lucide-react'
import {api, count, type Dashboard, type Evidence, type Project, type Role, type Row, getRole} from './api'
import {Compliance, CrossDoc, Explorer, FindingDialog, Findings, GraphView, Integrity, Quantity} from './Analysis'
import {Documents} from './Documents'
import {Sentinel} from './Sentinel'
import {Badge, Empty, ErrorLine, FindingsTable, Json, Modal, Panel, Table, useData} from './ui'
import './app.css'

const navigation = [
  ['dashboard','Overview', LayoutDashboard], ['documents','Documents', FileStack], ['explorer','Engineering data', ChartNoAxesCombined], ['crossdoc','Cross-document checks', GitCompareArrows], ['compliance','Technical compliance', ClipboardCheck], ['quantity','Quantity & BOQ', Calculator], ['integrity','Integrity & scope', ShieldCheck], ['graph','Provenance graph', Network], ['findings','Findings & review', TriangleAlert], ['report','Audit report', ArrowDownToLine], ['settings','Settings & methodology', Settings2],
] as const
type View = typeof navigation[number][0]
const descriptions: Record<View,string> = {
  dashboard:'Track the review from document intake to evidence and reviewer decisions.', documents:'Upload records, inspect the exact source and review uncertain extraction.', explorer:'Inspect normalized engineering data alongside the values as submitted.', crossdoc:'Compare like-for-like claims across project documents.', compliance:'See the evaluated condition, source and applicability of each rule.', quantity:'Reconcile stated amounts and reconstruct quantities where the inputs support it.', integrity:'Review overlapping scope, missing records, rate vintage and revision changes.', graph:'Follow each finding to its claims, calculations and supporting documents.', findings:'Inspect observations and record independent reviewer decisions.', report:'Export the review record with evidence, methodology and limitations.', settings:'Inspect local processing configuration, audit events and data controls.',
}
function readRoute() {
  const [, id, view] = location.hash.split('/')
  return {id: id ? Number(id) : undefined, view: navigation.some(n => n[0] === view) ? view as View : 'dashboard' as View}
}
function Brand() {return <div className="brand"><div className="brand-icon"><ShieldCheck size={24}/></div><div><strong>RAKSHAK</strong><small>DPR REVIEW WORKSPACE</small></div></div>}

function App() {
  const [route, setRoute] = useState(readRoute)
  const [tick,bump] = useState(0)
  const [role,setRole] = useState<Role>(getRole)
  const [showNew,create] = useState(false)
  const [selected,setSelected] = useState<number>()
  const [evidence,setEvidence] = useState<Evidence>()
  const [message,setMessage] = useState('')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [returnFinding,setReturnFinding] = useState<number>()
  useEffect(() => {const update = () => {setRoute(readRoute()); setMessage(''); setError(''); window.scrollTo(0,0)}; window.addEventListener('hashchange',update); return () => window.removeEventListener('hashchange',update)}, [])
  const refresh = () => bump(n => n+1)
  const projects = useData<Project[]>('/projects',tick,!route.id)
  const base = '/projects/' + route.id
  const summary = useData<Dashboard>(route.id ? base+'/dashboard' : undefined,tick,!!route.id)
  const jobs = useData<{id:number;status:string;type:string;message?:string}[]>(route.id ? base+'/jobs' : undefined,tick,!!route.id)
  const latestJob = jobs.data?.[0]
  const running = jobs.data?.some(j => j.status === 'QUEUED' || j.status === 'RUNNING')
  useEffect(() => {if (latestJob?.status === 'COMPLETED' || latestJob?.status === 'FAILED') bump(n => n+1)}, [latestJob?.id, latestJob?.status])
  const active = projects.data?.find(p => p.id === route.id) || summary.data?.project
  const writable = role !== 'viewer'
  function nav(view: View, project = route.id) {location.hash = '/' + project + '/' + view}
  function source(e: Evidence) {
    if (selected) setReturnFinding(selected)
    setEvidence(e); setSelected(undefined); nav('documents'); window.scrollTo(0,0)
  }
  function open(id: number) {setSelected(id)}
  async function validate() {
    setBusy(true); setError(''); setMessage('')
    try {const job = await api<{queued:boolean}>(base+'/validate',{method:'POST'}); setMessage(job.queued ? 'Validation queued.' : 'Validation is already queued.'); refresh()}
    catch (err) {setError((err as Error).message)} finally {setBusy(false)}
  }
  const shared = {base,tick,open,source}
  return <div className={route.id ? 'app-shell' : 'landing'}>
    {route.id ? <aside className="sidebar"><a href="#/workspace" aria-label="RAKSHAK project entry"><Brand/></a><a className="back" href="#/workspace"><ArrowLeft size={16}/> All projects</a><p className="nav-label">PROJECT WORKSPACE</p>
    <nav aria-label="Audit workspace">{navigation.map(([key,label,Icon]) => <a key={key} aria-current={route.view===key?'page':undefined} href={'#/'+route.id+'/'+key}><Icon size={17}/>{label}</a>)}</nav>
    <div className="sidebar-footer"><span className="live-dot"/> Local review environment</div></aside> : <header className="landing-top"><a href="#/engine" aria-label="Back to the audit engine"><Brand/></a><span><span className="live-dot"/> Local review environment</span></header>}
    <main>
    {!route.id ? <><section className="hero"><div><p className="eyebrow">NATIONAL HIGHWAY DPR REVIEW</p><h1>The engineering integrity layer<br className="desktop"/> for India’s highways.</h1><p>Verify technical schedules, quantities and changes against the submitted documents. Trace each observation to its source before recording a decision.</p><button className="primary" onClick={() => create(true)} disabled={!writable}><Plus size={18}/> Start new DPR audit <ArrowRight size={17}/></button></div><Workflow className="hero-mark" aria-hidden="true"/></section>
    <section className="project-list"><header><div><p className="eyebrow">AUDIT WORKSPACE</p><h2>Projects</h2></div><label>Local role <RoleSelect role={role} change={v => {setRole(v);refresh()}}/></label></header><ErrorLine message={projects.error}/>
      {projects.data?.length ? <div className="cards">{projects.data.map(p => <a href={'#/'+p.id+'/dashboard'} key={p.id} className="project-card"><FileStack size={22}/><div><small>{p.highway_number || 'DPR PROJECT'}{p.is_synthetic ? ' · SYNTHETIC DEMO' : ''}</small><h3>{p.name}</h3><p>{p.processed} / {p.documents} documents processed · {p.findings} observations</p></div><ArrowRight size={18}/></a>)}</div> : <Empty>{projects.data ? 'Create an audit to upload documents. Import the optional demo with the command in the README.' : 'Loading projects…'}</Empty>}
    </section></> : <>
      <header className="topbar"><div><span>Review workspace</span><strong>{active?.name || 'Project ' + route.id}</strong></div><label className="project-select">Project<select aria-label="Select project" value={route.id} onChange={e => {setEvidence(undefined);setReturnFinding(undefined);nav('dashboard',+e.target.value)}}>{!projects.data?.some(p => p.id===route.id) && <option value={route.id}>{active?.name || route.id}</option>}{projects.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label><span className="profile" title={'Local ' + role}>{role.slice(0,1).toUpperCase()}</span></header>
      <div className="content"><div className="page-title"><div><p className="eyebrow">{active?.highway_number || 'DPR AUDIT'}{active?.is_synthetic ? ' · SYNTHETIC DEMO' : ''}</p><h1>{route.view==='dashboard' ? 'Project overview' : navigation.find(n => n[0]===route.view)?.[1]}</h1><p>{descriptions[route.view]}</p></div>{writable && <button className="primary" onClick={() => void validate()} disabled={busy || running || !summary.data?.documents.processed}><Activity size={17}/>{running ? 'Processing…' : 'Run validation'}</button>}</div>
      <ErrorLine message={error || summary.error || jobs.error || (latestJob?.status==='FAILED' ? latestJob.message : undefined)}/>{message && <p className="inset" role="status">{message}</p>}
      {route.view === 'dashboard' && <Overview dashboard={summary.data} open={open} nav={nav}/>}
      {route.view === 'documents' && <>{returnFinding && <button className="secondary" onClick={() => {open(returnFinding);setReturnFinding(undefined)}}><ArrowLeft size={16}/> Back to observation</button>}<Documents key={route.id} id={route.id} tick={tick} refresh={refresh} source={evidence} open={source} openFinding={open} writable={writable}/></>}
      {route.view === 'explorer' && <Explorer key={route.id} {...shared}/>}
      {route.view === 'crossdoc' && <CrossDoc {...shared}/>}
      {route.view === 'compliance' && <Compliance {...shared}/>}
      {route.view === 'quantity' && <Quantity {...shared}/>}
      {route.view === 'integrity' && <Integrity {...shared}/>}
      {route.view === 'graph' && <GraphView key={route.id} {...shared}/>}
      {route.view === 'findings' && <Findings {...shared}/>}
      {route.view === 'settings' && <Settings id={route.id} role={role} tick={tick} change={v => {setRole(v);refresh()}} deleted={() => {refresh();location.hash='#/workspace'}}/>}
      {route.view === 'report' && <Panel title="Evidence-backed audit report" action={<a className="primary" href={'/api'+base+'/report.pdf'}><ArrowDownToLine size={17}/> Export PDF</a>}><div className="inset"><p>{summary.data?.documents.processed ?? 0} processed documents · {summary.data?.findings.total ?? 0} observations</p><p>The PDF includes project scope, validation methodology, source references, calculations and recorded reviewer decisions.</p></div></Panel>}
      </div></>}
    </main>
    {showNew && <Create close={() => create(false)} done={p => {create(false); refresh(); nav('documents',p.id)}}/>}
    {selected && <FindingDialog key={selected} id={selected} close={() => setSelected(undefined)} source={source} refresh={refresh} writable={writable}/>}
  </div>
}
function RoleSelect({role,change}:{role:Role;change:(r:Role)=>void}) {return <select aria-label="Local demo role" value={role} onChange={e => {const r=e.target.value as Role;localStorage.setItem('rakshak-role',r);change(r)}}><option value="reviewer">Reviewer</option><option value="viewer">Viewer</option><option value="admin">Administrator</option></select>}

function Create({close,done}:{close:()=>void;done:(p:Project)=>void}) {
  const [error,setError] = useState('')
  const [saving,setSaving] = useState(false)
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault(); setSaving(true); setError('')
    const body = Object.fromEntries([...new FormData(e.currentTarget)].filter(([,v]) => v !== ''))
    try {done(await api<Project>('/projects',{method:'POST',body:JSON.stringify(body)}))}
    catch (err) {setError((err as Error).message)} finally {setSaving(false)}
  }
  return <Modal title="Start new DPR audit" close={close}><form className="dialog-body review-form" onSubmit={submit}>
    <label className="wide">Project name<input name="name" required minLength={3} maxLength={300} autoFocus/></label><label>Highway number<input name="highway_number" placeholder="NH-"/></label><label>Project length (km)<input name="length_km" type="number" min={0} max={5000} step="any"/></label><label>Location<input name="location"/></label><label>Reference date<input type="date" name="reference_date"/></label><label className="wide">Audit scope<textarea name="description"/></label><label className="row wide"><span><input type="checkbox" name="is_synthetic" value="true"/> Synthetic demonstration</span></label><ErrorLine message={error}/><button className="primary" disabled={saving}>Create project</button>
  </form></Modal>
}
function Overview({dashboard:d,open,nav}:{dashboard?:Dashboard;open:(id:number)=>void;nav:(v:View)=>void}) {
  const p = d?.project
  const metrics = [['Documents processed',d?.documents.processed,FileStack],['Claims extracted',d?.claims,ChartNoAxesCombined],['Validation checks',d?.checks_performed,GitCompareArrows],['Pending reviews',d?.findings.pending_review,TriangleAlert]] as const
  return <><div className="project-banner"><div><small>PROJECT UNDER REVIEW</small><h2>{p?.name || 'Loading project…'}</h2><div className="row"><span>{p?.location || 'Location unspecified'}</span>{p?.length_km != null && <span>{count(p.length_km)} km</span>}{d?.last_run && <Badge value={d.last_run.status}/>}</div></div><button className="secondary" onClick={() => nav('documents')}>Open documents <ArrowRight size={16}/></button></div>
    <div className="metrics">{metrics.map(([title,value,Icon]) => <div className="metric" key={title}><Icon size={18}/><span>{title}</span><strong>{count(value)}</strong></div>)}</div>
    <div className="overview-grid"><Panel title="Observations requiring attention" action={<button className="text-button" onClick={() => nav('findings')}>All findings <ArrowRight size={15}/></button>}><FindingsTable items={d?.top_findings || []} open={open}/></Panel>
    <div><Panel title="Severity breakdown"><div className="inset severity">{Object.entries(d?.findings.by_severity || {}).map(([k,v]) => <div key={k}><Badge value={k}/><strong>{count(v)}</strong></div>)}</div></Panel>
      <Panel title="Document processing"><div className="inset"><progress value={d?.documents.processed || 0} max={d?.documents.total || 1}/><p>{d?.documents.processed ?? 0} of {d?.documents.total ?? 0} processed</p><small>{d?.documents.processing ?? 0} processing · {d?.documents.failed ?? 0} failed · {count(d?.documents.pages)} pages / sheets</small></div></Panel></div></div>
    <Panel title="How to read these results"><div className="inset"><p>{count(d?.findings.verified_inconsistencies)} verified document or arithmetic inconsistencies · {count(d?.findings.missing_information)} missing-evidence observations</p><p>A verified inconsistency records a reproducible difference. Confirmation is a separate reviewer decision. Missing evidence refers to the submitted material.</p>{d?.last_run?.module_errors != null && <details><summary>Validation module diagnostics</summary><Json value={d.last_run.module_errors}/></details>}</div></Panel></>
}
function Settings({id,role,tick,change,deleted}:{id:number;role:Role;tick:number;change:(r:Role)=>void;deleted:()=>void}) {
  const settings=useData<Row>('/settings',tick)
  const audit=useData<Row[]>('/audit?project_id='+id,tick)
  const [confirm,setConfirm]=useState(false)
  const [error,setError]=useState('')
  return <><ErrorLine message={settings.error || audit.error || error}/><Panel title="Local roles and configuration"><div className="inset"><label>Local demo role <RoleSelect role={role} change={change}/></label><p>The local role switch illustrates reviewer permissions. Deploy on a trusted workstation bound to loopback.</p>{settings.data && Object.entries(settings.data).map(([key,value]) => <details key={key}><summary>{key.replaceAll('_',' ')}</summary><Json value={value}/></details>)}</div></Panel>
    <Panel title="Methodology"><div className="inset"><p>Validation uses normalized units, source confidence and revisions. Quantity reconstruction requires compatible inputs and scope. Confidence scores are extraction heuristics.</p><p>Hash links provide tamper evidence for recorded audit events. Engineering conclusions require independent review.</p></div></Panel>
    <Panel title="Project audit events">{audit.data?.length ? <Table head={['Sequence','Event','Actor','Time','Hash']}>{audit.data.map(e => <tr key={String(e.seq)}>{['seq','type','actor','at','hash'].map(k => <td key={k}>{String(e[k]).slice(0,k==='hash' ? 16 : 80)}</td>)}</tr>)}</Table> : <Empty>No audit events for this project.</Empty>}</Panel>
    {role==='admin' && <Panel title="Project data deletion"><div className="inset"><button className="danger" onClick={() => setConfirm(true)}>Delete project</button></div></Panel>}
    {confirm && <Modal title="Delete project permanently" close={() => setConfirm(false)}><div className="dialog-body"><p>This removes uploaded project files and extracted data. Audit events remain.</p><button className="danger" onClick={async () => {try {await api('/projects/'+id,{method:'DELETE'});deleted()} catch(err) {setError((err as Error).message);setConfirm(false)}}}>Confirm deletion</button></div></Modal>}</>
}
function isEngine() {return !location.hash || location.hash === '#' || location.hash === '#/' || location.hash.startsWith('#/engine')}
function Root() {
  const [engine, setEngine] = useState(isEngine)
  useEffect(() => {const f = () => setEngine(isEngine()); window.addEventListener('hashchange', f); return () => window.removeEventListener('hashchange', f)}, [])
  return engine ? <Sentinel/> : <App/>
}
createRoot(document.getElementById('root')!).render(<Root/>)
