// UI-01 行程录入与授权（王华川 / P4）
// 左侧录入目标与固定日程，右侧核对行程摘要、数据来源和权限。
import { useEffect, useRef, useState } from 'react'
import {
  ArrowLeft, ArrowRight, CalendarDays, CalendarPlus, Check, CircleAlert, CircleDot,
  Earth, Languages, LoaderCircle, LockKeyhole, MapPin, MapPinned, Plane, Plus,
  Save, Sparkles, Trash2, Wallet,
} from 'lucide-react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import type { FormEvent, MouseEvent, ReactNode } from 'react'
import { ApiError } from '../api/client'
import { confirmTrip, createTrip, extractGoal, getSystemMode, renameTrip, setConsent, USE_MOCK } from '../api/trips'
import { MOCK_CASES, startRun, stopRun, waitForRun } from '../api/runs'
import type { MockCase } from '../api/runs'
import RunProgressBar from '../components/RunProgressBar'
import { APPLY_DRAFT_EVENT, DEFER_TO_FORM_EVENT, openProactiveAgent } from '../lib/agentBridge'
import { draftKey, loadForm, restoreVersion, saveForm } from '../lib/tripDrafts'
import { usePageTitle } from '../lib/usePageTitle'
import { inclusiveDays } from '../lib/time'
import type { ConfirmTripResponse, Currency, Run, SystemMode, TripDraft } from '../types/smarttrip'
import {
  applyDraft, emptyForm, FIELD_LABEL, newEventRow, SERVER_FIELD, validateTripForm,
} from '../lib/tripValidation'
import type { EventRow, FieldErrors, TripForm } from '../lib/tripValidation'
import './TripInputPage.css'

const input = 'plan-input'
const secondary = 'plan-btn plan-btn-secondary'
const CURRENCIES: Currency[] = ['CNY', 'USD', 'EUR', 'GBP', 'JPY', 'HKD', 'SGD']
const TIME_ZONES = [
  'Asia/Tokyo', 'Asia/Shanghai', 'Asia/Hong_Kong', 'Asia/Taipei', 'Asia/Seoul', 'Asia/Singapore',
  'Asia/Bangkok', 'Asia/Dubai', 'Europe/London', 'Europe/Paris', 'Europe/Berlin', 'Europe/Amsterdam',
  'Europe/Zurich', 'Europe/Madrid', 'Europe/Rome', 'America/New_York', 'America/Chicago',
  'America/Los_Angeles', 'America/Toronto', 'Australia/Sydney',
]
const CITY_TIMEZONES: Record<string, string> = {
  tokyo: 'Asia/Tokyo', tyo: 'Asia/Tokyo', nrt: 'Asia/Tokyo', hnd: 'Asia/Tokyo',
  osaka: 'Asia/Tokyo', osa: 'Asia/Tokyo', kix: 'Asia/Tokyo', itm: 'Asia/Tokyo', kyoto: 'Asia/Tokyo',
  shanghai: 'Asia/Shanghai', pvg: 'Asia/Shanghai', sha: 'Asia/Shanghai',
  beijing: 'Asia/Shanghai', pek: 'Asia/Shanghai', guangzhou: 'Asia/Shanghai', shenzhen: 'Asia/Shanghai',
  'hong kong': 'Asia/Hong_Kong', hkg: 'Asia/Hong_Kong', taipei: 'Asia/Taipei', tpe: 'Asia/Taipei',
  seoul: 'Asia/Seoul', icn: 'Asia/Seoul', sel: 'Asia/Seoul',
  singapore: 'Asia/Singapore', sin: 'Asia/Singapore', bangkok: 'Asia/Bangkok', bkk: 'Asia/Bangkok',
  dubai: 'Asia/Dubai', dxb: 'Asia/Dubai',
  london: 'Europe/London', lon: 'Europe/London', lhr: 'Europe/London', lgw: 'Europe/London',
  paris: 'Europe/Paris', par: 'Europe/Paris', cdg: 'Europe/Paris',
  frankfurt: 'Europe/Berlin', fra: 'Europe/Berlin', berlin: 'Europe/Berlin', munich: 'Europe/Berlin',
  amsterdam: 'Europe/Amsterdam', ams: 'Europe/Amsterdam', zurich: 'Europe/Zurich', zrh: 'Europe/Zurich',
  madrid: 'Europe/Madrid', mad: 'Europe/Madrid', barcelona: 'Europe/Madrid', bcn: 'Europe/Madrid',
  rome: 'Europe/Rome', rom: 'Europe/Rome', milan: 'Europe/Milan',
  'new york': 'America/New_York', nyc: 'America/New_York', jfk: 'America/New_York', boston: 'America/New_York',
  chicago: 'America/Chicago', chi: 'America/Chicago',
  'san francisco': 'America/Los_Angeles', sfo: 'America/Los_Angeles',
  'los angeles': 'America/Los_Angeles', lax: 'America/Los_Angeles', seattle: 'America/Los_Angeles',
  toronto: 'America/Toronto', yyz: 'America/Toronto', sydney: 'Australia/Sydney', syd: 'Australia/Sydney',
}

