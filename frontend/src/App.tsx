import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import {
  api,
  ApiKey,
  Audit,
  ChatMessage,
  Conversation,
  list,
  send,
  Server,
  setCsrf,
  Tool,
  ToolCall,
  User,
} from './api'
import OrderReview from './OrderReview'
import {
  Badge,
  Button,
  Dialog,
  Empty,
  ErrorNotice,
  Icon,
  IconName,
  JsonBlock,
  Loading,
  PageHeading,
  pretty,
  useData,
} from './ui'

type Page = 'overview' | 'integrations' | 'team' | 'keys' | 'audit' | 'assistant' | 'order-review'
function Brand() {
  return (
    <div className="brand">
      <span className="brand-symbol">
        <span />
        <span />
        <span />
      </span>
      <span>
        urumi<span className="brand-dot">.</span>
      </span>
    </div>
  )
}
function date(value?: string, full = false) {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime())
    ? value
    : new Intl.DateTimeFormat(
        undefined,
        full
          ? { dateStyle: 'medium', timeStyle: 'short' }
          : { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' },
      ).format(parsed)
}
function initials(value: string) {
  return value
    .split('@')[0]
    .split(/[._-]/)
    .map((x) => x[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
}
type Notify = (message: string, error?: boolean) => void
const navItems: { id: Page; label: string; icon: IconName }[] = [
  { id: 'overview', label: 'Overview', icon: 'grid' },
  { id: 'assistant', label: 'AI assistant', icon: 'spark' },
  { id: 'order-review', label: 'Order review', icon: 'review' },
  { id: 'integrations', label: 'Integrations', icon: 'plug' },
  { id: 'team', label: 'Team & access', icon: 'users' },
  { id: 'keys', label: 'API keys', icon: 'key' },
  { id: 'audit', label: 'Activity log', icon: 'history' },
]

export default function App() {
  const [user, setUser] = useState<User | null>(null),
    [checking, setChecking] = useState(true),
    [page, setPage] = useState<Page>('overview'),
    [mobileNav, setMobileNav] = useState(false)
  const sidebarRef = useRef<HTMLElement>(null)
  const [narrow, setNarrow] = useState(() => window.matchMedia('(max-width: 760px)').matches)
  useEffect(() => {
    const media = window.matchMedia('(max-width: 760px)')
    const change = () => {
      setNarrow(media.matches)
      if (!media.matches) setMobileNav(false)
    }
    media.addEventListener('change', change)
    return () => media.removeEventListener('change', change)
  }, [])
  useEffect(() => {
    if (!mobileNav) return
    const previous = document.activeElement as HTMLElement | null
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const nodes = () =>
      Array.from(sidebarRef.current?.querySelectorAll<HTMLElement>('button:not([disabled])') || [])
    nodes()[0]?.focus()
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setMobileNav(false)
      if (event.key === 'Tab') {
        const all = nodes()
        if (event.shiftKey && document.activeElement === all[0]) {
          event.preventDefault()
          all[all.length - 1]?.focus()
        } else if (!event.shiftKey && document.activeElement === all[all.length - 1]) {
          event.preventDefault()
          all[0]?.focus()
        }
      }
    }
    document.addEventListener('keydown', key)
    return () => {
      document.body.style.overflow = overflow
      document.removeEventListener('keydown', key)
      previous?.focus()
    }
  }, [mobileNav])
  const [toast, setToast] = useState<{ message: string; error: boolean } | null>(null)
  const notify: Notify = useCallback((message, error = false) => setToast({ message, error }), [])
  const authenticate = useCallback(async () => {
    const me = await api<User>('/me')
    setCsrf(me.csrf_token)
    setUser(me)
  }, [])
  useEffect(() => {
    authenticate()
      .catch(() => setUser(null))
      .finally(() => setChecking(false))
    const unauthorized = () => {
      setUser(null)
      setCsrf()
    }
    window.addEventListener('urumi:unauthorized', unauthorized)
    return () => window.removeEventListener('urumi:unauthorized', unauthorized)
  }, [authenticate])
  useEffect(() => {
    if (!toast) return
    const timer = window.setTimeout(() => setToast(null), 5000)
    return () => clearTimeout(timer)
  }, [toast])
  const logout = async () => {
    try {
      await api('/auth/logout', send('POST'))
      setCsrf()
      setUser(null)
    } catch (error) {
      notify((error as Error).message, true)
    }
  }
  if (checking)
    return (
      <div className="boot-screen">
        <Brand />
        <Loading />
      </div>
    )
  if (!user) return <Auth onAuthenticated={authenticate} />
  const go = (next: Page) => {
    setPage(next)
    setMobileNav(false)
  }
  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to content
      </a>
      {mobileNav && <div className="sidebar-scrim" onClick={() => setMobileNav(false)} />}
      <aside
        ref={sidebarRef}
        inert={narrow && !mobileNav}
        role={mobileNav ? 'dialog' : undefined}
        aria-modal={mobileNav ? true : undefined}
        aria-label="Workspace navigation"
        className={`sidebar ${mobileNav ? 'sidebar-open' : ''}`}
      >
        <Brand />
        <div className="workspace-switch">
          <span className="workspace-avatar">C</span>
          <div>
            <strong>Commerce workspace</strong>
            <span>MCP gateway</span>
          </div>
          <Icon name="chevron" size={15} />
        </div>
        <p className="nav-label">WORKSPACE</p>
        <nav aria-label="Main navigation">
          {navItems
            .filter((item) => user.role === 'admin' || item.id !== 'team')
            .map((item) => (
              <button
                key={item.id}
                className={`nav-item ${page === item.id ? 'nav-active' : ''}`}
                onClick={() => go(item.id)}
                aria-current={page === item.id ? 'page' : undefined}
              >
                <Icon name={item.icon} />
                <span>{item.label}</span>
                {item.id === 'assistant' && <span className="nav-new">AI</span>}
                {item.id === 'order-review' && <span className="nav-new">NEW</span>}
              </button>
            ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="trust-note">
            <Icon name="shield" size={19} />
            <div>
              <strong>Access with intention.</strong>
              <p>Every tool call has a policy and a trace.</p>
            </div>
          </div>
          <div className="user-menu">
            <span className="user-avatar">{initials(user.email)}</span>
            <div>
              <strong title={user.email}>{user.email.split('@')[0]}</strong>
              <span>{user.role}</span>
            </div>
            <button className="icon-button" onClick={logout} aria-label="Sign out" title="Sign out">
              <Icon name="logout" size={18} />
            </button>
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-menu"
              onClick={() => setMobileNav(true)}
              aria-label="Open navigation"
            >
              <Icon name="menu" />
            </button>
            <span>Workspace</span>
            <Icon name="chevron" size={13} />
            <strong>{navItems.find((x) => x.id === page)?.label}</strong>
          </div>
          <div className="topbar-right">
            <span className="session-state">
              <span />
              Authenticated session
            </span>
            <span className="role-chip">{user.role}</span>
          </div>
        </header>
        <main id="main-content" tabIndex={-1}>
          {page === 'overview' && <Overview go={go} />}{' '}
          {page === 'integrations' && <Integrations user={user} notify={notify} />}{' '}
          {page === 'team' && <Team user={user} notify={notify} />}{' '}
          {page === 'keys' && <Keys user={user} notify={notify} />}{' '}
          {page === 'audit' && <AuditLog user={user} />}{' '}
          {page === 'assistant' && <Assistant notify={notify} />}
          {page === 'order-review' && <OrderReview user={user} notify={notify} />}
        </main>
        <footer className="app-footer">
          <span>Urumi Commerce Gateway</span>
          <span>
            <Icon name="lock" size={12} /> Policy enforced · credentials kept server-side
          </span>
        </footer>
      </div>
      {toast && (
        <div
          className={`toast ${toast.error ? 'toast-error' : ''}`}
          role={toast.error ? 'alert' : 'status'}
        >
          <Icon name={toast.error ? 'activity' : 'check'} size={18} />
          <span>{toast.message}</span>
          <button
            className="icon-button"
            aria-label="Dismiss notification"
            onClick={() => setToast(null)}
          >
            <Icon name="close" size={16} />
          </button>
        </div>
      )}
    </div>
  )
}

function Auth({ onAuthenticated }: { onAuthenticated: () => Promise<void> }) {
  const params = new URLSearchParams(window.location.search)
  const token = params.get('invite') || params.get('token')
  const [email, setEmail] = useState(''),
    [password, setPassword] = useState(''),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      if (token) {
        const accepted = await api<{ email: string }>(
          '/auth/accept',
          send('POST', { token, password }),
        )
        await api('/auth/login', send('POST', { email: accepted.email, password }))
      } else {
        await api('/auth/login', send('POST', { email, password }))
      }
      await onAuthenticated()
      if (token) window.history.replaceState({}, '', window.location.pathname)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="auth-shell">
      <section className="auth-story">
        <Brand />
        <div className="auth-story-content">
          <span className="eyebrow">YOUR OPERATIONS, CONNECTED</span>
          <h1>
            One gateway.
            <br />A clearer way
            <br />
            to work<span>.</span>
          </h1>
          <p>Bring your commerce tools, your people, and your AI into one secure workspace.</p>
          <div className="auth-diagram" aria-hidden="true">
            <div className="diagram-node diagram-node-one">
              <Icon name="plug" />
              Commerce tools
            </div>
            <div className="diagram-line" />
            <div className="diagram-hub">
              <span className="brand-symbol">
                <span />
                <span />
                <span />
              </span>
              <small>URUMI GATEWAY</small>
            </div>
            <div className="diagram-line" />
            <div className="diagram-node diagram-node-two">
              <Icon name="spark" />
              Your AI assistant
            </div>
          </div>
          <div className="auth-promises">
            <span>
              <Icon name="check" size={15} />
              One MCP endpoint
            </span>
            <span>
              <Icon name="check" size={15} />
              Clear access policies
            </span>
            <span>
              <Icon name="check" size={15} />
              Every action accounted for
            </span>
          </div>
        </div>
        <span className="auth-copyright">Built for thoughtful commerce operations.</span>
      </section>
      <section className="auth-form-side">
        <div className="auth-mobile-brand">
          <Brand />
        </div>
        <div className="auth-form-wrap">
          <div className="auth-icon">
            <Icon name={token ? 'users' : 'lock'} size={24} />
          </div>
          <span className="eyebrow">COMMERCE WORKSPACE</span>
          <h2>{token ? 'Welcome to the team.' : 'Good to have you back.'}</h2>
          <p>
            {token
              ? 'Choose a password to accept your invitation and join the workspace.'
              : 'Sign in to manage your integrations and keep things moving.'}
          </p>
          <form onSubmit={submit}>
            {!token && (
              <label>
                Email address
                <input
                  type="email"
                  autoComplete="username"
                  placeholder="you@company.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                />
              </label>
            )}
            <label>
              {token ? 'Create a password' : 'Password'}
              <input
                type="password"
                autoComplete={token ? 'new-password' : 'current-password'}
                placeholder={token ? 'At least 12 characters' : 'Enter your password'}
                minLength={token ? 12 : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </label>
            {error && <ErrorNotice error={error} />}
            <Button type="submit" busy={busy} className="auth-submit" icon="arrow">
              {token ? 'Accept invitation' : 'Sign in to workspace'}
            </Button>
          </form>
          <div className="auth-footnote">
            <Icon name="shield" size={17} />
            <span>
              Access is invitation-only. Contact your workspace admin if you need an account.
            </span>
          </div>
        </div>
      </section>
    </div>
  )
}

function Overview({ go }: { go: (page: Page) => void }) {
  const { data, error, loading, reload } = useData(async () => {
    const [overview, servers, tools, audit] = await Promise.all([
      api<Record<string, unknown>>('/overview'),
      api<Server[]>('/servers'),
      api<Tool[]>('/tools'),
      api<{ items: Audit[]; total: number }>('/audit?limit=5&offset=0'),
    ])
    return { overview, servers: list(servers), tools: list(tools), audit }
  })
  if (loading && !data) return <Loading />
  const servers = data?.servers || [],
    enabled = servers.filter((x) => x.enabled),
    healthy = enabled.filter((x) =>
      ['healthy', 'ready', 'connected', 'ok'].includes((x.status || '').toLowerCase()),
    )
  const count = (names: string[], fallback = 0) => {
    for (const name of names)
      if (typeof data?.overview[name] === 'number') return data.overview[name] as number
    return fallback
  }
  return (
    <div className="page-content">
      <PageHeading
        eyebrow="THE BIG PICTURE"
        title="Everything, in a good place."
        description="A clear view of your connected tools and workspace activity."
        action={
          <Button variant="secondary" icon="refresh" busy={loading} onClick={reload}>
            Refresh
          </Button>
        }
      />
      {error && <ErrorNotice error={error} retry={reload} />}
      <section className="overview-hero">
        <div>
          <span className="hero-kicker">
            <span />
            YOUR OPERATIONS WORKSPACE
          </span>
          <h2>
            Less switching.
            <br />
            More getting things done.
          </h2>
          <p>
            Your assistant connects to approved commerce tools through one gateway, with access
            checks at every step.
          </p>
          <Button icon="arrow" onClick={() => go('assistant')}>
            Open AI assistant
          </Button>
        </div>
        <div className="gateway-visual" aria-hidden="true">
          <div className="orbit orbit-one" />
          <div className="orbit orbit-two" />
          <div className="orbit-core">
            <Icon name="plug" size={32} />
            <strong>One gateway</strong>
            <span>Connected. Controlled.</span>
          </div>
          <span className="orbit-label orbit-label-one">
            <Icon name="shield" size={16} />
            Access policy
          </span>
          <span className="orbit-label orbit-label-two">
            <Icon name="terminal" size={16} />
            MCP tools
          </span>
          <span className="orbit-label orbit-label-three">
            <Icon name="history" size={16} />
            Audit trail
          </span>
        </div>
      </section>
      <div className="metrics-grid">
        <Metric
          icon="plug"
          label="Connected integrations"
          value={servers.length}
          note={`${enabled.length} enabled in your workspace`}
        />
        <Metric
          icon="terminal"
          label="Available tools"
          value={data?.tools.length || 0}
          note="Filtered for your access level"
        />
        <Metric
          icon="activity"
          label="Recorded calls"
          value={count(['total_calls', 'calls_total', 'audit_count'], data?.audit.total || 0)}
          note="Every attempted tool call"
        />
        <Metric
          icon="shield"
          label="Healthy integrations"
          value={count(['servers_connected'], healthy.length)}
          note={
            enabled.length
              ? `Of ${enabled.length} enabled integrations`
              : 'Connect an integration to begin'
          }
        />
      </div>
      <div className="overview-grid">
        <section className="panel">
          <div className="panel-heading">
            <div>
              <h2>Integration health</h2>
              <p>Your routes to connected services.</p>
            </div>
            <button className="text-link" onClick={() => go('integrations')}>
              View all
              <Icon name="arrow" size={16} />
            </button>
          </div>
          {servers.length ? (
            <div className="health-list">
              {servers.slice(0, 4).map((server, index) => (
                <div className="health-row" key={server.id}>
                  <span className={`integration-avatar avatar-${index % 3}`}>
                    <Icon name="plug" size={21} />
                  </span>
                  <div>
                    <strong>{server.name}</strong>
                    <span>
                      {server.tools?.length || 0} tools ·{' '}
                      {server.credential_present
                        ? 'Credentials configured'
                        : 'No stored credentials'}
                    </span>
                  </div>
                  <Badge value={!server.enabled ? 'Disabled' : server.status} />
                </div>
              ))}
            </div>
          ) : (
            <Empty
              icon="plug"
              title="Your first connection starts here"
              description="Add an MCP server to make its tools available to your workspace."
              action={
                <Button variant="secondary" onClick={() => go('integrations')} icon="plus">
                  View integrations
                </Button>
              }
            />
          )}
        </section>
        <section className="panel">
          <div className="panel-heading">
            <div>
              <h2>Recent activity</h2>
              <p>A trace for every decision.</p>
            </div>
            <button className="text-link" onClick={() => go('audit')}>
              View log
              <Icon name="arrow" size={16} />
            </button>
          </div>
          {data?.audit.items.length ? (
            <div className="activity-list">
              {data.audit.items.map((call) => (
                <div className="activity-row" key={call.id}>
                  <span
                    className={`activity-dot ${call.outcome.toLowerCase() === 'success' ? 'activity-dot-success' : ''}`}
                  />
                  <div>
                    <strong>{call.exposed_name || call.tool_name || 'Tool call'}</strong>
                    <span>
                      {call.email || 'Unknown actor'} · {date(call.started_at)}
                    </span>
                  </div>
                  <Badge value={call.outcome} />
                </div>
              ))}
            </div>
          ) : (
            <Empty
              icon="history"
              title="A fresh start"
              description="Tool calls will appear here with their outcome, actor, and policy decision."
            />
          )}
        </section>
      </div>
      <section className="workflow-strip">
        <div>
          <span className="workflow-number">01</span>
          <div>
            <strong>Connect your tools</strong>
            <p>Register your MCP services.</p>
          </div>
        </div>
        <Icon name="arrow" size={18} />
        <div>
          <span className="workflow-number">02</span>
          <div>
            <strong>Set the boundaries</strong>
            <p>Approve who can use what.</p>
          </div>
        </div>
        <Icon name="arrow" size={18} />
        <div>
          <span className="workflow-number">03</span>
          <div>
            <strong>Work with confidence</strong>
            <p>Ask, act, and inspect the trace.</p>
          </div>
        </div>
      </section>
    </div>
  )
}
function Metric({
  icon,
  label,
  value,
  note,
}: {
  icon: IconName
  label: string
  value: number
  note: string
}) {
  return (
    <div className="metric">
      <div className="metric-top">
        <span>{label}</span>
        <Icon name={icon} size={18} />
      </div>
      <strong>{value.toLocaleString()}</strong>
      <p>{note}</p>
    </div>
  )
}

function Integrations({ user, notify }: { user: User; notify: Notify }) {
  const { data, error, loading, reload } = useData(async () =>
    list(await api<Server[]>('/servers')),
  )
  const [query, setQuery] = useState(''),
    [editing, setEditing] = useState<Server | 'new' | null>(null),
    [expanded, setExpanded] = useState<string | null>(null),
    [removing, setRemoving] = useState<Server | null>(null),
    [busy, setBusy] = useState<string | null>(null)
  const admin = user.role === 'admin'
  const mutate = async (id: string, path: string, options: RequestInit, message: string) => {
    setBusy(id)
    try {
      await api(path, options)
      notify(message)
      reload()
    } catch (err) {
      notify((err as Error).message, true)
    } finally {
      setBusy(null)
    }
  }
  const filtered = (data || []).filter((x) =>
    `${x.name} ${x.url}`.toLowerCase().includes(query.toLowerCase()),
  )
  return (
    <div className="page-content">
      <PageHeading
        eyebrow="CONNECTED COMMERCE"
        title="Make your tools a team."
        description="Connect MCP services and decide which tools members can use."
        action={
          admin ? (
            <Button icon="plus" onClick={() => setEditing('new')}>
              Add integration
            </Button>
          ) : undefined
        }
      />
      {error && <ErrorNotice error={error} retry={reload} />}
      <div className="section-toolbar">
        <Search value={query} onChange={setQuery} placeholder="Search integrations…" />
        <span className="toolbar-note">
          {data?.length || 0} integrations <span className="separator">/</span>{' '}
          {data?.filter((x) => x.enabled).length || 0} enabled
        </span>
      </div>
      {loading && !data ? (
        <Loading />
      ) : !filtered.length ? (
        <div className="panel">
          <Empty
            icon="plug"
            title={query ? 'No integrations match' : 'Connect your first integration'}
            description={
              query
                ? 'Try a different name or endpoint.'
                : 'Add an MCP server URL. The gateway will discover its tools and keep credentials on the server.'
            }
            action={
              !query && admin ? (
                <Button icon="plus" onClick={() => setEditing('new')}>
                  Add integration
                </Button>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="integration-list">
          {filtered.map((server, index) => (
            <section className="panel integration-card" key={server.id}>
              <div className="integration-card-main">
                <span className={`integration-avatar avatar-${index % 3}`}>
                  <Icon name="plug" size={24} />
                </span>
                <div className="integration-title">
                  <div>
                    <h2>{server.name}</h2>
                    <Badge value={server.enabled ? server.status : 'Disabled'} />
                  </div>
                  <span className="endpoint-label">
                    {server.url || 'Endpoint visible to admins'}
                  </span>
                </div>
                {admin && (
                  <button
                    className={`toggle ${server.enabled ? 'toggle-on' : ''}`}
                    role="switch"
                    aria-checked={server.enabled}
                    aria-label={`${server.enabled ? 'Disable' : 'Enable'} ${server.name}`}
                    disabled={busy === server.id}
                    onClick={() =>
                      mutate(
                        server.id,
                        `/servers/${server.id}`,
                        send('PATCH', { enabled: !server.enabled }),
                        `${server.name} ${server.enabled ? 'disabled' : 'enabled'}.`,
                      )
                    }
                  >
                    <span />
                  </button>
                )}
              </div>
              <div className="integration-meta">
                <span>
                  <Icon name="terminal" size={15} />
                  {server.tools?.length || 0} discovered tools
                </span>
                <span>
                  <Icon name="lock" size={15} />
                  {server.credential_present
                    ? 'Credential stored securely'
                    : 'No credential stored'}
                </span>
                <span>
                  <Icon name="users" size={15} />
                  {server.member_allowed ? 'Members approved' : 'Admin access'}
                </span>
                <span className="meta-date">Checked {date(server.last_checked)}</span>
              </div>
              {server.error && (
                <div className="integration-error">
                  <Icon name="activity" size={16} />
                  {server.error}
                </div>
              )}
              <div className="integration-actions">
                <button
                  className="text-link"
                  onClick={() => setExpanded(expanded === server.id ? null : server.id)}
                  aria-expanded={expanded === server.id}
                >
                  Inspect tools
                  <Icon name="chevron" size={15} />
                </button>
                <div>
                  {admin && (
                    <>
                      <Button
                        variant="ghost"
                        icon="refresh"
                        busy={busy === `${server.id}-refresh`}
                        onClick={() =>
                          mutate(
                            `${server.id}-refresh`,
                            `/servers/${server.id}/refresh`,
                            send('POST'),
                            'Tool discovery refreshed.',
                          )
                        }
                      >
                        Refresh
                      </Button>
                      <Button variant="ghost" onClick={() => setEditing(server)}>
                        Settings
                      </Button>
                      <button
                        className="icon-button danger-icon"
                        aria-label={`Remove ${server.name}`}
                        onClick={() => setRemoving(server)}
                      >
                        <Icon name="trash" size={17} />
                      </button>
                    </>
                  )}
                </div>
              </div>
              {expanded === server.id && (
                <div className="tool-list">
                  {server.tools?.length ? (
                    server.tools.map((tool) => (
                      <div className="tool-row" key={tool.exposed_name || tool.name}>
                        <span className="tool-icon">
                          <Icon name="terminal" size={18} />
                        </span>
                        <div>
                          <code>{tool.exposed_name || tool.name}</code>
                          <p>{tool.description || 'No description provided by this service.'}</p>
                          <details>
                            <summary>Input schema</summary>
                            <JsonBlock value={tool.input_schema || {}} />
                          </details>
                        </div>
                        <span className="access-label">
                          {tool.member_allowed ? 'Members + admins' : 'Admins only'}
                        </span>
                      </div>
                    ))
                  ) : (
                    <Empty
                      icon="terminal"
                      title="No tools discovered yet"
                      description="Refresh discovery after the MCP server is ready."
                    />
                  )}
                </div>
              )}
            </section>
          ))}
        </div>
      )}
      {editing && (
        <IntegrationForm
          server={editing === 'new' ? undefined : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null)
            reload()
            notify(
              editing === 'new'
                ? 'Integration connected. Tool discovery has started.'
                : 'Integration settings updated.',
            )
          }}
        />
      )}{' '}
      {removing && (
        <Dialog
          title={`Remove ${removing.name}?`}
          description="This removes the integration and its stored credential. Existing audit records remain available."
          onClose={() => setRemoving(null)}
        >
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setRemoving(null)}>
              Cancel
            </Button>
            <Button
              variant="danger"
              busy={busy === removing.id}
              icon="trash"
              onClick={async () => {
                await mutate(
                  removing.id,
                  `/servers/${removing.id}`,
                  send('DELETE'),
                  'Integration removed.',
                )
                setRemoving(null)
              }}
            >
              Remove integration
            </Button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
function IntegrationForm({
  server,
  onClose,
  onSaved,
}: {
  server?: Server
  onClose: () => void
  onSaved: () => void
}) {
  const [name, setName] = useState(server?.name || ''),
    [url, setUrl] = useState(server?.url || ''),
    [credential, setCredential] = useState(''),
    [header, setHeader] = useState('Authorization'),
    [allowed, setAllowed] = useState(server?.member_allowed || false),
    [clear, setClear] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState('')
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await api(
        server ? `/servers/${server.id}` : '/servers',
        send(server ? 'PATCH' : 'POST', {
          name,
          url,
          member_allowed: allowed,
          ...(credential ? { credential, credential_header: header } : {}),
          ...(clear ? { clear_credential: true } : {}),
        }),
      )
      onSaved()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog
      title={server ? 'Integration settings' : 'Connect an integration'}
      description="Connect a Streamable HTTP MCP endpoint. Credentials are encrypted and never sent to the assistant."
      onClose={onClose}
    >
      <form onSubmit={submit} className="modal-form">
        <label>
          Integration name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Inventory service"
            maxLength={100}
            required
          />
        </label>
        <label>
          MCP endpoint URL
          <input
            type="url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="http://inventory-mcp:8000/mcp"
            required
          />
          <span className="field-hint">Use a trusted endpoint reachable from the gateway.</span>
        </label>
        <div className="form-rule" />
        <label>
          {server?.credential_present
            ? 'Replace credential (optional)'
            : 'Upstream credential (optional)'}
          <input
            type="password"
            autoComplete="new-password"
            value={credential}
            onChange={(e) => {
              setCredential(e.target.value)
              setClear(false)
            }}
            placeholder={
              server?.credential_present
                ? 'Leave blank to keep the stored credential'
                : 'Bearer token or service credential'
            }
          />
        </label>
        {credential && (
          <label>
            Credential header
            <input
              value={header}
              onChange={(e) => setHeader(e.target.value)}
              placeholder="Authorization"
              required
            />
            <span className="field-hint">
              For Authorization, include the Bearer prefix in the credential.
            </span>
          </label>
        )}
        {server?.credential_present && (
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={clear}
              onChange={(e) => {
                setClear(e.target.checked)
                if (e.target.checked) setCredential('')
              }}
            />
            <span>Remove the stored credential</span>
          </label>
        )}
        <label className="policy-option">
          <input type="checkbox" checked={allowed} onChange={(e) => setAllowed(e.target.checked)} />
          <span>
            <strong>Approve this integration for members</strong>
            <small>Individual tool policies still apply. Admins can use all enabled tools.</small>
          </span>
        </label>
        {error && <ErrorNotice error={error} />}
        <div className="modal-actions">
          <Button variant="secondary" type="button" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={busy} icon={server ? 'check' : 'plug'}>
            {server ? 'Save settings' : 'Connect integration'}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
function Search({
  value,
  onChange,
  placeholder,
}: {
  value: string
  onChange: (value: string) => void
  placeholder: string
}) {
  return (
    <div className="search-field">
      <Icon name="search" size={17} />
      <input
        type="search"
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  )
}

function Team({ user, notify }: { user: User; notify: Notify }) {
  const { data, error, loading, reload } = useData(async () => list(await api<User[]>('/members')))
  const [inviting, setInviting] = useState(false),
    [busy, setBusy] = useState<string | null>(null),
    [query, setQuery] = useState('')
  const admin = user.role === 'admin'
  const update = async (member: User, changes: Partial<User>) => {
    setBusy(member.id)
    try {
      await api(`/members/${member.id}`, send('PATCH', changes))
      notify('Team access updated.')
      reload()
    } catch (err) {
      notify((err as Error).message, true)
    } finally {
      setBusy(null)
    }
  }
  const filtered = (data || []).filter((x) => x.email.toLowerCase().includes(query.toLowerCase()))
  return (
    <div className="page-content">
      <PageHeading
        eyebrow="PEOPLE & PERMISSIONS"
        title="Good work takes a team."
        description="Give each person the access they need, with clear boundaries."
        action={
          admin ? (
            <Button icon="plus" onClick={() => setInviting(true)}>
              Invite teammate
            </Button>
          ) : undefined
        }
      />
      <div className="permission-cards">
        <div>
          <span className="permission-icon">
            <Icon name="shield" />
          </span>
          <div>
            <h3>Admins</h3>
            <p>Manage integrations, credentials, team access, and all tools.</p>
          </div>
        </div>
        <div>
          <span className="permission-icon member-icon">
            <Icon name="users" />
          </span>
          <div>
            <h3>Members</h3>
            <p>Use approved tools and see their own keys and activity.</p>
          </div>
        </div>
      </div>
      {error && <ErrorNotice error={error} retry={reload} />}
      <div className="section-toolbar">
        <Search value={query} onChange={setQuery} placeholder="Search teammates…" />
        <span className="toolbar-note">
          {data?.filter((x) => x.active !== false).length || 0} active people
        </span>
      </div>
      <div className="panel table-panel">
        {loading && !data ? (
          <Loading />
        ) : !filtered.length ? (
          <Empty
            icon="users"
            title="No teammates found"
            description={
              query ? 'Try a different email address.' : 'Your team directory will appear here.'
            }
          />
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Teammate</th>
                  <th>Role</th>
                  <th>Access</th>
                  <th>Joined</th>
                  {admin && <th className="align-right">Manage</th>}
                </tr>
              </thead>
              <tbody>
                {filtered.map((member) => (
                  <tr key={member.id}>
                    <td>
                      <div className="person-cell">
                        <span className="user-avatar">{initials(member.email)}</span>
                        <div>
                          <strong>{member.email}</strong>
                          {member.id === user.id && <span>You</span>}
                        </div>
                      </div>
                    </td>
                    <td>
                      {admin ? (
                        <select
                          aria-label={`Role for ${member.email}`}
                          value={member.role}
                          disabled={busy === member.id || member.id === user.id}
                          onChange={(e) => update(member, { role: e.target.value })}
                        >
                          <option value="member">Member</option>
                          <option value="admin">Admin</option>
                        </select>
                      ) : (
                        <span className="role-chip">{member.role}</span>
                      )}
                    </td>
                    <td>
                      <Badge value={member.active === false ? 'Inactive' : 'Active'} />
                    </td>
                    <td className="muted">{date(member.created_at)}</td>
                    {admin && (
                      <td className="align-right">
                        <Button
                          variant="ghost"
                          busy={busy === member.id}
                          disabled={member.id === user.id}
                          onClick={() => update(member, { active: member.active === false })}
                        >
                          {member.active === false ? 'Reactivate' : 'Deactivate'}
                        </Button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {inviting && <InviteForm onClose={() => setInviting(false)} notify={notify} />}
    </div>
  )
}
function InviteForm({ onClose, notify }: { onClose: () => void; notify: Notify }) {
  const [email, setEmail] = useState(''),
    [role, setRole] = useState('member'),
    [result, setResult] = useState<{ url: string; expires_at: string } | null>(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      setResult(await api('/invitations', send('POST', { email, role })))
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog
      title={result ? 'An invitation, ready to share.' : 'Invite a teammate'}
      description={
        result
          ? `Share this private link with ${email}.`
          : 'Create a private invitation link for someone on your team.'
      }
      onClose={onClose}
    >
      {result ? (
        <div className="modal-form">
          <div className="notice">
            <Icon name="users" />
            <span>
              The invitation was created. Share the link yourself; no email has been sent.
            </span>
          </div>
          <label>
            Invitation link
            <input readOnly value={result.url} onFocus={(e) => e.target.select()} />
          </label>
          <p className="field-hint">Expires {date(result.expires_at, true)}</p>
          <div className="modal-actions">
            <Button variant="secondary" onClick={onClose}>
              Done
            </Button>
            <Button icon="copy" onClick={() => copy(result.url, notify)}>
              Copy invitation
            </Button>
          </div>
        </div>
      ) : (
        <form className="modal-form" onSubmit={submit}>
          <label>
            Email address
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="teammate@company.com"
              required
            />
          </label>
          <label>
            Workspace role
            <select value={role} onChange={(e) => setRole(e.target.value)}>
              <option value="member">Member — approved tools</option>
              <option value="admin">Admin — full workspace access</option>
            </select>
          </label>
          {error && <ErrorNotice error={error} />}
          <div className="modal-actions">
            <Button variant="secondary" type="button" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" busy={busy} icon="plus">
              Create invitation
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  )
}
async function copy(value: string, notify: Notify) {
  try {
    await navigator.clipboard.writeText(value)
    notify('Copied to clipboard.')
  } catch {
    notify('Clipboard is unavailable. Select and copy the value manually.', true)
  }
}

function Keys({ user, notify }: { user: User; notify: Notify }) {
  const { data, error, loading, reload } = useData(async () => list(await api<ApiKey[]>('/keys')))
  const [creating, setCreating] = useState(false),
    [revoking, setRevoking] = useState<ApiKey | null>(null),
    [busy, setBusy] = useState(false)
  const active = data?.filter((x) => !x.revoked_at) || []
  const revoke = async () => {
    if (!revoking) return
    setBusy(true)
    try {
      await api(`/keys/${revoking.id}`, send('DELETE'))
      notify('API key revoked.')
      setRevoking(null)
      reload()
    } catch (err) {
      notify((err as Error).message, true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="page-content">
      <PageHeading
        eyebrow="PROGRAMMATIC ACCESS"
        title="A key to the right things."
        description="Connect MCP clients with personal, revocable API keys."
        action={
          <Button icon="plus" onClick={() => setCreating(true)}>
            Create API key
          </Button>
        }
      />
      <div className="notice key-notice">
        <Icon name="shield" />
        <div>
          <strong>Your permissions travel with your key.</strong>
          <p>
            Keys inherit their owner's current role and tool approvals. Full keys are shown only
            once.
          </p>
        </div>
      </div>
      {error && <ErrorNotice error={error} retry={reload} />}
      <div className="panel table-panel">
        <div className="panel-heading">
          <div>
            <h2>Workspace keys</h2>
            <p>
              {active.length} active {active.length === 1 ? 'key' : 'keys'}
              {user.role === 'admin' ? ' across your team' : ' for your account'}.
            </p>
          </div>
        </div>
        {loading && !data ? (
          <Loading />
        ) : !data?.length ? (
          <Empty
            icon="key"
            title="Create your first API key"
            description="Use a key to connect an MCP client to this gateway under your identity."
            action={
              <Button variant="secondary" icon="plus" onClick={() => setCreating(true)}>
                Create API key
              </Button>
            }
          />
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Key</th>
                  <th>Owner</th>
                  <th>Last used</th>
                  <th>Status</th>
                  <th className="align-right">Action</th>
                </tr>
              </thead>
              <tbody>
                {data.map((key) => (
                  <tr key={key.id}>
                    <td>
                      <div className="key-cell">
                        <Icon name="key" size={19} />
                        <div>
                          <strong>{key.label}</strong>
                          <code>{key.prefix}••••••••</code>
                        </div>
                      </div>
                    </td>
                    <td>{key.email || (key.user_id === user.id ? user.email : key.user_id)}</td>
                    <td className="muted">{key.last_used ? date(key.last_used) : 'Never used'}</td>
                    <td>
                      <Badge value={key.revoked_at ? 'Revoked' : 'Active'} />
                    </td>
                    <td className="align-right">
                      {!key.revoked_at ? (
                        <Button variant="ghost" onClick={() => setRevoking(key)}>
                          Revoke
                        </Button>
                      ) : (
                        <span className="muted">{date(key.revoked_at)}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <section className="panel endpoint-panel">
        <div>
          <span className="endpoint-icon">
            <Icon name="terminal" size={24} />
          </span>
          <div>
            <h2>One endpoint for your MCP client</h2>
            <p>Use Streamable HTTP with an Authorization bearer token.</p>
          </div>
        </div>
        <code>{`${window.location.origin}/mcp`}</code>
        <Button
          variant="secondary"
          icon="copy"
          onClick={() => copy(`${window.location.origin}/mcp`, notify)}
        >
          Copy endpoint
        </Button>
      </section>
      {creating && (
        <KeyForm
          user={user}
          onClose={() => setCreating(false)}
          onCreated={reload}
          notify={notify}
        />
      )}{' '}
      {revoking && (
        <Dialog
          title={`Revoke “${revoking.label}”?`}
          description="Clients using this key will immediately lose access. You can create a replacement key at any time."
          onClose={() => setRevoking(null)}
        >
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setRevoking(null)}>
              Keep key
            </Button>
            <Button variant="danger" busy={busy} onClick={revoke} icon="key">
              Revoke key
            </Button>
          </div>
        </Dialog>
      )}
    </div>
  )
}
function KeyForm({
  user,
  onClose,
  onCreated,
  notify,
}: {
  user: User
  onClose: () => void
  onCreated: () => void
  notify: Notify
}) {
  const [label, setLabel] = useState(''),
    [owner, setOwner] = useState(user.id),
    [members, setMembers] = useState<User[]>([]),
    [result, setResult] = useState<{ key: string } | null>(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  useEffect(() => {
    if (user.role === 'admin')
      api<User[]>('/members')
        .then((x) => setMembers(list(x).filter((x) => x.active !== false)))
        .catch(() => {})
  }, [user.role])
  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      setResult(
        await api(
          '/keys',
          send('POST', { label, ...(user.role === 'admin' ? { user_id: owner } : {}) }),
        ),
      )
      onCreated()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog
      title={result ? 'Keep this key somewhere safe.' : 'Create an API key'}
      description={
        result
          ? 'This is the only time the full key will be displayed.'
          : 'A descriptive label makes your client easy to identify in the activity log.'
      }
      onClose={onClose}
    >
      {result ? (
        <div className="modal-form">
          <div className="notice key-reveal-notice">
            <Icon name="lock" />
            <span>
              Store this secret securely. It cannot be recovered after you close this dialog.
            </span>
          </div>
          <label>
            Your new API key
            <textarea
              className="secret-value"
              readOnly
              value={result.key}
              rows={3}
              onFocus={(e) => e.target.select()}
            />
          </label>
          <div className="modal-actions">
            <Button variant="secondary" onClick={onClose}>
              I've saved my key
            </Button>
            <Button icon="copy" onClick={() => copy(result.key, notify)}>
              Copy key
            </Button>
          </div>
        </div>
      ) : (
        <form className="modal-form" onSubmit={submit}>
          <label>
            Key label
            <input
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="e.g. Claude Desktop · work laptop"
              maxLength={100}
              required
            />
          </label>
          {user.role === 'admin' && (
            <label>
              Key owner
              <select value={owner} onChange={(e) => setOwner(e.target.value)}>
                {!members.length && <option value={user.id}>{user.email}</option>}
                {members.map((member) => (
                  <option key={member.id} value={member.id}>
                    {member.email} · {member.role}
                  </option>
                ))}
              </select>
            </label>
          )}
          {error && <ErrorNotice error={error} />}
          <div className="modal-actions">
            <Button variant="secondary" type="button" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" busy={busy} icon="key">
              Create key
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  )
}

function AuditLog({ user }: { user: User }) {
  const [actorFilter, setActorFilter] = useState(''),
    [serverFilter, setServerFilter] = useState('')
  const { data: servers } = useData(async () => list(await api<Server[]>('/servers')))
  const { data: members } = useData(async () =>
    user.role === 'admin' ? list(await api<User[]>('/members')) : [],
  )
  const [outcome, setOutcome] = useState(''),
    [offset, setOffset] = useState(0),
    [selected, setSelected] = useState<Audit | null>(null),
    [query, setQuery] = useState(''),
    [detailError, setDetailError] = useState('')
  const { data, error, loading, reload } = useData(async () =>
    api<{ items: Audit[]; total: number }>(
      `/audit?limit=25&offset=${offset}${outcome ? `&outcome=${encodeURIComponent(outcome)}` : ''}${actorFilter ? `&user_id=${encodeURIComponent(actorFilter)}` : ''}${serverFilter ? `&server_id=${encodeURIComponent(serverFilter)}` : ''}`,
    ),
  )
  useEffect(() => {
    reload()
  }, [outcome, offset, actorFilter, serverFilter, reload])
  const open = async (call: Audit) => {
    setSelected(call)
    setDetailError('')
    try {
      const detail = await api<Audit>(`/audit/${call.id}`)
      setSelected((current) => (current?.id === call.id ? detail : current))
    } catch (err) {
      setDetailError((err as Error).message)
    }
  }
  const filtered = (data?.items || []).filter((call) =>
    `${call.email} ${call.exposed_name} ${call.server_name} ${call.tool_name}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  )
  return (
    <div className="page-content">
      <PageHeading
        eyebrow="A RECORD YOU CAN TRUST"
        title="Every action has a story."
        description="Follow each tool call from identity and policy to its final outcome."
        action={
          <Button variant="secondary" icon="refresh" busy={loading} onClick={reload}>
            Refresh log
          </Button>
        }
      />
      {error && <ErrorNotice error={error} retry={reload} />}
      <div className="section-toolbar">
        <Search value={query} onChange={setQuery} placeholder="Search this page of activity…" />
        <div className="toolbar-filters">
          {user.role === 'admin' && (
            <select
              aria-label="Filter by actor"
              value={actorFilter}
              onChange={(e) => {
                setActorFilter(e.target.value)
                setOffset(0)
              }}
            >
              <option value="">All actors</option>
              {members?.map((member) => (
                <option key={member.id} value={member.id}>
                  {member.email}
                </option>
              ))}
            </select>
          )}
          <select
            aria-label="Filter by integration"
            value={serverFilter}
            onChange={(e) => {
              setServerFilter(e.target.value)
              setOffset(0)
            }}
          >
            <option value="">All integrations</option>
            {servers?.map((server) => (
              <option key={server.id} value={server.id}>
                {server.name}
              </option>
            ))}
          </select>
          <select
            aria-label="Filter by outcome"
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value)
              setOffset(0)
            }}
          >
            <option value="">All outcomes</option>
            <option value="SUCCESS">Success</option>
            <option value="DENIED">Denied</option>
            <option value="UPSTREAM_ERROR">Source error</option>
            <option value="UPSTREAM_TIMEOUT">Timed out</option>
            <option value="UPSTREAM_UNREACHABLE">Source unavailable</option>
            <option value="UNKNOWN">Outcome uncertain</option>
          </select>
          <span className="toolbar-note">{data?.total || 0} recorded calls</span>
        </div>
      </div>
      <div className="panel table-panel">
        {loading && !data ? (
          <Loading />
        ) : !filtered.length ? (
          <Empty
            icon="history"
            title="No activity to show"
            description={
              query || outcome
                ? 'Adjust your search or outcome filter.'
                : 'Call a tool through the assistant or MCP endpoint to see its full trace here.'
            }
          />
        ) : (
          <div className="table-scroll">
            <table className="audit-table">
              <thead>
                <tr>
                  <th>Tool call</th>
                  <th>Actor</th>
                  <th>Outcome</th>
                  <th>Duration</th>
                  <th>Time</th>
                  <th>
                    <span className="sr-only">Details</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((call) => (
                  <tr key={call.id}>
                    <td>
                      <strong>{call.exposed_name || call.tool_name || 'Unknown tool'}</strong>
                      <span className="cell-subtitle">
                        {call.server_name || 'No route selected'} · {call.channel || 'MCP'}
                      </span>
                    </td>
                    <td>{call.email || call.user_id || 'Unknown'}</td>
                    <td>
                      <Badge value={call.outcome} />
                    </td>
                    <td className="muted">
                      {call.duration_ms == null ? '—' : `${Math.round(call.duration_ms)} ms`}
                    </td>
                    <td className="muted">{date(call.started_at)}</td>
                    <td>
                      <button
                        className="icon-button"
                        aria-label={`Inspect ${call.exposed_name || call.tool_name} call at ${date(call.started_at)}`}
                        onClick={() => open(call)}
                      >
                        <Icon name="chevron" size={18} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="pagination">
          <span>
            {data?.total
              ? `${offset + 1}–${Math.min(offset + 25, data.total)} of ${data.total}`
              : '0 calls'}
          </span>
          <div>
            <Button
              variant="ghost"
              disabled={offset === 0 || loading}
              onClick={() => setOffset(Math.max(0, offset - 25))}
            >
              Previous
            </Button>
            <Button
              variant="ghost"
              disabled={!data || offset + 25 >= data.total || loading}
              onClick={() => setOffset(offset + 25)}
            >
              Next
            </Button>
          </div>
        </div>
      </div>
      {selected && (
        <AuditDetail call={selected} error={detailError} onClose={() => setSelected(null)} />
      )}
    </div>
  )
}
function AuditDetail({
  call,
  error,
  onClose,
}: {
  call: Audit
  error?: string
  onClose: () => void
}) {
  return (
    <Dialog
      title="The full call trace"
      description={`${call.exposed_name || call.tool_name || 'Tool call'} · ${date(call.started_at, true)}`}
      onClose={onClose}
      wide
    >
      {error && <ErrorNotice error={error} />}
      <div className="trace-flow">
        <TraceStep
          number="1"
          icon="users"
          title="Actor"
          value={call.email || call.user_id || 'Unknown identity'}
          note={`Channel: ${call.channel || 'MCP'}`}
        />
        <TraceStep
          number="2"
          icon="shield"
          title="Policy"
          value={
            typeof call.policy_decision === 'string'
              ? call.policy_decision
              : call.policy_decision
                ? pretty(call.policy_decision)
                : 'See recorded decision'
          }
          note="Access decision recorded"
        />
        <TraceStep
          number="3"
          icon="plug"
          title="Route"
          value={call.server_name || 'No upstream selected'}
          note={`Original tool: ${call.tool_name || 'Not recorded'}`}
        />
        <TraceStep
          number="4"
          icon="check"
          title="Outcome"
          value={call.outcome}
          note={
            call.duration_ms == null
              ? 'No duration recorded'
              : `${Math.round(call.duration_ms)} ms elapsed`
          }
        />
      </div>
      <div className="audit-detail-body">
        {call.error && <ErrorNotice error={call.error} />}
        <div className="detail-meta">
          <div>
            <span>Call ID</span>
            <code>{call.id}</code>
          </div>
          <div>
            <span>Finished</span>
            <strong>{date(call.finished_at, true)}</strong>
          </div>
        </div>
        <h3>Sanitized arguments</h3>
        <JsonBlock value={call.argument_summary || {}} />
        <h3>Policy decision</h3>
        <JsonBlock value={call.policy_decision || 'No additional policy details recorded.'} />
      </div>
      <div className="modal-actions">
        <Button variant="secondary" onClick={onClose}>
          Close trace
        </Button>
      </div>
    </Dialog>
  )
}
function TraceStep({
  number,
  icon,
  title,
  value,
  note,
}: {
  number: string
  icon: IconName
  title: string
  value: string
  note: string
}) {
  return (
    <div className="trace-step">
      <div className="trace-step-heading">
        <span>{number}</span>
        <Icon name={icon} size={17} />
      </div>
      <h3>{title}</h3>
      <strong>{value}</strong>
      <p>{note}</p>
    </div>
  )
}

function Assistant({ notify }: { notify: Notify }) {
  const {
    data: provider,
    error: providerError,
    loading: providerLoading,
    reload: reloadProvider,
  } = useData(async () => api<{ chat_configured?: boolean }>('/overview'))
  const chatReady = !providerLoading && !providerError && provider?.chat_configured === true
  const { data: conversations, reload } = useData(async () =>
    list(await api<Conversation[]>('/conversations')),
  )
  const [conversationId, setConversationId] = useState<string | undefined>(),
    [messages, setMessages] = useState<ChatMessage[]>([]),
    [input, setInput] = useState(''),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [loadingConversation, setLoadingConversation] = useState(false)
  const messagesEnd = useRef<HTMLDivElement>(null),
    inputRef = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    messagesEnd.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [messages, busy])
  const submit = async (event?: FormEvent, prompt?: string) => {
    event?.preventDefault()
    const message = (prompt || input).trim()
    if (!message || busy || !chatReady) return
    setInput('')
    setError('')
    setBusy(true)
    setMessages((previous) => [...previous, { role: 'user', content: message }])
    try {
      const result = await api<{
        conversation_id: string
        answer: string
        tool_calls?: ToolCall[]
        error?: string
      }>(
        '/chat',
        send('POST', { message, ...(conversationId ? { conversation_id: conversationId } : {}) }),
      )
      setConversationId(result.conversation_id)
      setMessages((previous) => [
        ...previous,
        { role: 'assistant', content: result.answer, tool_calls: result.tool_calls },
      ])
      if (result.error) setError(result.error)
      reload()
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
      inputRef.current?.focus()
    }
  }
  const loadConversation = async (conversation: Conversation) => {
    setLoadingConversation(true)
    setError('')
    try {
      const detail = await api<Conversation>(`/conversations/${conversation.id}`)
      setMessages(detail.messages || [])
      setConversationId(conversation.id)
    } catch (err) {
      notify((err as Error).message, true)
    } finally {
      setLoadingConversation(false)
    }
  }
  const fresh = () => {
    setMessages([])
    setConversationId(undefined)
    setError('')
    inputRef.current?.focus()
  }
  return (
    <div className="page-content assistant-page">
      <PageHeading
        eyebrow="A LITTLE HELP, A LOT OF POSSIBILITY"
        title="Your operations copilot."
        description="Ask about your business. Let approved tools do the useful work."
        action={
          <Button variant="secondary" icon="plus" onClick={fresh} disabled={busy}>
            New conversation
          </Button>
        }
      />
      <div className="assistant-layout">
        <section className="panel chat-panel">
          <div className="chat-top">
            <span className="assistant-mark">
              <Icon name="spark" size={18} />
            </span>
            <div>
              <strong>Urumi assistant</strong>
              <span>Uses tools available to your account</span>
            </div>
            <span className="chat-secure">
              <Icon name="shield" size={15} />
              Policy checked
            </span>
          </div>
          <div
            className={`messages ${!messages.length ? 'messages-empty' : ''}`}
            aria-live="polite"
            aria-relevant="additions"
          >
            {loadingConversation ? (
              <Loading />
            ) : !messages.length ? (
              <div className="assistant-welcome">
                <span className="welcome-spark">
                  <Icon name="spark" size={34} />
                </span>
                <h2>What can we move forward?</h2>
                <p>
                  Start with a question about orders, inventory, or your connected services. Tool
                  availability depends on your role and integration policies.
                </p>
                <div className="prompt-suggestions">
                  {[
                    'What tools can I use?',
                    'Check which products are low on stock',
                    'Summarize recent orders',
                  ].map((prompt) => (
                    <button
                      key={prompt}
                      onClick={() => {
                        setInput(prompt)
                        inputRef.current?.focus()
                      }}
                    >
                      <Icon
                        name={
                          prompt.includes('tools')
                            ? 'terminal'
                            : prompt.includes('stock')
                              ? 'plug'
                              : 'activity'
                        }
                        size={18}
                      />
                      <span>{prompt}</span>
                      <Icon name="arrow" size={15} />
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((message, index) => (
                <div
                  className={`chat-message ${message.role === 'user' ? 'message-user' : 'message-assistant'}`}
                  key={index}
                >
                  <span className="message-avatar">
                    {message.role === 'user' ? (
                      <Icon name="users" size={17} />
                    ) : (
                      <Icon name="spark" size={17} />
                    )}
                  </span>
                  <div className="message-content">
                    <span className="message-author">
                      {message.role === 'user' ? 'You' : 'Urumi assistant'}
                    </span>
                    {(message.content || message.answer || message.message) && (
                      <p>{message.content || message.answer || message.message}</p>
                    )}
                    {message.tool_calls?.map((call, toolIndex) => (
                      <ToolCallCard key={toolIndex} call={call} />
                    ))}
                  </div>
                </div>
              ))
            )}
            {busy && (
              <div className="chat-message message-assistant">
                <span className="message-avatar">
                  <Icon name="spark" size={17} />
                </span>
                <div className="thinking" role="status">
                  <span />
                  <span />
                  <span />
                  <small>Working with your approved tools</small>
                </div>
              </div>
            )}
            <div ref={messagesEnd} />
          </div>
          <div className="chat-composer-wrap">
            {providerLoading ? (
              <div className="notice provider-notice" role="status">
                <span className="spinner" />
                <span>Checking assistant availability…</span>
              </div>
            ) : providerError ? (
              <ErrorNotice
                error={`Assistant availability could not be verified. ${providerError}`}
                retry={reloadProvider}
              />
            ) : (
              !chatReady && (
                <div className="notice provider-notice">
                  <Icon name="spark" size={18} />
                  <span>
                    Your model provider is not connected yet. A workspace administrator can enable
                    the assistant.
                  </span>
                </div>
              )
            )}
            {error && <ErrorNotice error={error} />}
            <form className="chat-composer" onSubmit={submit}>
              <textarea
                ref={inputRef}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    submit()
                  }
                }}
                placeholder="Ask your operations assistant…"
                aria-label="Message to the assistant"
                rows={2}
                maxLength={8000}
                disabled={busy || loadingConversation || !chatReady}
              />
              <button
                className="send-button"
                type="submit"
                disabled={!input.trim() || busy || loadingConversation || !chatReady}
                aria-label="Send message"
              >
                {busy ? <span className="spinner" /> : <Icon name="send" size={19} />}
              </button>
            </form>
            <p className="composer-hint">
              Enter to send · Shift + Enter for a new line. Review important results before acting.
            </p>
          </div>
        </section>
        <aside className="assistant-side">
          <section className="panel assistant-context">
            <span className="context-icon">
              <Icon name="shield" size={23} />
            </span>
            <h3>A thoughtful connection.</h3>
            <p>
              Your assistant only sees approved tools. The gateway checks access and supplies
              credentials securely for every call.
            </p>
            <div className="context-step">
              <Icon name="users" size={17} />
              <span>Your identity</span>
              <Icon name="check" size={14} />
            </div>
            <div className="context-step">
              <Icon name="shield" size={17} />
              <span>Tool access policy</span>
              <Icon name="check" size={14} />
            </div>
            <div className="context-step">
              <Icon name="history" size={17} />
              <span>Recorded audit trail</span>
              <Icon name="check" size={14} />
            </div>
          </section>
          <section className="panel conversation-list">
            <div className="panel-heading">
              <h3>Recent conversations</h3>
            </div>
            {conversations?.length ? (
              conversations.slice(0, 10).map((conversation) => (
                <button
                  disabled={busy || loadingConversation}
                  key={conversation.id}
                  className={conversationId === conversation.id ? 'conversation-active' : ''}
                  onClick={() => loadConversation(conversation)}
                >
                  <Icon name="history" size={16} />
                  <span>
                    {conversation.title || 'Operations conversation'}
                    <small>{date(conversation.updated_at || conversation.created_at)}</small>
                  </span>
                </button>
              ))
            ) : (
              <p className="conversation-empty">
                Your conversations will appear here after your first message.
              </p>
            )}
          </section>
        </aside>
      </div>
    </div>
  )
}
function ToolCallCard({ call }: { call: ToolCall }) {
  return (
    <details className="tool-call-card">
      <summary>
        <span>
          <Icon name="terminal" size={16} />
          <code>{call.name}</code>
          {call.is_error && <Badge value="Error" />}
        </span>
        <span>
          Inspect call
          <Icon name="chevron" size={14} />
        </span>
      </summary>
      <div>
        <h4>Arguments</h4>
        <JsonBlock value={call.arguments || {}} />
        <h4>Result</h4>
        <JsonBlock value={call.result || 'No result returned.'} />
        {call.audit_id && (
          <p className="field-hint">
            Audit reference: <code>{call.audit_id}</code>
          </p>
        )}
      </div>
    </details>
  )
}
