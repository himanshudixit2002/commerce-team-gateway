import { useEffect, useMemo, useRef, useState } from 'react'
import { api, Audit, send, User } from './api'
import {
  Badge,
  Button,
  Dialog,
  Empty,
  ErrorNotice,
  Icon,
  JsonBlock,
  Loading,
  PageHeading,
  useData,
} from './ui'
import './order-review.css'

type ReviewSource = {
  key: 'woo' | 'handbook' | 'fulfillment'
  name: string
  status: 'AVAILABLE' | 'UNAVAILABLE' | 'CHANGED' | 'NOT_NEEDED'
  version?: string
  checked_at?: string
  audit_ids: string[]
  demo_data?: boolean
  error?: string
  config_version?: number
  catalog_version?: number
}
type Order = {
  id: number | string
  status: string
  payment_method: string
  currency: string
  total: string
  date_created?: string
  date_created_gmt?: string
  date_modified_gmt?: string
  review_reason?: string
  line_items?: { name?: string; sku?: string; quantity?: number }[]
}
type ReviewAction = {
  id: string
  order_id: number | string
  status:
    'PROPOSED' | 'BLOCKED' | 'APPLYING' | 'APPLIED' | 'STALE' | 'EXPIRED' | 'UNKNOWN' | 'FAILED'
  reason: string
  blockers: string[]
  target_status: string
  evidence: { policy?: unknown; fulfillment?: unknown }
  audit_ids: string[]
  approved_email?: string
  approved_at?: string
  finished_at?: string
  result?: unknown
}
type Review = {
  id: string
  created_at: string
  expires_at: string
  updated_at?: string
  status: 'READY' | 'INCOMPLETE'
  email: string
  user_id: string
  scope: {
    orders?: Order[]
    store_timezone?: string | null
    start_inclusive?: string | null
    end_exclusive?: string | null
    reported_total?: number | null
    total_pages?: number | null
    has_more: boolean
    page: number
    per_page: number
    orders_scanned?: number
    coverage: string
  }
  sources: ReviewSource[]
  warnings: string[]
  actions: ReviewAction[]
}
type RehearsalResult = {
  can_apply: boolean
  checks: { key: string; label: string; passed: boolean; reason: string }[]
  notice: string
  limitations?: string[] | string
}
type Notify = (message: string, error?: boolean) => void

function time(value?: string | null, timezone?: string | null, dateOnly = false) {
  if (!value) return 'Not recorded'
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return value
  try {
    return new Intl.DateTimeFormat(undefined, {
      ...(dateOnly ? { dateStyle: 'medium' } : { dateStyle: 'medium', timeStyle: 'short' }),
      ...(timezone ? { timeZone: timezone } : {}),
    }).format(parsed)
  } catch {
    return value
  }
}
function money(value: string, currency: string) {
  if (value == null || String(value).trim() === '') return 'Amount not reported'
  const amount = Number(value)
  if (!Number.isFinite(amount)) return `${currency} ${value}`
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount)
  } catch {
    return `${currency} ${value}`
  }
}
function label(value: string) {
  return value.toLowerCase().replaceAll('_', ' ').replaceAll('-', ' ')
}
function expired(review: Review, now: number) {
  const limit = new Date(review.expires_at).getTime()
  return !Number.isFinite(limit) || limit <= now
}
function scopeVerified(review: Review) {
  return Boolean(
    review.scope.store_timezone &&
    review.scope.start_inclusive &&
    review.scope.end_exclusive &&
    Number.isFinite(new Date(review.scope.start_inclusive).getTime()) &&
    Number.isFinite(new Date(review.scope.end_exclusive).getTime()),
  )
}
function complete(review: Review) {
  return (
    review.status === 'READY' &&
    scopeVerified(review) &&
    ['woo', 'handbook', 'fulfillment'].every((key) =>
      review.sources.some(
        (source) => source.key === key && ['AVAILABLE', 'NOT_NEEDED'].includes(source.status),
      ),
    )
  )
}
function approveAllowed(review: Review, action: ReviewAction, user: User, now: number) {
  return (
    user.role === 'admin' &&
    complete(review) &&
    review.sources.every((source) => source.status === 'AVAILABLE') &&
    !expired(review, now) &&
    action.status === 'PROPOSED' &&
    !action.blockers?.length &&
    action.target_status === 'on-hold'
  )
}
function StatePill({ state }: { state: string }) {
  return (
    <span
      className={`order-review-state ${['READY', 'AVAILABLE', 'APPLIED'].includes(state) ? 'review-state-ready' : ['INCOMPLETE', 'UNAVAILABLE', 'CHANGED', 'BLOCKED', 'STALE', 'EXPIRED', 'UNKNOWN', 'FAILED'].includes(state) ? 'review-state-blocked' : 'review-state-pending'}`}
    >
      <span />
      {state === 'READY'
        ? 'Evidence ready'
        : state === 'AVAILABLE'
          ? 'Available'
          : state === 'PROPOSED'
            ? 'Proposed'
            : label(state)}
    </span>
  )
}