function Field({ id, label, hint, error, children }: {
  id: string; label: string; hint?: string; error?: string; children: ReactNode
}) {
  return <div className="plan-field">
    <label htmlFor={id}>{label}</label>
    {children}
    {hint && <small id={`${id}-hint`}>{hint}</small>}
    {error && <small id={`${id}-error`} className="plan-error">{error}</small>}
  </div>
}

function jumpToField(e: MouseEvent<HTMLAnchorElement>, id: string) {
  const target = document.getElementById(id)
  if (!target) return
  e.preventDefault()
  const field = document.querySelector(`label[for="${id}"]`)?.parentElement ?? target
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  field.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'center' })
  target.focus({ preventScroll: true })
}

// 给输入框统一加上 aria 属性，让读屏器读出提示与错误
function describe(id: string, error?: string, hint?: boolean) {
  const ids = [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(' ')
  return { id, 'aria-invalid': error ? true : undefined, 'aria-describedby': ids || undefined }
}

function TripOverview({ form }: { form: TripForm }) {
  const { origin, destination, startDate, endDate, budgetAmount, currency } = form
  const days = inclusiveDays(startDate, endDate)
  // Calendar inputs already use the destination's date. Do not shift them to the device's time zone.
  const formatDate = (value: string) => new Date(value + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric', month: 'short', timeZone: 'UTC',
    year: startDate.slice(0, 4) !== endDate.slice(0, 4) ? 'numeric' : undefined,
  })
  return <div className="plan-ticket">
    <h2>Trip overview</h2>
    <div className="plan-route">
      <strong>{origin.trim() || 'From'}</strong>
      <span><Plane size={18} aria-hidden="true" /><span className="sr-only">to</span></span>
      <strong>{destination.trim() || 'To'}</strong>
    </div>
    <div className="plan-ticket-row">
      <CalendarDays size={16} aria-hidden="true" />
      {startDate && endDate && Number.isFinite(days)
        ? <span>{formatDate(startDate)} – {formatDate(endDate)} · {days > 0
            ? `${days} ${days === 1 ? 'day' : 'days'}` : 'Check dates'}</span>
        : 'Dates to be set'}
    </div>
    <div className="plan-ticket-row">
      <Wallet size={16} aria-hidden="true" />
      <span>{budgetAmount.trim() ? `${currency} ${budgetAmount.trim()} budget` : 'Budget to be set'}</span>
    </div>
  </div>
}

export default function TripInputPage({ accountId }: { accountId: string }) {
  const { id, versionId } = useParams()
  const location = useLocation()
  const key = draftKey(accountId, id ?? 'new', versionId ?? location.key)
  return <TripEditor key={key} storageKey={key} accountId={accountId} />
}

