export type User = {
  id: string
  email: string
  role: string
  csrf_token?: string
  active?: boolean
  created_at?: string
}
export type Tool = {
  name: string
  exposed_name: string
  description?: string
  input_schema?: unknown
  member_allowed?: boolean
  server_id?: string
  server_name?: string
}
export type Server = {
  id: string
  name: string
  slug?: string
  url: string | null
  enabled: boolean
  status?: string
  last_checked?: string
  last_success?: string
  error?: string
  credential_present?: boolean
  member_allowed?: boolean
  tools?: Tool[]
}
export type ApiKey = {
  id: string
  label: string
  prefix: string
  user_id: string
  email?: string
  created_at?: string
  last_used?: string
  revoked_at?: string
}
export type Audit = {
  id: string
  user_id?: string
  email?: string
  channel?: string
  server_id?: string
  server_name?: string
  tool_name?: string
  exposed_name?: string
  started_at: string
  finished_at?: string
  duration_ms?: number
  outcome: string
  error?: string
  argument_summary?: unknown
  policy_decision?: unknown
  credential_id?: string
}
export type ToolCall = {
  name: string
  arguments?: unknown
  result?: unknown
  audit_id?: string
  is_error?: boolean
}
export type ChatMessage = {
  role: string
  content?: string
  message?: string
  answer?: string
  tool_calls?: ToolCall[]
}
export type Conversation = {
  id: string
  title?: string
  created_at?: string
  updated_at?: string
  messages?: ChatMessage[]
}

let csrf = ''
export function setCsrf(value = '') {
  csrf = value
}
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = options.method || 'GET'
  const headers = new Headers(options.headers)
  if (options.body) headers.set('Content-Type', 'application/json')
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && csrf) headers.set('X-CSRF-Token', csrf)
  const response = await fetch(`/api${path}`, { ...options, headers, credentials: 'include' })
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const error = await response.json()
      message = typeof error.detail === 'string' ? error.detail : message
    } catch {
      /* preserve the HTTP error */
    }
    if (response.status === 401) window.dispatchEvent(new Event('urumi:unauthorized'))
    throw new Error(message)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}
export const send = (method: string, data?: unknown): RequestInit => ({
  method,
  ...(data !== undefined ? { body: JSON.stringify(data) } : {}),
})
export function list<T>(
  value:
    | T[]
    | { items?: T[]; servers?: T[]; tools?: T[]; members?: T[]; keys?: T[]; conversations?: T[] },
): T[] {
  if (Array.isArray(value)) return value
  return (
    value.items ||
    value.servers ||
    value.tools ||
    value.members ||
    value.keys ||
    value.conversations ||
    []
  )
}