export default function OrderReview({ user, notify }: { user: User; notify: Notify }) {
  const {
    data: history,
    error: historyError,
    loading: historyLoading,
    reload: reloadHistory,
  } = useData(() => api<{ items: Review[]; total: number }>('/order-reviews'))
  const [review, setReview] = useState<Review | null>(null),
    [loading, setLoading] = useState(false),
    [error, setError] = useState(''),
    [creating, setCreating] = useState(false)
  const [approval, setApproval] = useState<ReviewAction | null>(null),
    [audit, setAudit] = useState<Audit | null>(null),
    [auditLoading, setAuditLoading] = useState(false),
    [now, setNow] = useState(Date.now())
  const selection = useRef(0),
    detailHeading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 15000)
    return () => clearInterval(timer)
  }, [])
  const load = async (id: string, focus = true) => {
    const request = ++selection.current
    setLoading(true)
    setError('')
    try {
      const result = await api<Review>(`/order-reviews/${id}`)
      if (request === selection.current) {
        setReview(result)
        if (focus) window.setTimeout(() => detailHeading.current?.focus(), 0)
      }
    } catch (err) {
      if (request === selection.current) setError((err as Error).message)
    } finally {
      if (request === selection.current) setLoading(false)
    }
  }
  useEffect(() => {
    if (!review && !loading && !creating && history?.items.length)
      void load(history.items[0].id, false)
  }, [history])
  const create = async () => {
    ++selection.current
    setCreating(true)
    setError('')
    try {
      const result = await api<Review>('/order-reviews', send('POST', {}))
      setReview(result)
      reloadHistory()
      notify('Order review saved. Inspect its evidence and proposals.')
      window.setTimeout(() => detailHeading.current?.focus(), 0)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setCreating(false)
    }
  }
  const inspectAudit = async (id: string) => {
    setAuditLoading(true)
    try {
      setAudit(await api<Audit>(`/audit/${id}`))
    } catch (err) {
      notify(`Audit evidence is unavailable for your account here. ${(err as Error).message}`, true)
    } finally {
      setAuditLoading(false)
    }
  }
  const isExpired = review ? expired(review, now) : false
  const pending = review?.actions.filter((action) => action.status === 'PROPOSED').length || 0
  const sourceCount = review?.sources.filter((source) => source.status === 'AVAILABLE').length || 0
  const primary = (
    <Button icon="review" busy={creating} disabled={loading} onClick={create}>
      Review today’s orders
    </Button>
  )
  return (
    <div className="page-content order-review-page">
      <PageHeading
        eyebrow="EVIDENCE BEFORE ACTION"
        title="Orders worth a closer look."
        description="Bring orders, policy, and fulfillment context together. Approve one precise change at a time."
        action={primary}
      />
      {historyError && <ErrorNotice error={historyError} retry={reloadHistory} />}{' '}
      {error && (
        <ErrorNotice error={error} retry={review ? () => void load(review.id) : undefined} />
      )}
      <section className="order-review-intro">
        <div>
          <span className="order-review-kicker">
            <Icon name="review" size={15} />A CONNECTED ORDER REVIEW
          </span>
          <h2>
            From a question
            <br />
            to a considered decision.
          </h2>
          <p>
            The gateway gathers evidence from three sources under your identity. Proposals stay
            separate from the facts, and each approval checks the current state.
          </p>
          <div className="order-review-flow">
            <span>
              <Icon name="search" size={15} />
              Gather evidence
            </span>
            <Icon name="arrow" size={14} />
            <span>
              <Icon name="review" size={15} />
              Inspect proposals
            </span>
            <Icon name="arrow" size={14} />
            <span>
              <Icon name="shield" size={15} />
              Approve a change
            </span>
          </div>
        </div>
        <div className="order-review-principle">
          <span className="order-review-principle-icon">
            <Icon name="shield" size={27} />
          </span>
          <strong>One order. One decision.</strong>
          <p>
            Fresh evidence, a named approver, and an audit trail accompany every applied proposal.
          </p>
          <span>
            {user.role === 'admin'
              ? 'Administrator · review and approve'
              : 'Member · create and inspect reviews'}
          </span>
        </div>
      </section>
      <div className="order-review-workspace">
        <aside className="panel order-review-history">
          <div className="panel-heading">
            <div>
              <h2>Saved reviews</h2>
              <p>{user.role === 'admin' ? 'Across your workspace' : 'Created by you'}</p>
            </div>
            <button
              className="icon-button"
              aria-label="Refresh saved reviews"
              onClick={reloadHistory}
              disabled={historyLoading}
            >
              <Icon name="refresh" size={16} />
            </button>
          </div>
          {historyLoading && !history ? (
            <Loading />
          ) : history?.items.length ? (
            <div>
              {history.items.map((item) => (
                <button
                  key={item.id}
                  className={`order-review-history-item ${review?.id === item.id ? 'review-history-selected' : ''}`}
                  disabled={creating || loading}
                  onClick={() => void load(item.id)}
                >
                  <span className="review-history-top">
                    <Icon name="review" size={17} />
                    <strong>{time(item.created_at, item.scope?.store_timezone, true)}</strong>
                  </span>
                  <span>
                    {item.scope?.orders_scanned ?? '—'} orders · {item.actions?.length ?? 0}{' '}
                    proposals
                  </span>
                  <small>{item.email}</small>
                  <StatePill state={expired(item, now) ? 'EXPIRED' : item.status} />
                </button>
              ))}
            </div>
          ) : (
            <div className="order-review-history-empty">
              <Icon name="history" size={21} />
              <p>Your saved reviews will appear here after the first evidence check.</p>
            </div>
          )}
          {history && history.total > history.items.length && (
            <p className="order-review-history-limit">
              Showing the latest {history.items.length} of {history.total} saved reviews.
            </p>
          )}
        </aside>
        <div className="order-review-detail">
          {creating ? (
            <section className="panel order-review-gathering" role="status">
              <span className="spinner" />
              <h2>Gathering today’s evidence</h2>
              <p>
                Reading orders, merchant policy, and fulfillment context through the gateway. Each
                tool call will have an audit reference.
              </p>
              <div>
                <span>WooCommerce</span>
                <span>Operations handbook</span>
                <span>Fulfillment rules</span>
              </div>
            </section>
          ) : loading ? (
            <div className="panel">
              <Loading />
            </div>
          ) : !review ? (
            <section className="panel order-review-empty">
              <Empty
                icon="review"
                title="A clearer decision starts with evidence"
                description="Create a review of today’s latest order page. You’ll see the store’s actual time window, source availability, and any supported proposals."
                action={primary}
              />
            </section>
          ) : (
            <>
              <section className="panel order-review-summary">
                <div className="order-review-summary-top">
                  <div>
                    <span className="eyebrow">SAVED EVIDENCE</span>
                    <h2 ref={detailHeading} tabIndex={-1}>
                      {time(review.created_at, review.scope.store_timezone, true)} review
                    </h2>
                    <p>
                      Created by {review.email} ·{' '}
                      {time(review.created_at, review.scope.store_timezone)}
                    </p>
                  </div>
                  <StatePill state={isExpired ? 'EXPIRED' : review.status} />
                </div>
                <div className="order-review-numbers">
                  <div>
                    <strong>{review.scope.orders_scanned ?? '—'}</strong>
                    <span>Orders in this review</span>
                  </div>
                  <div>
                    <strong>{pending}</strong>
                    <span>Proposed changes</span>
                  </div>
                  <div>
                    <strong>
                      {sourceCount}
                      <small>/{review.sources.length}</small>
                    </strong>
                    <span>Sources available at capture</span>
                  </div>
                </div>
                <div className="order-review-scope">
                  <span>
                    <Icon name="globe" size={17} />
                    <strong>{review.scope.store_timezone || 'Store timezone unverified'}</strong>
                  </span>
                  <div>
                    <span>
                      From {time(review.scope.start_inclusive, review.scope.store_timezone)}{' '}
                      inclusive
                    </span>
                    <span>
                      to {time(review.scope.end_exclusive, review.scope.store_timezone)} exclusive
                    </span>
                  </div>
                  <span className="order-review-scope-tag">
                    {review.scope.page ? `Latest page · ${review.scope.page}` : 'Page unverified'}
                  </span>
                </div>
                <div className="order-review-coverage">
                  <Icon name="review" size={15} />
                  <p>
                    {scopeVerified(review) && review.scope.reported_total != null ? (
                      <>
                        Latest-page coverage: {review.scope.orders_scanned ?? '—'} of{' '}
                        {review.scope.reported_total} orders reported for this window.{' '}
                        {review.scope.has_more
                          ? 'Additional pages are outside this review.'
                          : 'The source reported no additional pages.'}
                      </>
                    ) : (
                      'Order coverage and the store time window could not be verified for this review.'
                    )}
                  </p>
                </div>
                {(isExpired || !complete(review) || review.warnings.length > 0) && (
                  <div className="order-review-warning">
                    <Icon name="activity" size={18} />
                    <div>
                      <strong>
                        {isExpired
                          ? 'This review has expired.'
                          : !complete(review)
                            ? 'The evidence needs an update.'
                            : 'Keep these source limits in view.'}
                      </strong>
                      {isExpired && (
                        <p>
                          Run a new review to gather current evidence before approving a change.
                        </p>
                      )}
                      {!complete(review) && (
                        <p>
                          Approvals are blocked until all required sources are available in a new
                          review.
                        </p>
                      )}
                      {review.warnings.map((warning, index) => (
                        <p key={index}>{warning}</p>
                      ))}
                    </div>
                  </div>
                )}
                <div className="order-review-expiry">
                  <Icon name="history" size={14} />
                  <span>
                    Approval window ends {time(review.expires_at, review.scope.store_timezone)}.
                  </span>
                  <button
                    className="text-link"
                    disabled={creating || loading}
                    onClick={() => void load(review.id)}
                  >
                    Refresh saved state
                    <Icon name="refresh" size={13} />
                  </button>
                </div>
              </section>
              <div className="order-review-sources">
                {review.sources.map((source) => (
                  <SourceCard
                    key={source.key}
                    source={source}
                    timezone={review.scope.store_timezone}
                    inspectAudit={inspectAudit}
                    auditLoading={auditLoading}
                  />
                ))}
              </div>
              <div className="order-review-section-title">
                <div>
                  <h2>The orders in this review</h2>
                  <p>Recorded facts and proposed changes have their own place.</p>
                </div>
                <span>{review.scope.orders_scanned ?? '—'} captured</span>
              </div>
              {(review.scope.orders || []).length ? (
                <div className="order-review-orders">
                  {(review.scope.orders || []).map((order) => {
                    const action = review.actions.find(
                      (item) => String(item.order_id) === String(order.id),
                    )
                    return (
                      <OrderCard
                        key={order.id}
                        order={order}
                        action={action}
                        review={review}
                        user={user}
                        now={now}
                        onApprove={() => action && setApproval(action)}
                        inspectAudit={inspectAudit}
                        auditLoading={auditLoading}
                      />
                    )
                  })}
                </div>
              ) : (
                <div className="panel">
                  <Empty
                    icon="review"
                    title="No orders returned for this window"
                    description="The saved scope and source status above explain the available evidence. A new review can check the current source state."
                  />
                </div>
              )}
              {review.actions.length > 0 && <SafetyRehearsal key={review.id} review={review} />}
            </>
          )}
        </div>
      </div>
      {approval && review && (
        <ApprovalDialog
          action={approval}
          review={review}
          user={user}
          onClose={() => setApproval(null)}
          onUpdated={(next) => {
            setReview(next)
            reloadHistory()
          }}
          notify={notify}
        />
      )}{' '}
      {audit && (
        <Dialog
          title="Tool call evidence"
          description={`${audit.exposed_name || audit.tool_name} · ${time(audit.started_at)}`}
          onClose={() => setAudit(null)}
          wide
        >
          <div className="order-review-audit">
            <div className="order-review-audit-header">
              <Badge value={audit.outcome} />
              <span>
                {audit.duration_ms == null
                  ? 'Duration not recorded'
                  : `${Math.round(audit.duration_ms)} ms`}
              </span>
            </div>
            <dl>
              <div>
                <dt>Actor</dt>
                <dd>{audit.email || 'Unknown identity'}</dd>
              </div>
              <div>
                <dt>Route</dt>
                <dd>{audit.server_name || 'No upstream selected'}</dd>
              </div>
              <div>
                <dt>Audit reference</dt>
                <dd>
                  <code>{audit.id}</code>
                </dd>
              </div>
            </dl>
            {audit.error && <ErrorNotice error={audit.error} />}
            <h3>Access decision</h3>
            <JsonBlock value={audit.policy_decision} />
            <h3>Sanitized arguments</h3>
            <JsonBlock value={audit.argument_summary} />
          </div>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setAudit(null)}>
              Close evidence
            </Button>
          </div>
        </Dialog>
      )}
    </div>
  )
}

