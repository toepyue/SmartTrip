// UI-01 行程录入与授权（王华川 / P4）
// 左侧：自然语言目标 → [Review extracted inputs] → 结构化字段与固定日程；右侧：演示数据确认与可选模型授权。
import { useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import type { FormEvent, MouseEvent, ReactNode } from 'react'
import { ApiError } from '../api/client'
import { confirmTrip, createTrip, setConsent, USE_MOCK } from '../api/trips'
import { MOCK_CASES, startRun, stopRun, waitForRun } from '../api/runs'
import type { MockCase } from '../api/runs'
import RunProgressBar from '../components/RunProgressBar'
import { usePageTitle } from '../lib/usePageTitle'
import type { ConfirmTripResponse, Run } from '../types/smarttrip'
import {
  applyDraft, emptyForm, FIELD_LABEL, newEventRow, SERVER_FIELD, validateTripForm,
} from '../lib/tripValidation'
import type { EventRow, FieldErrors, TripForm } from '../lib/tripValidation'


const input = 'w-full min-w-0 rounded-md border border-[#71837e] bg-white px-3 py-2 aria-[invalid=true]:border-[#8f2632] aria-[invalid=true]:border-2'
const primary = 'rounded-md bg-[#086053] px-4 py-2.5 font-semibold text-white disabled:opacity-60'
const secondary = 'rounded-md border border-[#086053] px-4 py-2 font-semibold text-[#07564c] disabled:opacity-60'
const TIME_ZONES = ['Asia/Tokyo', 'Asia/Shanghai', 'Asia/Seoul', 'Asia/Singapore', 'Europe/London', 'America/New_York']

function Field({ id, label, hint, error, children }: {
  id: string; label: string; hint?: string; error?: string; children: ReactNode
}) {
  return <div className="grid content-start gap-1">
    <label htmlFor={id} className="font-semibold">{label}</label>
    {children}
    {hint && <small id={`${id}-hint`} className="text-[#4e615b]">{hint}</small>}
    {error && <small id={`${id}-error`} className="font-medium text-[#8f2632]">{error}</small>}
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

export default function TripInputPage() {
  const [form, setForm] = useState<TripForm>(emptyForm)
  const [errors, setErrors] = useState<FieldErrors>({})
  const [tripId, setTripId] = useState<string | null>(null)
  const [missing, setMissing] = useState<string[] | null>(null)
  const [busy, setBusy] = useState<'extract' | 'confirm' | null>(null)
  const [formError, setFormError] = useState('')
  const [confirmed, setConfirmed] = useState<ConfirmTripResponse | null>(null)
  const summaryRef = useRef<HTMLDivElement>(null)
  const [run, setRun] = useState<Run | null>(null)
  const [stopping, setStopping] = useState(false)
  const [mockCase, setMockCase] = useState<MockCase>('baseline')
  const pollRef = useRef<AbortController | null>(null)
  const progressRef = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()
  const running = run?.status === 'Queued' || run?.status === 'Running'

  useEffect(() => () => pollRef.current?.abort(), [])

  function update<K extends keyof TripForm>(key: K, value: TripForm[K]) {
    setForm(f => ({ ...f, [key]: value }))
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
    setBusy('extract'); setErrors({}); setFormError('')
    try {
      const created = await createTrip({ raw_goal: form.rawGoal.trim() })
      setTripId(created.trip_id)
      setForm(f => applyDraft(f, created.draft))
      setMissing(created.missing_fields)
    } catch (e) { serverError(e) } finally { setBusy(null) }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const { errors: found, request } = validateTripForm(form)
    if (!request) { showErrors(found); return }
    setBusy('confirm'); setErrors({}); setFormError('')
    try {
      const id = tripId ?? (await createTrip({ raw_goal: form.rawGoal.trim() || null, draft: request })).trip_id
      setTripId(id)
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
      
      if (finished.version_id) navigate(`/trips/${finished.trip_id}?version=${finished.version_id}`)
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
      if (stopped.version_id) navigate(`/trips/${stopped.trip_id}?version=${stopped.version_id}`)
    } catch (e) { serverError(e) } finally { setStopping(false) }
  }

  const errorList = Object.entries(errors)
  const fieldError = (name: string) => errors[name]
  const eventError = (row: EventRow, f: string) => errors[`event.${row.key}.${f}`]
  const labelFor = (key: string) => {
    if (FIELD_LABEL[key]) return FIELD_LABEL[key]
    const [, rowKey, f] = key.split('.')
    const n = form.events.findIndex(e => e.key === rowKey) + 1
    return `Fixed event ${n} ${f}`
  }
  const inputIdFor = (key: string) => key.startsWith('event.') ? key.replace(/\./g, '-') : key

  usePageTitle('Plan a trip')

  return <section className="mx-auto max-w-6xl">
    <div className="flex flex-wrap items-center gap-3">
      <h1>Plan a trip</h1>
      {USE_MOCK && <span className="rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]">MOCK</span>}
    </div>
    <p className="mt-1 text-[#4e615b]">One traveller, one destination, 1–7 days. Nothing is booked or charged.</p>

    {(errorList.length > 0 || formError) && (
      <div ref={summaryRef} tabIndex={-1} role="alert" className="mt-4 rounded-md border-2 border-[#8f2632] bg-[#fdf1f2] p-4">
        <p className="font-semibold text-[#8f2632]">{formError || 'Please fix the following before continuing:'}</p>
        {errorList.length > 0 && <ul className="mt-2 list-disc pl-5">
          {errorList.map(([key, message]) => <li key={key}>
            <a href={`#${inputIdFor(key)}`} onClick={e => jumpToField(e, inputIdFor(key))} className="text-[#8f2632]! underline">{labelFor(key)}: {message}</a>
          </li>)}
        </ul>}
      </div>
    )}

    <form noValidate onSubmit={submit} className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(18rem,1fr)]">
      <div className="grid gap-6">
        {/* 1. 自然语言目标 */}
        <fieldset className="rounded-xl border border-[#cddad5] bg-white p-5">
          <legend className="float-left mb-4 w-full text-lg font-semibold">Describe your trip</legend>
          <div className="clear-left grid gap-3">
          <Field id="raw_goal" label="Travel goal" error={fieldError('raw_goal')}
            hint="Optional. For example: Three days in Tokyo for business from Shanghai, CNY 5000.">
            <textarea {...describe('raw_goal', fieldError('raw_goal'), true)} rows={3} className={input}
              value={form.rawGoal} onChange={e => update('rawGoal', e.target.value)} />
          </Field>
          <div>
            <button type="button" className={secondary} disabled={busy !== null} onClick={reviewGoal}>
              {busy === 'extract' ? 'Reading your goal…' : 'Review extracted inputs'}
            </button>
          </div>
          {missing && <p role="status" className="rounded-md bg-[#eef5f2] p-3">
            {missing.length === 0
              ? 'All required fields were filled from your goal. Check them below.'
              : `Filled what we could. Please add: ${missing.map(m => FIELD_LABEL[m] ?? m).join(', ')}.`}
          </p>}
          </div>
        </fieldset>

        {/* 2. 结构化字段 */}
        <fieldset className="rounded-xl border border-[#cddad5] bg-white p-5">
          <legend className="float-left mb-4 w-full text-lg font-semibold">Trip details</legend>
          <div className="clear-left grid gap-4 sm:grid-cols-2">
              <Field id="origin" label="From" error={fieldError('origin')}>
            <input {...describe('origin', fieldError('origin'))} className={input} autoComplete="off"
              value={form.origin} onChange={e => update('origin', e.target.value)} />
          </Field>
          <Field id="destination" label="To" hint="One destination only." error={fieldError('destination')}>
            <input {...describe('destination', fieldError('destination'), true)} className={input} autoComplete="off"
              value={form.destination} onChange={e => update('destination', e.target.value)} />
          </Field>
          <Field id="start_date" label="Start date" error={fieldError('start_date')}>
            <input {...describe('start_date', fieldError('start_date'))} type="date" className={input}
              value={form.startDate} onChange={e => update('startDate', e.target.value)} />
          </Field>
          <Field id="end_date" label="End date" hint="Both dates count. 1–7 days." error={fieldError('end_date')}>
            <input {...describe('end_date', fieldError('end_date'), true)} type="date" className={input}
              min={form.startDate || undefined} value={form.endDate} onChange={e => update('endDate', e.target.value)} />
          </Field>
          <Field id="timezone" label="Time zone" hint="Destination time zone, e.g. Asia/Tokyo." error={fieldError('timezone')}>
            <input {...describe('timezone', fieldError('timezone'), true)} className={input} list="tz-options"
              autoComplete="off" spellCheck={false} value={form.timezone} onChange={e => update('timezone', e.target.value)} />
            <datalist id="tz-options">{TIME_ZONES.map(tz => <option key={tz} value={tz} />)}</datalist>
          </Field>
          <div className="grid grid-cols-[minmax(0,1fr)_7rem] gap-3">
            <Field id="budget_amount" label="Budget" error={fieldError('budget_amount')}>
              <input {...describe('budget_amount', fieldError('budget_amount'))} inputMode="decimal" className={input}
                autoComplete="off" value={form.budgetAmount} onChange={e => update('budgetAmount', e.target.value)} />
            </Field>
            <Field id="currency" label="Currency" error={fieldError('currency')}>
              <select {...describe('currency', fieldError('currency'))} className={input} value={form.currency}
                onChange={e => update('currency', e.target.value as TripForm['currency'])}>
                <option value="">Choose</option>
                <option value="CNY">CNY</option>
                <option value="JPY">JPY</option>
              </select>
            </Field>
          </div>
          <div className="sm:col-span-2">
            <Field id="preferences" label="Preferences" hint="Optional. Separate with commas, e.g. public transit, near the office.">
              <input {...describe('preferences', undefined, true)} className={input} autoComplete="off"
                value={form.preferences} onChange={e => update('preferences', e.target.value)} />
            </Field>
          </div>
          </div>
        </fieldset>

        {/* 3. 固定日程（硬约束，规划时不会被移动） */}
        <fieldset className="rounded-xl border border-[#cddad5] bg-white p-5">
          <legend className="float-left mb-4 w-full text-lg font-semibold">Fixed events</legend>
          <div className="clear-left grid gap-4">
          <p className="text-[#4e615b]">Meetings that cannot move. Times are local to the trip's time zone
            {form.timezone.trim() ? ` (${form.timezone.trim()})` : ''}. Each one is <strong>LOCKED</strong> during planning.</p>
          {form.events.length === 0 && <p className="italic text-[#4e615b]">No fixed events.</p>}
          {form.events.map((row, i) => {
            const id = (f: string) => `event-${row.key}-${f}`
            return <div key={row.key} className="grid gap-3 rounded-lg border border-[#cddad5] p-4 sm:grid-cols-2">
              <div className="flex items-center justify-between sm:col-span-2">
                <h2 className="font-semibold">Fixed event {i + 1} <span className="ml-2 rounded bg-[#e3ece9] px-2 py-0.5 text-xs font-bold">LOCKED</span></h2>
                <button type="button" className="text-[#8f2632] underline" aria-label={`Remove fixed event ${i + 1}`}
                  onClick={() => { setForm(f => ({ ...f, events: f.events.filter(e => e.key !== row.key) })); setConfirmed(null) }}>Remove</button>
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
              <div className="grid grid-cols-2 gap-3">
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
          <div>
            <button type="button" className={secondary}
              onClick={() => { setForm(f => ({ ...f, events: [...f.events, newEventRow({ date: f.startDate })] })); setConfirmed(null) }}>
              Add fixed event
            </button>
          </div>
          </div>
        </fieldset>
      </div>

      {/* 4. 右侧：授权与确认 */}
      <aside className="grid content-start gap-4">
        <fieldset className="rounded-xl border border-[#cddad5] bg-white p-5">
          <legend className="float-left mb-4 w-full text-lg font-semibold">Data and permissions</legend>
          <div className="clear-left grid gap-4">
          <div className="flex gap-3">
            <input {...describe('demo_ack', fieldError('demo_ack'), true)} type="checkbox" className="mt-1 size-5 shrink-0"
              checked={form.demoAck} onChange={e => update('demoAck', e.target.checked)} />
            <div className="grid gap-1">
              <label htmlFor="demo_ack" className="font-semibold">Use demo data (MOCK)</label>
              <small id="demo_ack-hint" className="text-[#4e615b]">Prices, flights, hotels and routes come from a fixed demo data set. No real booking or payment is made.</small>
              {fieldError('demo_ack') && <small id="demo_ack-error" className="font-medium text-[#8f2632]">{fieldError('demo_ack')}</small>}
            </div>
          </div>
          <div className="flex gap-3">
            <input id="model_consent" aria-describedby="model_consent-hint" type="checkbox" className="mt-1 size-5 shrink-0"
              checked={form.modelConsent} onChange={e => update('modelConsent', e.target.checked)} />
            <div className="grid gap-1">
              <label htmlFor="model_consent" className="font-semibold">Allow AI model assistance (optional)</label>
              <small id="model_consent-hint" className="text-[#4e615b]">Shares trip details with names, meeting titles and contact details removed. If unticked, the deterministic demo planner is used.</small>
            </div>
          </div>
          </div>
        </fieldset>

                {USE_MOCK && <div className="grid gap-1">
          <label htmlFor="mock_case" className="font-semibold">Demo scenario (MOCK)</label>
          <select id="mock_case" className={input} value={mockCase} disabled={running}
            onChange={e => setMockCase(e.target.value as MockCase)}>
            {MOCK_CASES.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
          </select>
        </div>}

        <button type="submit" className={primary} disabled={busy !== null || running}>
          {busy === 'confirm' ? 'Confirming…' : 'Confirm and plan'}
        </button>

        {confirmed && <p role="status" className="text-sm text-[#4e615b]">
          Inputs confirmed (version {confirmed.version_num}).
        </p>}

        <div ref={progressRef} className="scroll-mt-4">
          {run && <RunProgressBar run={run} onStop={stopPlanning} stopping={stopping} />}
        </div>

        {confirmed && run && !running && !run.version_id && <button type="button" className={secondary}
          onClick={() => startPlanning(confirmed.trip_id, confirmed.input_version_id)}>
          Try again
        </button>}
      </aside>
    </form>
  </section>
}
