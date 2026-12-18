import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import {
  ArrowRight, BedDouble, CalendarDays, CalendarMinus, Camera, Check, CircleCheck, Info,
  LoaderCircle, LockKeyhole, PencilLine, Plane, Send, Wallet, X, type LucideIcon,
} from 'lucide-react'
import { matchPath, useLocation, useNavigate } from 'react-router-dom'
import {
  acceptAgentSession,
  createAgentSession,
  planAgentSession,
  sendAgentMessage,
} from '../api/agent'
import { ApiError } from '../api/client'
import { USE_MOCK } from '../api/trips'
import {
  dispatchApplyAgentDraft,
  dispatchDeferToForm,
  OPEN_AGENT_EVENT,
} from '../lib/agentBridge'
import type { OpenAgentDetail } from '../lib/agentBridge'
import { formatAmount } from '../lib/format'
import type { AgentMessage, AgentOption, AgentSessionState, BudgetBreakdown } from '../types/smarttrip'
import '../chat.css'

const STAGE_LABELS: Record<AgentSessionState['stage'], [string, string]> = {
  collecting: ['待补充信息', 'Missing info'],
  ready_to_plan: ['信息已齐全', 'Info complete'],
  conflict: ['发现冲突', 'Conflict detected'],
  review: ['待确认', 'Ready to review'],
  accepted: ['已接受并保存', 'Saved · Accepted'],
}

const OPTION_ICONS: Record<string, LucideIcon> = {
  lower_hotel_tier: BedDouble, accept_more_stops: Plane, adjust_dates: CalendarDays,
  shorten_trip: CalendarMinus, shift_start_earlier: CalendarDays, increase_budget: Wallet,
  run_plan: ArrowRight, accept_plan: Check, add_photo_spots: Camera, custom: PencilLine,
}

function BudgetPanel({ costs, en }: { costs: BudgetBreakdown; en: boolean }) {
  const amount = (value: string) => formatAmount(value, costs.currency)
  return (
    <div className="agent-budget">
      <header>
        <strong>{en ? 'Budget vs estimate' : '预算与预估费用'}</strong>
        <span>{en ? 'Over by' : '超出'} {amount(costs.over_by)}</span>
      </header>
      <dl>
        <dt>{en ? 'Confirmed budget' : '已确认预算'}</dt><dd>{amount(costs.confirmed_budget)}</dd>
        <dt>{en ? 'Estimated total' : '预估总额'}</dt><dd><strong>{amount(costs.grand_total)}</strong></dd>
        <dt>{en ? 'Flights' : '航班'}</dt><dd>{amount(costs.flight_cost)}</dd>
        <dt>{en ? 'Meals & contingency' : '餐饮与备用金'}</dt><dd>{amount(costs.meals_and_contingency)}</dd>
        <dt>{en ? `Left for ${costs.nights} night(s)` : `${costs.nights} 晚可用住宿费`}</dt>
        <dd>{amount(costs.remaining_for_lodging)}</dd>
      </dl>
    </div>
  )
}

function renderFormattedText(text: string) {
  return text.split('\n').map((line, lineIdx) => {
    const parts = line.split(/(\*\*[^*]+\*\*)/g)
    return (
      <p key={lineIdx} className={lineIdx > 0 ? 'mt-1.5' : ''}>
        {parts.map((part, pIdx) =>
          part.startsWith('**') && part.endsWith('**')
            ? <strong key={pIdx} className="font-bold">{part.slice(2, -2)}</strong>
            : <span key={pIdx}>{part}</span>,
        )}
      </p>
    )
  })
}