function SourceCard({
  source,
  timezone,
  inspectAudit,
  auditLoading,
}: {
  source: ReviewSource
  timezone?: string | null
  inspectAudit: (id: string) => void
  auditLoading: boolean
}) {
  return (
    <section className="panel order-review-source">
      <div className="order-review-source-top">
        <span className={`order-review-source-icon source-icon-${source.key}`}>
          <Icon
            name={source.key === 'woo' ? 'plug' : source.key === 'handbook' ? 'review' : 'globe'}
            size={21}
          />
        </span>
        <StatePill state={source.status} />
      </div>
      <h3>{source.name}</h3>
      <p>
        {source.key === 'woo'
          ? 'Order records & store context'
          : source.key === 'handbook'
            ? 'Merchant policy & its version'
            : 'Independent fulfillment context'}
      </p>
      <div className="order-review-source-meta">
        <span>{source.version ? `Version ${source.version}` : 'Version not reported'}</span>
        {source.demo_data && <span className="order-review-demo-label">Demonstration data</span>}
      </div>
      <small>Checked {time(source.checked_at, timezone)}</small>
      {source.error && <div className="order-review-source-error">{source.error}</div>}
      <AuditReferences ids={source.audit_ids} inspect={inspectAudit} disabled={auditLoading} />
    </section>
  )
}
function AuditReferences({
  ids = [],
  inspect,
  disabled,
}: {
  ids?: string[]
  inspect: (id: string) => void
  disabled: boolean
}) {
  return ids.length ? (
    <div className="order-review-audit-links">
      {ids.map((id, index) => (
        <button
          key={id}
          onClick={() => inspect(id)}
          disabled={disabled}
          aria-label={`Inspect audit reference ${id}`}
        >
          <Icon name="history" size={12} />
          Call {index + 1}
          <Icon name="external" size={11} />
        </button>
      ))}
    </div>
  ) : (
    <span className="order-review-no-audit">No audit reference recorded</span>
  )
}
function OrderCard({
  order,
  action,
  review,
  user,
  now,
  onApprove,
  inspectAudit,
  auditLoading,
}: {
  order: Order
  action?: ReviewAction
  review: Review
  user: User
  now: number
  onApprove: () => void
  inspectAudit: (id: string) => void
  auditLoading: boolean
}) {
  const allowed = action ? approveAllowed(review, action, user, now) : false
  const created = order.date_created_gmt
    ? `${order.date_created_gmt.replace(/Z$/, '')}Z`
    : order.date_created
  return (
    <article className="panel order-review-order">
      <div className="order-review-order-header">
        <div>
          <span className="order-review-order-mark">
            <Icon name="review" size={19} />
          </span>
          <h3>Order #{order.id}</h3>
          <span className="order-review-current-status">Recorded {label(order.status)}</span>
        </div>
        <strong>{money(order.total, order.currency)}</strong>
      </div>
      <div className="order-review-order-columns">
        <section className="order-review-facts">
          <span className="order-review-section-label">
            <Icon name="check" size={14} />
            RECORDED FACTS
          </span>
          <dl>
            <div>
              <dt>Order status</dt>
              <dd>{label(order.status)}</dd>
            </div>
            <div>
              <dt>Payment method</dt>
              <dd>
                {order.payment_method === 'cod'
                  ? 'Cash on delivery'
                  : order.payment_method || 'Not reported'}
              </dd>
            </div>
            <div>
              <dt>Created in store time</dt>
              <dd>{time(created, review.scope.store_timezone)}</dd>
            </div>
            <div>
              <dt>Line items</dt>
              <dd>
                {order.line_items?.length
                  ? order.line_items.map((item, index) => (
                      <span key={index}>
                        {item.quantity ?? '?'} × {item.name || 'Unnamed item'}
                        {item.sku && <small>SKU {item.sku}</small>}
                      </span>
                    ))
                  : 'No line items reported'}
              </dd>
            </div>
          </dl>
          <p className="order-review-fact-origin">
            <Icon name="plug" size={12} />
            WooCommerce · captured at {time(review.created_at, review.scope.store_timezone)}
          </p>
        </section>
        <section
          className={`order-review-proposal ${action?.status === 'APPLIED' ? 'review-proposal-applied' : ''}`}
        >
          <span className="order-review-section-label">
            <Icon name="review" size={14} />
            {action?.status === 'APPLIED'
              ? 'APPLIED CHANGE'
              : action
                ? 'PROPOSED CHANGE'
                : 'READ ONLY'}
          </span>
          {action ? (
            <>
              <div className="order-review-proposal-heading">
                <h4>
                  {action.status === 'APPLIED' ? 'Order placed on hold' : 'Put this order on hold'}
                </h4>
                <StatePill state={action.status} />
              </div>
              <p>{action.reason}</p>
              <div className="order-review-transition">
                <span>{label(order.status)}</span>
                <Icon name="arrow" size={15} />
                <strong>on hold</strong>
              </div>
              {action.blockers?.length > 0 && (
                <ul className="order-review-blockers">
                  {action.blockers.map((blocker, index) => (
                    <li key={index}>
                      <Icon name="lock" size={12} />
                      {blocker}
                    </li>
                  ))}
                </ul>
              )}
              {action.status === 'APPLIED' ? (
                <div className="order-review-approved">
                  <Icon name="check" size={16} />
                  <span>
                    Approved by {action.approved_email || 'an administrator'}
                    <small>{time(action.approved_at, review.scope.store_timezone)}</small>
                  </span>
                </div>
              ) : action.status === 'UNKNOWN' ? (
                <div className="order-review-blocked-note">
                  <Icon name="activity" size={15} />
                  <span>
                    The outcome is uncertain. Inspect the audit evidence and current store state
                    before making another change.
                  </span>
                </div>
              ) : user.role !== 'admin' ? (
                <div className="order-review-blocked-note">
                  <Icon name="shield" size={15} />
                  <span>An administrator can approve a supported proposal.</span>
                </div>
              ) : (
                <Button
                  variant={allowed ? 'primary' : 'secondary'}
                  icon={allowed ? 'shield' : 'lock'}
                  disabled={!allowed}
                  onClick={onApprove}
                >
                  {allowed
                    ? `Review change for order #${order.id}`
                    : expired(review, now)
                      ? 'Review expired'
                      : 'Approval blocked'}
                </Button>
              )}
              <details className="order-review-evidence">
                <summary>
                  Inspect policy & fulfillment evidence
                  <Icon name="chevron" size={14} />
                </summary>
                <h5>Policy evidence</h5>
                <JsonBlock value={action.evidence?.policy} />
                <h5>Fulfillment evidence</h5>
                <JsonBlock value={action.evidence?.fulfillment} />
                {action.result !== undefined && (
                  <>
                    <h5>Recorded action result</h5>
                    <JsonBlock value={action.result} />
                  </>
                )}
              </details>
              <AuditReferences
                ids={action.audit_ids}
                inspect={inspectAudit}
                disabled={auditLoading}
              />
            </>
          ) : (
            <>
              <h4>No change proposed</h4>
              <p>
                This order remains in the read review. No supported on-hold proposal was recorded
                for it.
              </p>
              <div className="order-review-no-change">
                <Icon name="shield" size={21} />
                <span>Read-only order</span>
              </div>
            </>
          )}
        </section>
      </div>
    </article>
  )
}