function TripEditor({ storageKey, accountId }: { storageKey: string; accountId: string }) {
  const { id, versionId } = useParams()
  const back = id && versionId ? `/trips/${encodeURIComponent(id)}?version=${encodeURIComponent(versionId)}` : null
  const [initial] = useState(() => loadForm(storageKey))
  const [form, setForm] = useState<TripForm>(initial ?? emptyForm)
  const autoTzRef = useRef(initial && CITY_TIMEZONES[initial.destination.trim().toLowerCase()] === initial.timezone
    ? initial.timezone : '')
  const [loading, setLoading] = useState(!!back && !initial)
  const [loadError, setLoadError] = useState('')
  const [saved, setSaved] = useState<boolean | null>(null)

  useEffect(() => {
    if (!loading || !id || !versionId) return
    const controller = new AbortController()
    async function restore(trip: string, version: string) {
      if (USE_MOCK) throw new Error('This demo has no saved inputs on this device.')
      const restored = await restoreVersion(storageKey, trip, version, controller.signal)
      if (controller.signal.aborted) return
      autoTzRef.current = CITY_TIMEZONES[restored.destination.trim().toLowerCase()] === restored.timezone
        ? restored.timezone : ''
      setForm(restored)
      setLoading(false)
    }
    restore(id, versionId).catch(error => {
      if (!controller.signal.aborted) setLoadError(error.message || 'Could not load the original trip.')
    })
    return () => controller.abort()
  }, [id, versionId, loading, storageKey])

  useEffect(() => {
    if (!loading && form !== emptyForm) setSaved(saveForm(storageKey, form))
  }, [storageKey, loading, form])

  function openResult(result: Run) {
    if (!result.version_id) return
    saveForm(draftKey(accountId, result.trip_id, result.version_id), form)
    navigate(`/trips/${result.trip_id}?version=${result.version_id}`, { state: { previousPlan: back } })
  }
  const [errors, setErrors] = useState<FieldErrors>({})
  const [tripId, setTripId] = useState<string | null>(null)
  const [missing, setMissing] = useState<string[] | null>(null)
  const [extractInfo, setExtractInfo] = useState<{ extractor: 'llm' | 'rule_fallback'; warnings: string[] } | null>(null)
  const [busy, setBusy] = useState<'extract' | 'confirm' | null>(null)
  const [formError, setFormError] = useState('')
  const [confirmed, setConfirmed] = useState<ConfirmTripResponse | null>(null)
  const reviewedGoal = useRef('')
  const summaryRef = useRef<HTMLDivElement>(null)
  const [run, setRun] = useState<Run | null>(null)
  const [stopping, setStopping] = useState(false)
  const [mockCase, setMockCase] = useState<MockCase>('baseline')
  const [sysMode, setSysMode] = useState<SystemMode | null>(null)
  const pollRef = useRef<AbortController | null>(null)
  const progressRef = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()
  const running = run?.status === 'Queued' || run?.status === 'Running'
  const isLive = !USE_MOCK && sysMode?.data_mode === 'LIVE'
  const isDemo = USE_MOCK || sysMode?.data_mode === 'MOCK'
  const language = /[\u4e00-\u9fff]/.test(form.rawGoal || form.destination || form.origin) ? 'zh' : 'en'

  useEffect(() => () => pollRef.current?.abort(), [])
  useEffect(() => {
    let ignore = false
    getSystemMode().then(m => { if (!ignore) setSysMode(m) }).catch(() => {})
    return () => { ignore = true }
  }, [])
  useEffect(() => {
    function onApplyDraft(e: Event) {
      const draft = (e as CustomEvent<TripDraft>).detail
      if (!draft) return
      if (draft.timezone) autoTzRef.current = draft.timezone
      setForm(f => applyDraft(f, draft, true))
      setErrors({})
      setFormError('')
      setConfirmed(null)
    }
    function onDeferToForm(e: Event) {
      const fieldId = (e as CustomEvent<string | null>).detail
      if (!fieldId) return
      requestAnimationFrame(() => {
        const el = document.getElementById(fieldId)
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' })
          el.focus({ preventScroll: true })
        }
      })
    }
    window.addEventListener(APPLY_DRAFT_EVENT, onApplyDraft)
    window.addEventListener(DEFER_TO_FORM_EVENT, onDeferToForm)
    return () => {
      window.removeEventListener(APPLY_DRAFT_EVENT, onApplyDraft)
      window.removeEventListener(DEFER_TO_FORM_EVENT, onDeferToForm)
    }
  }, [])

  function update<K extends keyof TripForm>(key: K, value: TripForm[K]) {
    setForm(f => {
      const next = { ...f, [key]: value }
      if (key === 'destination' && typeof value === 'string') {
        const inferred = CITY_TIMEZONES[value.trim().toLowerCase()]
        if (inferred && (!f.timezone.trim() || f.timezone === autoTzRef.current)) {
          next.timezone = inferred
          autoTzRef.current = inferred
        }
      }
      if (key === 'timezone') autoTzRef.current = ''
      return next
    })
    setConfirmed(null) // 改动后需要重新确认
  }
  function updateEvent(key: string, patch: Partial<EventRow>) {
    setForm(f => ({ ...f, events: f.events.map(e => e.key === key ? { ...e, ...patch } : e) }))
    setConfirmed(null)
  }

  function showErrors(next: FieldErrors, message = '') {
    setErrors(next)
    setFormError(message)
    requestAnimationFrame(() => summaryRef.current?.focus())
  }

  function serverError(e: unknown) {
    if (e instanceof ApiError && e.status === 400 && e.field && SERVER_FIELD[e.field]) {
      showErrors({ [SERVER_FIELD[e.field]]: e.message })
    } else {
      showErrors({}, e instanceof Error ? e.message : 'Could not reach SmartTrip.')
    }
  }

  async function reviewGoal() {
    if (!form.rawGoal.trim()) { showErrors({ raw_goal: 'Describe your trip first.' }); return }
    setBusy('extract'); setErrors({}); setFormError(''); setExtractInfo(null)
    try {
      const extracted = await extractGoal(form.rawGoal.trim(), form.modelConsent)
      if (extracted.draft.timezone) autoTzRef.current = extracted.draft.timezone
      reviewedGoal.current = form.rawGoal.trim()
      const draft = { ...extracted.draft }
      // A short reply about returning must not replace an already confirmed departure.
      if (form.startDate && draft.start_date && !draft.end_date &&
          /^(?:return(?:ing)?|back|返程|回来|回程)/i.test(form.rawGoal.trim()) &&
          !draft.origin && !draft.destination) {
        draft.end_date = draft.start_date
        draft.start_date = null
      }
      const nextForm = applyDraft(form, draft, true)
      setForm(nextForm)
      const remaining = Object.entries({
        origin: nextForm.origin, destination: nextForm.destination,
        start_date: nextForm.startDate, end_date: nextForm.endDate, timezone: nextForm.timezone,
        budget_amount: nextForm.budgetAmount, currency: nextForm.currency,
      }).filter(([, value]) => !value.trim()).map(([key]) => key)
      setMissing(remaining)
      setExtractInfo({ extractor: extracted.extractor, warnings: extracted.warnings })
      setConfirmed(null)
      // Proactively prompt when required fields (e.g. budget or dates) are missing!
      if (!USE_MOCK && remaining.length > 0) {
        const mergedDraft: Partial<TripDraft> = {
          origin: nextForm.origin.trim() || null,
          destination: nextForm.destination.trim() || null,
          start_date: nextForm.startDate || null,
          end_date: nextForm.endDate || null,
          timezone: nextForm.timezone.trim() || null,
          budget_amount: nextForm.budgetAmount.replace(/,/g, '').trim() || null,
          currency: nextForm.currency || null,
          preferences: nextForm.preferences.split(/[,\n]/).map(s => s.trim()).filter(Boolean),
          fixed_events: extracted.draft.fixed_events,
        }
        openProactiveAgent({
          tripId,
          initialDraft: mergedDraft,
          language,
          modelConsent: form.modelConsent,
          mode: 'collect_missing',
          firstMissingField: remaining[0],
        })
      }
    } catch (e) { serverError(e) } finally { setBusy(null) }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    // Also catch a timed commitment on a restored draft or when extraction was skipped.
    // Never overwrite edited fields or reinsert an event removed after review.
    const goal = form.rawGoal.trim()
    if (!USE_MOCK && goal && goal !== reviewedGoal.current && !form.events.length
        && /\d{1,2}:\d{2}/.test(goal)) {
      setBusy('extract')
      try {
        const { draft } = await extractGoal(goal, false)
        reviewedGoal.current = goal
        if (draft.fixed_events.length && (!form.destination.trim()
            || draft.destination?.toLowerCase() === form.destination.trim().toLowerCase())) {
          const next = applyDraft(form, draft)
          if (next.events.length) {
            setForm(next)
            setConfirmed(null)
            showErrors({}, 'We found a timed event in your description. Review Fixed events below, then confirm your plan.')
            return
          }
        }
      } catch (e) { serverError(e); return }
      finally { setBusy(null) }
    }
    const { errors: found, request } = validateTripForm(form)
    if (!request) {
      showErrors(found)
      const missingTripFields = ['origin', 'destination', 'start_date', 'end_date', 'budget_amount', 'currency']
        .filter(k => Boolean(found[k]))
      if (!USE_MOCK && missingTripFields.length > 0) {
        openProactiveAgent({
          tripId,
          initialDraft: {
            origin: form.origin.trim() || null,
            destination: form.destination.trim() || null,
            start_date: form.startDate || null,
            end_date: form.endDate || null,
            timezone: form.timezone.trim() || null,
            budget_amount: form.budgetAmount.replace(/,/g, '').trim() || null,
            currency: form.currency || null,
            preferences: form.preferences.split(/[,\n]/).map(s => s.trim()).filter(Boolean),
          },
          language,
          modelConsent: form.modelConsent,
          mode: 'collect_missing',
          firstMissingField: missingTripFields[0],
        })
      }
      return
    }
    setBusy('confirm'); setErrors({}); setFormError('')
    try {
      const id = tripId ?? (await createTrip({ raw_goal: form.rawGoal.trim() || null, draft: request })).trip_id
      setTripId(id)
      const tripName = form.tripName.trim()
      if (tripName) await renameTrip(id, { title: tripName })
      const result = await confirmTrip(id, request)
      await setConsent(id, { model_consent: form.modelConsent })
      setConfirmed(result)
      void startPlanning(id, result.input_version_id)
    } catch (e) { serverError(e) } finally { setBusy(null) }
  }

    // 启动一次规划并每秒轮询，结束后有 version_id 就打开结果页（UC-03 / UC-12）
  async function startPlanning(tripId: string, inputVersionId: string) {
    pollRef.current?.abort()
    const controller = new AbortController()
    pollRef.current = controller
    setStopping(false)
    setFormError('')

    try {
      const started = await startRun(tripId, inputVersionId, mockCase)
      setRun(started)
      requestAnimationFrame(() => progressRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' }))
      const finished = await waitForRun(tripId, started, setRun, controller.signal)
      
      openResult(finished)
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') return
      serverError(e)
    }
  }

  async function stopPlanning() {
    if (!run) return
    setStopping(true)
    try {
      const stopped = await stopRun(run.trip_id, run.run_id)
      pollRef.current?.abort()
      setRun(stopped)
      openResult(stopped)
    } catch (e) { serverError(e) } finally { setStopping(false) }
  }

  const errorList = Object.entries(errors)
  const fieldError = (name: string) => errors[name]
  const eventError = (row: EventRow, f: string) => errors[`event.${row.key}.${f}`]
  const labelFor = (key: string) => {
    if (key === 'demo_ack' && isLive) return 'Live data acknowledgement'
    if (FIELD_LABEL[key]) return FIELD_LABEL[key]
    const [, rowKey, f] = key.split('.')
    const n = form.events.findIndex(e => e.key === rowKey) + 1
    return `Fixed event ${n} ${f}`
  }
  const inputIdFor = (key: string) => key.startsWith('event.') ? key.replace(/\./g, '-') : key

  const questions = [
    ['origin', form.origin, 'Where are you leaving from?', '你从哪个城市出发？'],
    ['destination', form.destination, 'Where would you like to go?', '你想去哪里？'],
    ['start_date', form.startDate, 'When do you leave?', '哪一天出发？'],
    ['end_date', form.endDate, 'When do you return?', '哪一天返程？'],
    ['timezone', form.timezone, 'Which time zone is your destination in?', '目的地使用哪个时区？'],
    ['budget_amount', form.budgetAmount, 'How much would you like to spend?', '整趟旅行的预算是多少？'],
    ['currency', form.currency, 'What currency is your budget in?', '预算使用哪种货币？'],
  ]
  const nextQuestion = questions.find(([, value]) => !value.trim())
  const needsAiHint = !form.modelConsent && Boolean(sysMode?.llm_enabled)
    && /photo|摄影|拍照|daily visit|sightseeing|景点|subway|地铁/i.test(`${form.rawGoal} ${form.preferences}`)

  usePageTitle(back ? 'Plan again' : 'Plan a trip')

  const returnLink = back && <Link to={back} className="plan-return">
    <ArrowLeft aria-hidden="true" size={16} />Back to original plan
  </Link>
  if (loading) return <section className="trip-editor grid gap-4">
    {returnLink}
    {loadError ? <div role="alert">{loadError} <button className={secondary}
      onClick={() => window.location.reload()}>Retry</button></div> : <p role="status">Loading trip details…</p>}
  </section>

  return <section className="trip-editor">
    {returnLink}
    <div className="plan-intro">
      <div>
        <h1>{back ? 'Plan again' : 'Plan a trip'}</h1>
        <p>{back ? 'Change your details to create a new trip. Your original plan stays saved.'
          : 'Plan a trip to one destination for one traveller.'}</p>
      </div>
      <div className="plan-status">
        {isLive && <span><span className="plan-dot" />Live quotes</span>}
        {isDemo && <span className="plan-demo">Demo data · MOCK</span>}
        {sysMode?.llm_enabled && <span><Sparkles size={15} aria-hidden="true" />AI configured</span>}
      </div>
    </div>

    {(errorList.length > 0 || formError) && (
      <div ref={summaryRef} tabIndex={-1} role="alert" className="plan-alert">
        <p className="font-bold">{formError || 'Check these details before planning'}</p>
        {errorList.length > 0 && <ul className="mt-2 list-disc pl-5">
          {errorList.map(([key, message]) => <li key={key}>
            <a href={`#${inputIdFor(key)}`} onClick={e => jumpToField(e, inputIdFor(key))}>{labelFor(key)}: {message}</a>
          </li>)}
        </ul>}
      </div>
    )}

    <form noValidate onSubmit={submit} className="plan-layout">
      <div className="plan-sections">
        <fieldset className="st-card">
          <legend><Sparkles aria-hidden="true" />Describe your trip <small>Optional</small></legend>
          <div className="plan-prompt">
            <label className="sr-only" htmlFor="raw_goal">Travel goal</label>
            <textarea {...describe('raw_goal', fieldError('raw_goal'), true)} rows={3}
              placeholder={isDemo ? 'Shanghai to Tokyo, Nov 16–18, 2026. Budget CNY 5,000.'
                : 'Shanghai to London, Dec 20–23. Budget CNY 20,000. Meeting on Dec 21, 10:00–11:30 at Canary Wharf.'}
              value={form.rawGoal} onChange={e => update('rawGoal', e.target.value)} />
            <div className="plan-prompt-bar">
              <small id="raw_goal-hint"><Languages size={16} aria-hidden="true" />English or Chinese</small>
              <button type="button" className={secondary} disabled={busy !== null || running} onClick={reviewGoal}>
                {busy === 'extract' ? <><LoaderCircle className="animate-spin" size={16} aria-hidden="true" />Extracting trip details…</>
                  : <>Extract &amp; fill form <ArrowRight size={16} aria-hidden="true" /></>}
              </button>
            </div>
          </div>
          {fieldError('raw_goal') && <small id="raw_goal-error" className="plan-error">{fieldError('raw_goal')}</small>}
          {missing && <div role="status" className="plan-response">
            {extractInfo?.extractor === 'llm' && <p>AI filled in your trip details. Review them below.</p>}
            {form.events.map(row => <p key={row.key} className="font-semibold">
              <LockKeyhole size={14} aria-label="Locked" className="inline" /> {row.date} {row.start}–{row.end} · {row.title}{row.location && ' · ' + row.location}
            </p>)}
            {nextQuestion ? <p>
              <strong>{nextQuestion[language === 'zh' ? 3 : 2]}</strong>{' '}
              <a href={'#' + nextQuestion[0]} onClick={e => jumpToField(e, nextQuestion[0])}>
                {language === 'zh' ? '填写' : 'Edit'} {labelFor(nextQuestion[0])}
              </a>
            </p> : <p><Check size={16} aria-hidden="true" className="inline" /> {language === 'zh'
              ? '旅行信息已填齐，请核对后开始规划。' : 'Trip details filled in. Review them before planning.'}</p>}
            {extractInfo?.warnings.map((w, i) => <p key={i} className="plan-warning">{w}</p>)}
          </div>}
        </fieldset>

        <fieldset className="st-card">
          <legend><MapPinned aria-hidden="true" />Trip details</legend>
          <div className="plan-fields">
            <div className="col-span-full">
              <Field id="trip_name" label="Trip name (optional)" error={fieldError('trip_name')}
                hint="Shown in My trips. If empty, the destination is used.">
                <input {...describe('trip_name', fieldError('trip_name'), true)} className={input} autoComplete="off"
                  maxLength={80} placeholder="Tokyo client visit" value={form.tripName} onChange={e => update('tripName', e.target.value)} />
              </Field>
            </div>
            <Field id="origin" label="From" error={fieldError('origin')}>
              <div className="plan-with-icon">
                <CircleDot size={17} aria-hidden="true" />
                <input {...describe('origin', fieldError('origin'))} className={input} autoComplete="off"
                  placeholder="Departure city" value={form.origin} onChange={e => update('origin', e.target.value)} />
              </div>
            </Field>
            <Field id="destination" label="To" error={fieldError('destination')}>
              <div className="plan-with-icon">
                <MapPin size={18} aria-hidden="true" />
                <input {...describe('destination', fieldError('destination'))} className={input} autoComplete="off"
                  placeholder="Destination city" value={form.destination} onChange={e => update('destination', e.target.value)} />
              </div>
            </Field>
            <Field id="start_date" label="Start date" error={fieldError('start_date')}>
              <input {...describe('start_date', fieldError('start_date'))} type="date" className={input}
                value={form.startDate} onChange={e => update('startDate', e.target.value)} />
            </Field>
            <Field id="end_date" label="End date" hint="Both travel dates count toward your trip." error={fieldError('end_date')}>
              <input {...describe('end_date', fieldError('end_date'), true)} type="date" className={input}
                min={form.startDate || undefined} value={form.endDate} onChange={e => update('endDate', e.target.value)} />
            </Field>
            <Field id="timezone" label="Destination time zone" error={fieldError('timezone')}>
              <div className="plan-with-icon">
                <Earth size={17} aria-hidden="true" />
                <input {...describe('timezone', fieldError('timezone'))} className={input} list="tz-options" placeholder="e.g. Asia/Tokyo"
                  autoComplete="off" spellCheck={false} value={form.timezone} onChange={e => update('timezone', e.target.value)} />
              </div>
              <datalist id="tz-options">{TIME_ZONES.map(tz => <option key={tz} value={tz} />)}</datalist>
            </Field>
            <div className="plan-money">
              <Field id="budget_amount" label="Budget" error={fieldError('budget_amount')}>
                <input {...describe('budget_amount', fieldError('budget_amount'))} inputMode="decimal" className={input}
                  placeholder="Amount" autoComplete="off" value={form.budgetAmount} onChange={e => update('budgetAmount', e.target.value)} />
              </Field>
              <Field id="currency" label="Currency" error={fieldError('currency')}>
                <select {...describe('currency', fieldError('currency'))} className={input} value={form.currency}
                  onChange={e => update('currency', e.target.value as TripForm['currency'])}>
                  <option value="">Choose</option>
                  {(sysMode?.supported_currencies ?? CURRENCIES).map(c => <option key={c} value={c}>{c}</option>)}
                </select>
              </Field>
            </div>
            <div className="col-span-full">
              <Field id="preferences" label="Preferences (optional)" hint="Separate preferences with commas. Enter “no activities” to leave free time open.">
                <input {...describe('preferences', undefined, true)} className={input} autoComplete="off"
                  placeholder="Museums, street food" value={form.preferences} onChange={e => update('preferences', e.target.value)} />
              </Field>
            </div>
          </div>
        </fieldset>

        <fieldset className="st-card">
          <legend><CalendarPlus aria-hidden="true" />Fixed events <small>Optional</small></legend>
          <div className="grid gap-4">
            <p className="plan-hint">Keep meetings and reservations at their original times.
              Enter times in {form.timezone.trim() || 'the destination time zone'}.</p>
            {form.events.map((row, i) => {
              const id = (f: string) => `event-${row.key}-${f}`
              return <div key={row.key} className="plan-fields plan-event">
                <div className="flex items-center justify-between col-span-full">
                  <h2 className="flex items-center gap-2 font-bold">
                    <LockKeyhole size={15} aria-hidden="true" />Fixed event {i + 1}
                  </h2>
                  <button type="button" className="plan-remove" aria-label={`Remove fixed event ${i + 1}`}
                    onClick={() => { setForm(f => ({ ...f, events: f.events.filter(e => e.key !== row.key) })); setConfirmed(null) }}>
                    <Trash2 size={15} aria-hidden="true" /> Remove
                  </button>
                </div>
                <Field id={id('title')} label="Title" error={eventError(row, 'title')}>
                  <input {...describe(id('title'), eventError(row, 'title'))} className={input}
                    value={row.title} onChange={e => updateEvent(row.key, { title: e.target.value })} />
                </Field>
                <Field id={id('location')} label="Location (optional)">
                  <input id={id('location')} className={input}
                    value={row.location} onChange={e => updateEvent(row.key, { location: e.target.value })} />
                </Field>
                <Field id={id('date')} label="Date" error={eventError(row, 'date')}>
                  <input {...describe(id('date'), eventError(row, 'date'))} type="date" className={input}
                    min={form.startDate || undefined} max={form.endDate || undefined}
                    value={row.date} onChange={e => updateEvent(row.key, { date: e.target.value })} />
                </Field>
                <div className="grid grid-cols-2 gap-2">
                  <Field id={id('start')} label="Starts" error={eventError(row, 'start')}>
                    <input {...describe(id('start'), eventError(row, 'start'))} type="time" className={input}
                      value={row.start} onChange={e => updateEvent(row.key, { start: e.target.value })} />
                  </Field>
                  <Field id={id('end')} label="Ends" error={eventError(row, 'end')}>
                    <input {...describe(id('end'), eventError(row, 'end'))} type="time" className={input}
                      value={row.end} onChange={e => updateEvent(row.key, { end: e.target.value })} />
                  </Field>
                </div>
              </div>
            })}
            <button type="button" className={`${secondary} justify-self-start`}
              onClick={() => { setForm(f => ({ ...f, events: [...f.events, newEventRow({ date: f.startDate })] })); setConfirmed(null) }}>
              <Plus size={17} aria-hidden="true" /> Add fixed event
            </button>
          </div>
        </fieldset>
      </div>

      <aside className="plan-review" aria-label="Review and confirm">
        <div className="st-card">
          <TripOverview form={form} />
          <div className="plan-approval">
            <fieldset>
              <legend>Data and permissions</legend>
              <div className="plan-option">
                <input {...describe('demo_ack', fieldError('demo_ack'), true)} type="checkbox"
                  checked={form.demoAck} onChange={e => update('demoAck', e.target.checked)} />
                <div>
                  <label htmlFor="demo_ack">{isLive ? 'Use live quotes' : isDemo ? 'Use demo data (MOCK)' : 'Use travel quotes'}</label>
                  <small id="demo_ack-hint">
                    {isLive
                      ? 'Get flight, hotel and exchange rate quotes from live providers. Prices may change.'
                      : isDemo ? 'Use sample flights, hotels, prices and routes from a fixed dataset.'
                      : 'The provider mode is unconfirmed. Quotes may use live providers or demo data.'}
                  </small>
                  {fieldError('demo_ack') && <small id="demo_ack-error" className="plan-error">{fieldError('demo_ack')}</small>}
                </div>
              </div>
              <div className="plan-option">
                <input id="model_consent" aria-describedby="model_consent-hint" type="checkbox"
                  checked={form.modelConsent} onChange={e => update('modelConsent', e.target.checked)} />
                <div>
                  <label htmlFor="model_consent">Allow AI assistance (optional)</label>
                  <small id="model_consent-hint">
                    Let DeepSeek read your trip description, compare options and suggest activities. Keep private details out.
                    Leave unchecked to use local rules.
                  </small>
                </div>
              </div>
              {needsAiHint && <p className="plan-warning">
                Enable AI assistance for photo spots and subway directions. Walks are available without AI.
              </p>}
            </fieldset>
            {USE_MOCK && <Field id="mock_case" label="Demo scenario (MOCK)">
              <select id="mock_case" className={input} value={mockCase} disabled={running}
                onChange={e => setMockCase(e.target.value as MockCase)}>
                {MOCK_CASES.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
              </select>
            </Field>}

            <button type="submit" className="plan-btn plan-btn-primary" disabled={busy !== null || running}>
              {busy === 'confirm' || running
                ? <><LoaderCircle className="animate-spin" aria-hidden="true" size={18} />{running ? 'Planning…' : 'Confirming…'}</>
                : <>Confirm and plan <ArrowRight size={18} aria-hidden="true" /></>}
            </button>
            <small className="text-center">Nothing is booked or charged.</small>

            {back && <Link to={back} className={secondary}>
              {saved ? 'Keep draft and go back' : 'Back to original plan'}
            </Link>}
            {confirmed && <p role="status" className="plan-hint">
              Inputs confirmed (version {confirmed.version_num}).
            </p>}
          </div>
        </div>

        <div ref={progressRef} className="scroll-mt-24">
          {run && <RunProgressBar run={run} onStop={stopPlanning} stopping={stopping} />}
        </div>
        {confirmed && run && !running && !run.version_id && <button type="button" className={secondary}
          onClick={() => startPlanning(confirmed.trip_id, confirmed.input_version_id)}>
          Try again
        </button>}

        {saved !== null && <p role="status" className="plan-saved">
          {saved ? <><Save size={16} aria-hidden="true" />Draft saved on this device for 24 hours or until sign-out. Review permissions each time.</>
            : <><CircleAlert size={16} aria-hidden="true" />Local storage is unavailable. Changes may be lost if you leave.</>}
        </p>}
      </aside>
    </form>
  </section>
}
