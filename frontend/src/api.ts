export type Project = { id: number; name: string; highway_number?: string; length_km?: number; location?: string; is_synthetic: boolean; documents: number; processed: number; findings: number }
export type Document = {id: number; filename: string; doc_type_label: string; file_format: string; revision_label?: string; page_count: number; status: string; status_message?: string; uploaded_at: string; progress: number; summary?: {claims?: number}}
export type Evidence = {document_id?: number; document?: string; page_no?: number; location_ref?: string; excerpt?: string; bbox?: number[]; sheet?: string; cell?: string; role?: string}
export type Finding = {id: number; code: string; title: string; severity: string; class_label: string; category: string; reviewer_status: string; finding_class: string}
export type Detail = Finding & {description: string; why_flagged: string; suggested_action: string; rule_ref?: unknown; calculation?: unknown; conflicting_values?: unknown; evidence: Evidence[]; financial_exposure_inr?: number; confidence?: number; reviewer_comment?: string; resolution?: string; decisions: {reviewer: string; from: string; to: string; at: string; comment?: string}[]; missing_evidence?: string[]}
export type Dashboard = {project: Project; claims: number; checks_performed: number; documents: {total: number; processed: number; processing: number; failed: number; pages: number}; findings: {total: number; pending_review: number; verified_inconsistencies: number; missing_information: number; by_severity: Record<string, number>}; top_findings: Finding[]; last_run?: {status: string; module_errors?: unknown}}
export type Claim = Evidence & {id: number; entity: string; parameter_name: string; domain: string; display: string; confidence: number; needs_review: boolean; raw_value?: string; method: string}
export type Comparison = {columns: string[]; rows: {check_key: string; entity: string; parameter_name: string; status: string; meci?: number; note?: string; cells: Record<string, (Evidence & {display?: string; value?: string; document_title?: string; normalized_value?: number})[]>; finding?: Finding}[]}
export type Node = {id: string; type: string; label: string; hidden_neighbours?: number; attributes: Record<string, unknown>}
export type Graph = {nodes: Node[]; edges: {source: string; target: string; type: string}[]; stats?: {total_nodes: number; total_edges: number}}
export type Row = Record<string, unknown>
export type Role = 'admin' | 'reviewer' | 'viewer'
export const label = (value: string) => value.replaceAll('_', ' ')
export const count = (value?: number) => value === undefined ? '—' : new Intl.NumberFormat('en-IN').format(value)
export function getRole(): Role {
  const role = localStorage.getItem('rakshak-role')
  return role === 'admin' || role === 'viewer' ? role : 'reviewer'
}
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('X-Rakshak-User', getRole())
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  const response = await fetch('/api' + path, {...init, headers})
  if (!response.ok) {
    const error = await response.json().catch(() => ({}))
    throw new Error(error.detail?.message ?? (Array.isArray(error.detail) ? error.detail.map((issue: {msg: string}) => issue.msg).join('. ') : null) ?? `Request failed (${response.status})`)
  }
  return response.json()
}
export function query(values: Record<string, string | number | undefined>) {
  return '?' + new URLSearchParams(Object.entries(values).flatMap(([k, v]) => v === undefined ? [] : [[k, String(v)]]))
}