function ApprovalDialog({
  action,
  review,
  user,
  onClose,
  onUpdated,
  notify,
}: {
  action: ReviewAction
  review: Review
  user: User
  onClose: () => void
  onUpdated: (review: Review) => void
  notify: Notify
}) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [acknowledged, setAcknowledged] = useState(false),
    [failed, setFailed] = useState(false)
  const order = (review.scope.orders || []).find(
    (order) => String(order.id) === String(action.order_id),
  )
  const approve = async () => {
    if (!acknowledged || failed || !approveAllowed(review, action, user, Date.now())) return
    setBusy(true)
    setError('')
    try {
      const next = await api<Review>(
        `/order-reviews/${review.id}/actions/${action.id}/approve`,
        send('POST', { acknowledge: true }),
      )
      onUpdated(next)
      const updated = next.actions.find((item) => item.id === action.id)
      if (updated?.status === 'APPLIED') {
        notify(`Order #${action.order_id} was placed on hold.`)
        onClose()
      } else {
        setFailed(true)
        setError(
          updated?.blockers?.join(' ') ||
            'The change was not confirmed. Inspect its recorded result before continuing.',
        )
      }
    } catch (err) {
      setFailed(true)
      setError((err as Error).message)
      try {
        onUpdated(await api<Review>(`/order-reviews/${review.id}`))
      } catch {
        /* preserve the approval error */
      }
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog
      title={`Put order #${action.order_id} on hold?`}
      description="Approve this specific status change. The gateway checks the current order, sources, policy, permissions, and review expiry before applying it."
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <div className="order-review-approval">
        <div className="order-review-approval-change">
          <span>{label(order?.status || 'recorded status')}</span>
          <Icon name="arrow" />
          <strong>on hold</strong>
        </div>
        <p>{action.reason}</p>
        <dl>
          <div>
            <dt>Order</dt>
            <dd>#{action.order_id}</dd>
          </div>
          <div>
            <dt>Approving as</dt>
            <dd>{user.email}</dd>
          </div>
          <div>
            <dt>Review expires</dt>
            <dd>{time(review.expires_at, review.scope.store_timezone)}</dd>
          </div>
        </dl>
        <div className="order-review-approval-note">
          <Icon name="shield" size={18} />
          <span>
            A changed order, unavailable source, changed policy, or expired review blocks this
            approval.
          </span>
        </div>
        <label className="policy-option">
          <input
            type="checkbox"
            checked={acknowledged}
            disabled={busy || failed}
            onChange={(event) => setAcknowledged(event.target.checked)}
          />
          <span>
            <strong>I approve placing order #{action.order_id} on hold.</strong>
            <small>Processing will pause pending verification under the recorded proposal.</small>
          </span>
        </label>
        {error && <ErrorNotice error={error} />}
      </div>
      <div className="modal-actions">
        <Button variant="secondary" disabled={busy} onClick={onClose}>
          {failed ? 'Close and inspect evidence' : 'Keep current status'}
        </Button>
        <Button
          busy={busy}
          icon="shield"
          disabled={!acknowledged || failed || !approveAllowed(review, action, user, Date.now())}
          onClick={approve}
        >
          Put order #{action.order_id} on hold
        </Button>
      </div>
    </Dialog>
  )
}

