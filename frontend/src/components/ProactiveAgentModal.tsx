import { useEffect, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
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
import type { AgentMessage, AgentOption, AgentSessionState } from '../types/smarttrip'

const STAGE_BADGE: Record<AgentSessionState['stage'], { label: string; cls: string }> = {
  collecting: { label: 'Missing info', cls: 'bg-[#5c4300] text-[#ffe9a8]' },
  ready_to_plan: { label: 'Info complete', cls: 'bg-[#124e45] text-[#c4f7e5]' },
  conflict: { label: 'Conflict detected', cls: 'bg-[#5c1c26] text-[#ffd4da]' },
  review: { label: 'Ready to review', cls: 'bg-[#124e45] text-[#c4f7e5]' },
  accepted: { label: 'Saved · Accepted', cls: 'bg-[#0c6b58] text-white' },
}

function renderFormattedText(text: string) {
  return text.split('\n').map((line, lineIdx) => {
    const parts = line.split(/(\*\*[^*]+\*\*)/g)
    return (
      <p key={lineIdx} className={lineIdx > 0 ? 'mt-1.5' : ''}>
        {parts.map((part, pIdx) =>
          part.startsWith('**') && part.endsWith('**')
            ? <strong key={pIdx} className="font-semibold text-[#0d2224]">{part.slice(2, -2)}</strong>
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

  useEffect(() => {
    if (!open) return
    function onKeyDown(e: globalThis.KeyboardEvent) {
      if (e.key === 'Escape') handleDeferClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, session, mode])

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [session?.messages.length, busy, inlineMode])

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
      requestAnimationFrame(() => inputRef.current?.focus())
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
      setError(err instanceof ApiError ? err.message : '更新日期失败。')
    } finally {
      setBusy(false)
      setBusyLabel('')
    }
  }

  function handleTextareaKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault()
      void handleSendText()
    }
  }

  // Strictly proactive: render NOTHING when closed (no permanent floating launcher button!)
  if (!open) return null

  const stageInfo = session ? STAGE_BADGE[session.stage] : null
  const deferLabel = mode === 'collect_missing'
    ? (session?.language === 'en' ? 'Fill in later' : '稍后补充')
    : (session?.language === 'en' ? 'Dismiss' : '稍后处理')

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="proactive-agent-title"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-3 backdrop-blur-[2px] sm:p-6"
      onClick={e => { if (e.target === e.currentTarget) handleDeferClose() }}
    >
      <div className="flex max-h-[88vh] w-full max-w-xl flex-col overflow-hidden rounded-2xl bg-[#f6f9f8] shadow-2xl">
        {/* Header */}
        <header className="flex items-center justify-between gap-3 bg-[#112426] px-5 py-4 text-white">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span aria-hidden="true" className="text-lg">🤖</span>
              <h2 id="proactive-agent-title" className="truncate text-base font-bold tracking-tight">
                SmartTrip Agent
              </h2>
              {stageInfo && (
                <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${stageInfo.cls}`}>
                  {stageInfo.label}
                </span>
              )}
            </div>
            <p className="mt-0.5 text-xs text-[#a5c3be]">
              {mode === 'collect_missing'
                ? '检测到关键行程信息不完整，你可以直接在这里补充，或点击「稍后补充」在下方表单填写。'
                : '检测到预算/时间冲突，你可以一键放宽条件并保留已确认的 LOCKED 固定日程。'}
            </p>
          </div>
          <button
            type="button"
            onClick={handleDeferClose}
            aria-label={deferLabel}
            className="shrink-0 rounded-lg border border-white/25 px-3 py-1.5 text-xs font-semibold text-white hover:bg-white/15"
          >
            {deferLabel}
          </button>
        </header>

        {/* Merged Context Strip */}
        {session && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#d6e2df] bg-white px-4 py-2.5 text-xs text-[#314a48]">
            <div className="flex flex-wrap items-center gap-1.5">
              {session.draft.origin || session.draft.destination ? (
                <span className="rounded-md bg-[#eef5f2] px-2 py-0.5 font-semibold text-[#07564c]">
                  {session.draft.origin ?? '?'} → {session.draft.destination ?? '?'}
                </span>
              ) : (
                <span className="text-[#566d6a]">待补充起终点</span>
              )}
              {session.draft.start_date && session.draft.end_date && (
                <span className="rounded-md bg-[#f1f5f4] px-2 py-0.5 tabular-nums">
                  {session.draft.start_date} – {session.draft.end_date}
                </span>
              )}
              {session.draft.budget_amount && session.draft.currency && (
                <span className="rounded-md bg-[#f1f5f4] px-2 py-0.5 font-medium tabular-nums">
                  {session.draft.currency} {session.draft.budget_amount}
                </span>
              )}
              {session.draft.fixed_events.length > 0 && (
                <span className="rounded-md bg-[#086053] px-2 py-0.5 font-bold text-white">
                  {session.draft.fixed_events.length} LOCKED
                </span>
              )}
            </div>
            {isTripEditor && session.missing_fields.length === 0 && (
              <span className="font-semibold text-[#07564c]">✓ 已同步至下方表单</span>
            )}
          </div>
        )}

        {/* Messages */}
        <div className="flex-1 space-y-3.5 overflow-y-auto px-4 py-4">
          {session?.messages.map((msg: AgentMessage, idx: number) => {
            const isUser = msg.role === 'user'
            const isLast = idx === (session.messages.length - 1)
            return (
              <div key={idx} className={`flex flex-col ${isUser ? 'items-end' : 'items-start'}`}>
                <div
                  className={`max-w-[92%] rounded-2xl px-4 py-3 text-sm leading-relaxed shadow-xs ${
                    isUser
                      ? 'rounded-br-sm bg-[#086053] text-white'
                      : msg.kind === 'budget_conflict' || msg.kind === 'schedule_conflict'
                        ? 'rounded-bl-sm border border-[#e5c2c6] bg-white text-[#162a2c]'
                        : 'rounded-bl-sm border border-[#d6e2df] bg-white text-[#162a2c]'
                  }`}
                >
                  {!isUser && msg.validation_status && (
                    <div className="mb-2 flex items-center gap-2">
                      <span className={`rounded-md px-2 py-0.5 text-[11px] font-bold ${
                        msg.validation_status === 'Valid against evidence'
                          ? 'bg-[#dff5eb] text-[#07564c]'
                          : msg.validation_status === 'Invalid'
                            ? 'bg-[#fde7e9] text-[#8f2632]'
                            : 'bg-[#fff3cc] text-[#5c4300]'
                      }`}>
                        {msg.validation_status}
                      </span>
                    </div>
                  )}

                  {!isUser && msg.breakdown && (
                    <div className="mb-3 rounded-xl bg-[#142326] p-3.5 text-xs text-[#e6f1ef]">
                      <div className="flex items-center justify-between border-b border-white/10 pb-2">
                        <span className="font-semibold text-[#9dc7bf]">Budget vs Estimate</span>
                        <span className="rounded bg-[#8f2632] px-2 py-0.5 font-bold text-white">
                          Over by {formatAmount(msg.breakdown.over_by, msg.breakdown.currency)}
                        </span>
                      </div>
                      <dl className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1.5 tabular-nums">
                        <dt className="text-[#9bb8b3]">Confirmed budget</dt>
                        <dd className="text-right font-semibold">{formatAmount(msg.breakdown.confirmed_budget, msg.breakdown.currency)}</dd>
                        <dt className="text-[#9bb8b3]">Estimated total</dt>
                        <dd className="text-right font-bold text-[#ffb4bd]">{formatAmount(msg.breakdown.grand_total, msg.breakdown.currency)}</dd>
                        <dt className="text-[#9bb8b3]">Flights</dt>
                        <dd className="text-right">{formatAmount(msg.breakdown.flight_cost, msg.breakdown.currency)}</dd>
                        <dt className="text-[#9bb8b3]">Meals &amp; contingency</dt>
                        <dd className="text-right">{formatAmount(msg.breakdown.meals_and_contingency, msg.breakdown.currency)}</dd>
                        <dt className="text-[#9bb8b3]">Left for {msg.breakdown.nights} night(s)</dt>
                        <dd className="text-right font-semibold text-[#ffe08a]">{formatAmount(msg.breakdown.remaining_for_lodging, msg.breakdown.currency)}</dd>
                      </dl>
                    </div>
                  )}

                  <div className={isUser ? 'text-white' : 'text-[#1c3335]'}>
                    {renderFormattedText(msg.content)}
                  </div>

                  {msg.warnings && msg.warnings.length > 0 && (
                    <p className="mt-2 rounded-md bg-[#fff8e1] px-2.5 py-1.5 text-xs text-[#5c4300]">
                      {msg.warnings.join(' ')}
                    </p>
                  )}

                  {!isUser && isLast && msg.options && msg.options.length > 0 && (
                    <div className="mt-3 grid gap-1.5">
                      {msg.options.map(opt => (
                        <button
                          key={`${opt.id}-${opt.label}`}
                          type="button"
                          disabled={busy}
                          onClick={() => void handleOptionClick(opt)}
                          className={`flex items-center gap-2 rounded-xl border px-3 py-2 text-left text-xs font-semibold transition-colors ${
                            opt.kind === 'accept' || opt.kind === 'plan'
                              ? 'border-[#086053] bg-[#086053] text-white hover:bg-[#0a7464]'
                              : 'border-[#c6d8d3] bg-[#f5faf8] text-[#123230] hover:border-[#086053] hover:bg-[#e7f3ef]'
                          }`}
                        >
                          <span aria-hidden="true">{opt.icon}</span>
                          <span>{isTripEditor && mode === 'collect_missing' && opt.kind === 'plan'
                            ? '回到表单确认' : opt.label}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )
          })}

          {inlineMode === 'budget' && session && (
            <form onSubmit={submitInlineBudget} className="rounded-xl border-2 border-[#086053] bg-white p-3.5 shadow-sm">
              <label htmlFor="agent-new-budget" className="block text-xs font-bold text-[#0f3834]">
                {session.language === 'zh' ? `输入新预算 (${session.draft.currency ?? 'CNY'})` : `New budget (${session.draft.currency ?? 'CNY'})`}
              </label>
              <div className="mt-2 flex gap-2">
                <input
                  id="agent-new-budget"
                  type="text"
                  inputMode="decimal"
                  value={budgetDraft}
                  onChange={e => setBudgetDraft(e.target.value)}
                  className="min-w-0 flex-1 rounded-lg border border-[#7c948e] px-3 py-1.5 text-sm"
                  autoFocus
                />
                <button type="submit" disabled={busy} className="rounded-lg bg-[#086053] px-3.5 py-1.5 text-xs font-bold text-white">
                  {session.language === 'zh' ? '确认并重规划' : 'Apply & replan'}
                </button>
                <button type="button" onClick={() => setInlineMode(null)} className="rounded-lg border border-[#9ab0aa] px-2.5 py-1.5 text-xs">
                  ✕
                </button>
              </div>
            </form>
          )}

          {inlineMode === 'dates' && session && (
            <form onSubmit={submitInlineDates} className="rounded-xl border-2 border-[#086053] bg-white p-3.5 shadow-sm">
              <p className="text-xs font-bold text-[#0f3834]">
                {session.language === 'zh' ? '选择新的出行日期（1–7 天）' : 'Choose new travel dates (1–7 days)'}
              </p>
              <div className="mt-2 grid grid-cols-2 gap-2">
                <input
                  type="date"
                  aria-label="Start date"
                  value={startDateDraft}
                  onChange={e => setStartDateDraft(e.target.value)}
                  className="rounded-lg border border-[#7c948e] px-2.5 py-1.5 text-xs"
                />
                <input
                  type="date"
                  aria-label="End date"
                  min={startDateDraft || undefined}
                  value={endDateDraft}
                  onChange={e => setEndDateDraft(e.target.value)}
                  className="rounded-lg border border-[#7c948e] px-2.5 py-1.5 text-xs"
                />
              </div>
              <div className="mt-2.5 flex justify-end gap-2">
                <button type="button" onClick={() => setInlineMode(null)} className="rounded-lg border border-[#9ab0aa] px-3 py-1 text-xs">
                  {session.language === 'zh' ? '取消' : 'Cancel'}
                </button>
                <button type="submit" disabled={busy} className="rounded-lg bg-[#086053] px-3.5 py-1 text-xs font-bold text-white">
                  {session.language === 'zh' ? '确认并重规划' : 'Apply & replan'}
                </button>
              </div>
            </form>
          )}

          {busy && (
            <div role="status" className="inline-flex items-center gap-2 rounded-xl border border-[#cde0da] bg-white px-3.5 py-2.5 text-xs font-medium text-[#07564c]">
              <span className="size-2 animate-pulse rounded-full bg-[#086053]" aria-hidden="true" />
              <span>{busyLabel || 'Working…'}</span>
            </div>
          )}

          {error && (
            <p role="alert" className="rounded-xl border border-[#d68c95] bg-[#fdf1f2] px-3.5 py-2.5 text-xs font-semibold text-[#8f2632]">
              {error}
            </p>
          )}

          <div ref={endRef} />
        </div>

        {/* Footer Composer + Prominent "稍后补充" button */}
        <form onSubmit={handleSendText} className="border-t border-[#d4e0dc] bg-white p-3.5">
          <div className="flex items-end gap-2">
            <label htmlFor="agent-chat-input" className="sr-only">补充信息或修改要求</label>
            <textarea
              ref={inputRef}
              id="agent-chat-input"
              rows={2}
              value={inputText}
              disabled={busy}
              onChange={e => setInputText(e.target.value)}
              onKeyDown={handleTextareaKeyDown}
              placeholder={
                mode === 'collect_missing'
                  ? '直接在这里输入缺失信息（例如：2027-01-18 到 2027-01-22，预算 40000 元）…'
                  : '输入修改意见或选择上方调整项…'
              }
              className="min-w-0 flex-1 resize-none rounded-xl border border-[#8ca09a] bg-[#f9fbfa] px-3 py-2 text-sm text-[#162a2c] focus:border-[#086053] focus:bg-white"
            />
            <button
              type="submit"
              disabled={busy || !inputText.trim()}
              className="rounded-xl bg-[#086053] px-4 py-2.5 text-sm font-bold text-white shadow-xs hover:bg-[#0a7464] disabled:opacity-50"
            >
              发送
            </button>
          </div>
          <div className="mt-2.5 flex items-center justify-between gap-2 text-xs text-[#4a5e5a]">
            <span>
              {mode === 'collect_missing'
                ? '补充内容会自动同步到下方表单'
                : '调整后将保留你已确认的固定日程'}
            </span>
            <button
              type="button"
              onClick={handleDeferClose}
              className="rounded-lg border border-[#8ca09a] bg-[#f5f8f7] px-3 py-1.5 font-semibold text-[#233d3b] hover:border-[#086053] hover:bg-[#eaf3f0]"
            >
              {mode === 'collect_missing' ? '稍后补充（在下方表单填写）' : deferLabel}
            </button>
          </div>
        </form>
      </div>
    </div>
  )
}
