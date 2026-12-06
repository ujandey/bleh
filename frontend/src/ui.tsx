import {useEffect, useState, type ReactNode} from 'react'
import {ArrowUpRight, CircleAlert, FileSearch, X} from 'lucide-react'
import {api, label, type Evidence, type Finding} from './api'

export function useData<T>(path?: string, refresh = 0, poll = false) {
  const [state, setState] = useState<{path?: string; data?: T; error?: string}>({})
  useEffect(() => {
    if (!path) return
    let alive = true
    let timer: ReturnType<typeof setTimeout>
    async function load() {
      try {
        const data = await api<T>(path!)
        if (alive) setState({path, data})
      } catch (err) {
        if (alive) setState({path, error: (err as Error).message})
      } finally {
        if (poll && alive) timer = setTimeout(load, 2000)
      }
    }
    void load()
    return () => {alive = false; clearTimeout(timer)}
  }, [path, refresh, poll])
  return state.path === path ? state : {}
}

export function Badge({value}: {value: string}) {
  return <span className={'badge b-' + value.toLowerCase().replaceAll('_', '-')}>{label(value)}</span>
}

export function Empty({children}: {children: ReactNode}) {
  return <div className="empty"><FileSearch size={25}/><p>{children}</p></div>
}

export function ErrorLine({message}: {message?: string}) {
  return message ? <p role="alert" className="error"><CircleAlert size={17}/>{message}</p> : null
}

export function Panel({title, action, children}: {title: string; action?: ReactNode; children: ReactNode}) {
  return <section className="panel"><header><h2>{title}</h2>{action}</header>{children}</section>
}

export function Table({head, children}: {head: string[]; children: ReactNode}) {
  return <div className="table-scroll"><table><thead><tr>{head.map(h => <th key={h}>{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>
}

export function FindingsTable({items, open}: {items: Finding[]; open: (id: number) => void}) {
  return items.length ? <Table head={['Observation', 'Severity', 'Review status']} >
    {items.map(f => <tr key={f.id}><td><button className="text-button finding-link" onClick={() => open(f.id)}>{f.title}<ArrowUpRight size={14}/></button><small>{f.code} · {f.class_label}</small></td><td><Badge value={f.severity}/></td><td><Badge value={f.reviewer_status}/></td></tr>)}
  </Table> : <Empty>No observations match this view.</Empty>
}

export function EvidenceButton({source, open}: {source: Evidence; open: (source: Evidence) => void}) {
  const reference = source.location_ref?.match(/^'(.+)'!\$?([A-Z]+)\$?(\d+)/)
  const target = reference && !source.sheet ? {...source, sheet:reference[1], cell:reference[2] + reference[3]} : source
  return source.document_id ? <button className="text-button" onClick={() => open(target)}>{source.location_ref || (source.page_no ? 'Page ' + source.page_no : 'Open source')}<ArrowUpRight size={13}/></button> : <span>{source.location_ref || 'Source reference unavailable'}</span>
}

export function Json({value}: {value: unknown}) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>
}

export function Modal({title, close, children}: {title: string; close: () => void; children: ReactNode}) {
  useEffect(() => {
    const listener = (e: KeyboardEvent) => {if (e.key === 'Escape') close()}
    window.addEventListener('keydown', listener)
    return () => window.removeEventListener('keydown', listener)
  }, [close])
  return <div className="overlay" onMouseDown={e => {if (e.target === e.currentTarget) close()}}><section className="dialog" role="dialog" aria-modal="true" aria-label={title}><header><h2>{title}</h2><button className="icon" onClick={close} aria-label="Close"><X size={20}/></button></header>{children}</section></div>
}