export default function ProactiveAgentModal() {
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'collect_missing' | 'resolve_conflict'>('collect_missing')
  const [session, setSession] = useState<AgentSessionState | null>(null)
  const [busy, setBusy] = useState(false)
  const [busyLabel, setBusyLabel] = useState('')
  const [error, setError] = useState('')
  const [inputText, setInputText] = useState('')
  const [inlineMode, setInlineMode] = useState<'budget' | 'dates' | null>(null)
  const [budgetDraft, setBudgetDraft] = useState('')
  const [startDateDraft, setStartDateDraft] = useState('')
  const [endDateDraft, setEndDateDraft] = useState('')

  const navigate = useNavigate()
  const location = useLocation()
  const dialogRef = useRef<HTMLDialogElement>(null)
  const latestRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const endRef = useRef<HTMLDivElement>(null)
  const lastNavVersionRef = useRef<string | null>(null)

  const isTripEditor = location.pathname === '/trips/new' || location.pathname === '/trips/demo'
    || !!matchPath('/trips/:id/plan-again/:versionId', location.pathname)

  useEffect(() => {
    function handleOpen(event: Event) {
      const detail = (event as CustomEvent<OpenAgentDetail>).detail ?? {}
      setMode(detail.mode ?? (detail.tripId ? 'resolve_conflict' : 'collect_missing'))
      setSession(null)
      setInputText('')
      setOpen(true)
      void startOrAttachSession(detail)
    }
    window.addEventListener(OPEN_AGENT_EVENT, handleOpen)
    return () => window.removeEventListener(OPEN_AGENT_EVENT, handleOpen)
  }, [])

  // Native dialog handles tab containment, background inertness and return focus.
  useLayoutEffect(() => {
    const dialog = dialogRef.current
    if (!open || !dialog) return
    dialog.showModal()
    return () => dialog.close()
  }, [open])

  useEffect(() => {
    if (!open) return
    if (busy || error || inlineMode) endRef.current?.scrollIntoView({ block: 'end' })
    else latestRef.current?.scrollIntoView({ block: 'start' })
  }, [open, session?.messages.length, busy, inlineMode, error])

  function handleDeferClose() {
    setOpen(false)
    if (isTripEditor) {
      const firstMissing = session?.missing_fields[0] ?? null
      dispatchDeferToForm(firstMissing)
    }
  }

  function syncDraftToFormIfNeeded(next: AgentSessionState) {
    if (isTripEditor) {
      dispatchApplyAgentDraft(next.draft)
    }
  }

  function syncNavigation(next: AgentSessionState) {
    if (next.trip_id && next.last_version_id && next.last_version_id !== lastNavVersionRef.current) {
      lastNavVersionRef.current = next.last_version_id
      const target = `/trips/${next.trip_id}?version=${next.last_version_id}`
      if (`${location.pathname}${location.search}` !== target) {
        navigate(target)
      }
      if (next.stage === 'review' || next.stage === 'accepted') {
        setOpen(false)
      }
    }
  }

  async function startOrAttachSession(detail: OpenAgentDetail = {}) {
    if (USE_MOCK) {
      setError('Proactive Agent requires backend mode (VITE_USE_MOCK=false).')
      return
    }
    setBusy(true)
    setBusyLabel('正在检查行程信息…')
    setError('')
    setInlineMode(null)
    try {
      const created = await createAgentSession({
        trip_id: detail.tripId ?? null,
        version_id: detail.versionId ?? null,
        initial_draft: detail.initialDraft ?? null,
        initial_message: detail.initialMessage ?? null,
        language: detail.language ?? 'zh',
        model_consent: detail.modelConsent,
      })
      setSession(created)
      lastNavVersionRef.current = created.last_version_id
      requestAnimationFrame(() => inputRef.current?.focus({ preventScroll: true }))
    } catch (e) {
      setError(e instanceof ApiError ? e.message : '无法打开 SmartTrip Agent 弹窗。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  async function handleSendText(e?: FormEvent) {
    e?.preventDefault()
    const trimmed = inputText.trim()
    if (!trimmed || busy || !session) return
    setInputText('')
    setInlineMode(null)
    setError('')

    const shouldAutoPlan = mode === 'resolve_conflict' && !isTripEditor
    setBusy(true)
    setBusyLabel(
      shouldAutoPlan
        ? (session.language === 'zh' ? '正在更新条件并重新规划…' : 'Updating & replanning…')
        : (session.language === 'zh' ? '正在补充行程信息…' : 'Updating trip details…'),
    )
    try {
      const next = await sendAgentMessage(session.session_id, {
        text: trimmed,
        auto_plan: shouldAutoPlan,
      })
      setSession(next)
      syncDraftToFormIfNeeded(next)
      syncNavigation(next)
    } catch (err) {
      setInputText(trimmed)
      setError(err instanceof ApiError ? err.message : '请求失败，请重试。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  async function handleOptionClick(opt: AgentOption) {
    if (!session || busy) return
    setError('')

    if (opt.kind === 'focus_input') {
      setInlineMode(null)
      inputRef.current?.focus()
      return
    }
    if (opt.kind === 'input_budget') {
      setBudgetDraft(opt.suggested_value ?? session.draft.budget_amount ?? '')
      setInlineMode('budget')
      return
    }
    if (opt.kind === 'input_dates') {
      setStartDateDraft(session.draft.start_date ?? '')
      setEndDateDraft(session.draft.end_date ?? '')
      setInlineMode('dates')
      return
    }
    if (opt.kind === 'plan') {
      if (isTripEditor && mode === 'collect_missing') {
        // Keep manual events and require the full form's validation and confirmation.
        setOpen(false)
        return
      }
      setBusy(true)
      setBusyLabel(session.language === 'zh' ? '正在查询航班、酒店、景点与路线…' : 'Fetching flights, hotels & routes…')
      try {
        const next = await planAgentSession(session.session_id, session.model_consent)
        setSession(next)
        syncDraftToFormIfNeeded(next)
        syncNavigation(next)
      } catch (err) {
        setError(err instanceof ApiError ? err.message : '规划失败，请稍后重试。')
      } finally {
        setBusy(false)
        setBusyLabel('')
      }
      return
    }
    if (opt.kind === 'accept') {
      setBusy(true)
      setBusyLabel(session.language === 'zh' ? '正在保存最终行程…' : 'Saving final itinerary…')
      try {
        const next = await acceptAgentSession(session.session_id, session.last_version_id)
        setSession(next)
        if (next.trip_id && next.last_version_id) {
          navigate(`/trips/${next.trip_id}?version=${next.last_version_id}&saved=1`, { replace: true })
        }
        setOpen(false)
      } catch (err) {
        setError(err instanceof ApiError ? err.message : '保存失败，请重试。')
      } finally {
        setBusy(false)
        setBusyLabel('')
      }
      return
    }

    const shouldAutoPlan = mode === 'resolve_conflict' && !isTripEditor
    setInlineMode(null)
    setBusy(true)
    setBusyLabel(
      shouldAutoPlan
        ? (session.language === 'zh' ? '正在按新条件重新规划…' : 'Replanning with updated constraints…')
        : (session.language === 'zh' ? '正在更新字段…' : 'Updating field…'),
    )
    try {
      const next = await sendAgentMessage(session.session_id, {
        action_id: opt.id,
        action_payload: opt.payload ?? undefined,
        text: `${opt.icon} ${opt.label}`,
        auto_plan: shouldAutoPlan,
      })
      setSession(next)
      syncDraftToFormIfNeeded(next)
      syncNavigation(next)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作失败，请重试。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  async function submitInlineBudget(e: FormEvent) {
    e.preventDefault()
    if (!session || !budgetDraft.trim() || busy) return
    setInlineMode(null)
    setBusy(true)
    setBusyLabel(session.language === 'zh' ? '正在按新预算重新校验…' : 'Replanning with new budget…')
    setError('')
    try {
      const cur = session.draft.currency ?? 'CNY'
      const next = await sendAgentMessage(session.session_id, {
        action_id: 'increase_budget',
        action_payload: { budget_amount: budgetDraft.trim() },
        text: session.language === 'zh' ? `💰 提高预算至 ${cur} ${budgetDraft.trim()}` : `💰 Increase budget to ${cur} ${budgetDraft.trim()}`,
        auto_plan: true,
      })
      setSession(next)
      syncDraftToFormIfNeeded(next)
      syncNavigation(next)
    } catch (err) {
      setInlineMode('budget')
      setError(err instanceof ApiError ? err.message : '更新预算失败。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  async function submitInlineDates(e: FormEvent) {
    e.preventDefault()
    if (!session || !startDateDraft || !endDateDraft || busy) return
    setInlineMode(null)
    setBusy(true)
    setBusyLabel(session.language === 'zh' ? '正在按新日期重新搜索…' : 'Searching updated dates…')
    setError('')
    try {
      const next = await sendAgentMessage(session.session_id, {
        action_id: 'adjust_dates',
        action_payload: { start_date: startDateDraft, end_date: endDateDraft },
        text: session.language === 'zh' ? `📅 调整日期为 ${startDateDraft} 至 ${endDateDraft}` : `📅 Adjust dates to ${startDateDraft} – ${endDateDraft}`,
        auto_plan: true,
      })
      setSession(next)
      syncDraftToFormIfNeeded(next)
      syncNavigation(next)
    } catch (err) {
      setInlineMode('dates')
      setError(err instanceof ApiError ? err.message : '更新日期失败。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  function handleTextareaKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      void handleSendText()
    }
  }

  // Strictly proactive: render NOTHING when closed (no permanent floating launcher button!)
  if (!open) return null

  const en = session?.language === 'en'
  const collecting = mode === 'collect_missing'
  const deferLabel = collecting
    ? (en ? 'Fill in later' : '稍后补充')
    : (en ? 'Dismiss' : '稍后处理')
  const submitLabel = en ? 'Apply & replan' : '确认并重规划'
  const cancelLabel = en ? 'Cancel' : '取消'
  const draft = session?.draft
  const synced = isTripEditor && session?.missing_fields.length === 0

  return (
    <dialog
      ref={dialogRef} className="agent-dialog" lang={en ? 'en' : 'zh-CN'}
      aria-labelledby="proactive-agent-title"
      onCancel={e => { e.preventDefault(); handleDeferClose() }}
      onClick={e => { if (e.target === e.currentTarget) handleDeferClose() }}
    >
      <div className="agent-panel">
        <header className="agent-header">
          <div className="flex items-center gap-2.5">
            <img src="/pin.svg" width="25" height="31" alt="" />
            <h2 id="proactive-agent-title" className="text-lg font-extrabold tracking-tight">SmartTrip Agent</h2>
            <button type="button" onClick={handleDeferClose} aria-label={en ? 'Close' : '关闭'} className="agent-close">
              <X size={20} aria-hidden />
            </button>
          </div>
          {session && draft && (
            <div className="agent-context">
              <span className="agent-tag" data-tone={session.stage}>{STAGE_LABELS[session.stage][en ? 1 : 0]}</span>
              <span>{draft.origin || draft.destination
                ? `${draft.origin || '?'} → ${draft.destination || '?'}`
                : (en ? 'Route needed' : '待补充起终点')}</span>
              {draft.start_date && draft.end_date && <span>{draft.start_date} – {draft.end_date}</span>}
              {draft.budget_amount && draft.currency && <span>{draft.currency} {draft.budget_amount}</span>}
              {draft.fixed_events.length > 0 && (
                <span className="inline-flex items-center gap-1">
                  <LockKeyhole size={13} aria-hidden />{draft.fixed_events.length} {en ? 'locked' : '项固定日程'}
                </span>
              )}
            </div>
          )}
        </header>

        <div className="agent-scroll">
          <div role="log" aria-label={en ? 'Conversation' : '规划对话'} className="grid gap-3">
            {session?.messages.map((msg: AgentMessage, index: number) => {
              const user = msg.role === 'user'
              const last = index === session.messages.length - 1
              return (
                <div key={index} ref={last ? latestRef : null} className={user ? 'chat-bubble chat-user' : 'chat-bubble'}>
                  {!user && msg.validation_status && (
                    <span className="agent-tag mb-2" data-tone={
                      msg.validation_status === 'Invalid' ? 'conflict'
                        : msg.validation_status === 'Valid against evidence' ? 'review' : 'collecting'
                    }>{msg.validation_status}</span>
                  )}
                  {!user && msg.breakdown && <BudgetPanel costs={msg.breakdown} en={en} />}
                  {renderFormattedText(msg.content)}
                  {!!msg.warnings?.length && (
                    <p className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-950">{msg.warnings.join(' ')}</p>
                  )}
                  {!user && last && !!msg.options?.length && (
                    <div className="agent-options">
                      {msg.options.map(opt => {
                        const Icon = OPTION_ICONS[opt.id]
                        const primary = opt.kind === 'plan' || opt.kind === 'accept'
                        return (
                          <button key={`${opt.id}-${opt.label}`} type="button" disabled={busy}
                            onClick={() => void handleOptionClick(opt)}
                            className={primary ? 'chat-primary' : 'agent-choice'}>
                            {Icon && <Icon size={16} aria-hidden />}
                            {isTripEditor && collecting && opt.kind === 'plan'
                              ? (en ? 'Review in form' : '回到表单确认') : opt.label}
                          </button>
                        )
                      })}
                    </div>
                  )}
                </div>
              )
            })}
          </div>

          {inlineMode === 'budget' && session && (
            <form onSubmit={submitInlineBudget} className="agent-adjust">
              <label htmlFor="agent-new-budget">
                {en ? 'New budget' : '输入新预算'} ({session.draft.currency ?? 'CNY'})
              </label>
              <input id="agent-new-budget" type="text" inputMode="decimal" value={budgetDraft}
                onChange={e => setBudgetDraft(e.target.value)} autoFocus required />
              <div className="agent-options">
                <button type="button" onClick={() => setInlineMode(null)} className="agent-choice">{cancelLabel}</button>
                <button type="submit" disabled={busy || !budgetDraft.trim()} className="chat-primary">{submitLabel}</button>
              </div>
            </form>
          )}

          {inlineMode === 'dates' && session && (
            <form onSubmit={submitInlineDates} className="agent-adjust">
              <p>{en ? 'Choose new travel dates (1–7 days)' : '选择新的出行日期（1–7 天）'}</p>
              <div className="agent-dates">
                <label>
                  {en ? 'Start date' : '出发日期'}
                  <input type="date" value={startDateDraft} required autoFocus onChange={e => setStartDateDraft(e.target.value)} />
                </label>
                <label>
                  {en ? 'End date' : '返程日期'}
                  <input type="date" value={endDateDraft} min={startDateDraft || undefined} required
                    onChange={e => setEndDateDraft(e.target.value)} />
                </label>
              </div>
              <div className="agent-options">
                <button type="button" onClick={() => setInlineMode(null)} className="agent-choice">{cancelLabel}</button>
                <button type="submit" disabled={busy || !startDateDraft || !endDateDraft} className="chat-primary">{submitLabel}</button>
              </div>
            </form>
          )}

          {busy && (
            <div role="status" className="flex items-center gap-2 py-2 text-sm font-semibold text-(--blue)">
              <LoaderCircle size={17} className="motion-safe:animate-spin" aria-hidden />
              {busyLabel || 'Working…'}
            </div>
          )}
          {error && <p role="alert" className="chat-error">{error}</p>}
          <div ref={endRef} />
        </div>

        <form onSubmit={handleSendText} className="agent-compose">
          <div className="flex items-center gap-2">
            <label htmlFor="agent-chat-input" className="sr-only">{en ? 'Add or change details' : '补充信息或修改要求'}</label>
            <textarea ref={inputRef} id="agent-chat-input" rows={2} value={inputText}
              disabled={busy || !session} onChange={e => setInputText(e.target.value)} onKeyDown={handleTextareaKeyDown}
              placeholder={collecting
                ? (en ? 'Add your dates, budget or other details…' : '补充日期、预算或其他需求…')
                : (en ? 'Describe a change or choose an option above…' : '输入修改意见或选择上方调整项…')} />
            <button type="submit" disabled={busy || !session || !inputText.trim()} className="chat-primary">
              <Send size={17} aria-hidden />{en ? 'Send' : '发送'}
            </button>
          </div>
          <div className="agent-hint">
            <span>
              {synced ? <CircleCheck size={15} aria-hidden /> : <Info size={15} aria-hidden />}
              {synced
                ? (en ? 'Synced to your form' : '已同步至下方表单')
                : collecting
                  ? (en ? 'Your replies fill in the form.' : '补充内容会自动同步到下方表单')
                  : (en ? 'Locked events will be kept.' : '调整后将保留已确认的固定日程')}
            </span>
            <button type="button" onClick={handleDeferClose}>{deferLabel}</button>
          </div>
        </form>
      </div>
    </dialog>
  )
}