function SafetyRehearsal({ review }: { review: Review }) {
  const [actionId, setActionId] = useState(review.actions[0]?.id || ''),
    [role, setRole] = useState<'admin' | 'member'>('member'),
    [orderChanged, setOrderChanged] = useState(false),
    [sourceUnavailable, setSourceUnavailable] = useState(false),
    [hasExpired, setHasExpired] = useState(false)
  const [result, setResult] = useState<RehearsalResult | null>(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const configuration = useMemo(
    () => ({
      action_id: actionId,
      role,
      order_changed: orderChanged,
      source_unavailable: sourceUnavailable,
      expired: hasExpired,
    }),
    [actionId, role, orderChanged, sourceUnavailable, hasExpired],
  )
  useEffect(() => {
    setResult(null)
    setError('')
  }, [configuration])
  const run = async () => {
    if (!actionId || busy) return
    setBusy(true)
    setError('')
    try {
      setResult(
        await api<RehearsalResult>(
          `/order-reviews/${review.id}/simulate`,
          send('POST', configuration),
        ),
      )
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="panel order-review-rehearsal">
      <div className="order-review-rehearsal-heading">
        <div>
          <span className="eyebrow">EXPLORE THE GUARDRAILS</span>
          <h2>Safety rehearsal</h2>
          <p>
            Use recorded evidence and selected conditions to explore the checks. Actual approval
            revalidates live state.
          </p>
        </div>
        <span className="order-review-readonly">
          <Icon name="lock" size={13} />
          Read only
        </span>
      </div>
      <div className="order-review-rehearsal-columns">
        <div className="order-review-rehearsal-controls">
          <label>
            Recorded proposal
            <select
              value={actionId}
              disabled={busy}
              onChange={(event) => setActionId(event.target.value)}
            >
              {review.actions.map((action) => (
                <option key={action.id} value={action.id}>
                  Order #{action.order_id} · {label(action.status)}
                </option>
              ))}
            </select>
          </label>
          <label>
            Role in this scenario
            <select
              value={role}
              disabled={busy}
              onChange={(event) => setRole(event.target.value as 'admin' | 'member')}
            >
              <option value="member">Member</option>
              <option value="admin">Administrator</option>
            </select>
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={orderChanged}
              disabled={busy}
              onChange={(event) => setOrderChanged(event.target.checked)}
            />
            <span>The order changed after the review</span>
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={sourceUnavailable}
              disabled={busy}
              onChange={(event) => setSourceUnavailable(event.target.checked)}
            />
            <span>A required source is unavailable</span>
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={hasExpired}
              disabled={busy}
              onChange={(event) => setHasExpired(event.target.checked)}
            />
            <span>The review has expired</span>
          </label>
          <Button variant="secondary" icon="review" busy={busy} onClick={run}>
            Run safety rehearsal
          </Button>
          <p className="order-review-rehearsal-notice">
            Simulation only. No tool calls or store changes.
          </p>
        </div>
        <div className="order-review-rehearsal-result" aria-live="polite">
          {error && <ErrorNotice error={error} />}{' '}
          {result ? (
            <>
              <div
                className={`order-review-scenario-outcome ${result.can_apply ? 'scenario-allowed' : ''}`}
              >
                <Icon name={result.can_apply ? 'check' : 'shield'} size={22} />
                <div>
                  <strong>
                    {result.can_apply
                      ? 'This scenario passes the checks'
                      : 'This scenario blocks the change'}
                  </strong>
                  <p>
                    {result.can_apply
                      ? 'Actual approval still checks the live state and your signed-in role.'
                      : 'Inspect each condition below to understand why.'}
                  </p>
                </div>
              </div>
              <div className="order-review-scenario-checks">
                {result.checks.map((check) => (
                  <div key={check.key}>
                    <span
                      className={check.passed ? 'scenario-check-passed' : 'scenario-check-blocked'}
                    >
                      <Icon name={check.passed ? 'check' : 'close'} size={14} />
                    </span>
                    <div>
                      <strong>{check.label}</strong>
                      <p>{check.reason}</p>
                    </div>
                  </div>
                ))}
              </div>
              <p className="order-review-rehearsal-notice">{result.notice}</p>
              {result.limitations?.length ? (
                <details className="order-review-evidence">
                  <summary>
                    Rehearsal limits
                    <Icon name="chevron" size={14} />
                  </summary>
                  {(Array.isArray(result.limitations)
                    ? result.limitations
                    : [result.limitations]
                  ).map((item, index) => (
                    <p className="order-review-rehearsal-notice" key={index}>
                      {item}
                    </p>
                  ))}
                </details>
              ) : null}
            </>
          ) : (
            <div className="order-review-scenario-empty">
              <Icon name="shield" size={32} />
              <h3>What would change the decision?</h3>
              <p>
                Choose a role and conditions, then run the read-only rehearsal. The result comes
                from the backend’s approval checks.
              </p>
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
