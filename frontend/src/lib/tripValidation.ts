// UI-01 表单的本地校验：规则与 孙琮贺 的 trip_inputs.py（confirmed_fields）保持一致，
// 让用户在提交前就看到错误。服务端仍会再校验一次，以服务端结果为准。
import type { ConfirmTripRequest, Currency, FixedEvent, TripDraft } from '../types/smarttrip'
import { inclusiveDays, isValidTimeZone, localToUtc, utcToLocal } from './time'

export interface EventRow {
  key: string
  title: string
  date: string // 当地日期 YYYY-MM-DD
  start: string // 当地时间 HH:MM
  end: string
  location: string
}

export interface TripForm {
  rawGoal: string
  tripName: string
  origin: string
  destination: string
  startDate: string
  endDate: string
  timezone: string
  budgetAmount: string
  currency: Currency | ''
  preferences: string // 逗号或换行分隔
  events: EventRow[]
  demoAck: boolean // 必须勾选：知道这是 MOCK 演示数据、不产生真实预订
  modelConsent: boolean // 可选：允许把脱敏后的行程信息发给模型
}

export type FieldErrors = Record<string, string>

export const emptyForm: TripForm = {
  rawGoal: '', tripName: '', origin: '', destination: '', startDate: '', endDate: '', timezone: '',
  budgetAmount: '', currency: '', preferences: '', events: [], demoAck: false, modelConsent: false,
}

let rowCounter = 0
export function newEventRow(partial: Partial<EventRow> = {}): EventRow {
  rowCounter += 1
  return { key: `row-${rowCounter}`, title: '', date: '', start: '', end: '', location: '', ...partial }
}

const MULTI_DESTINATION = /[/;、]|\s+(?:or|and)\s+|或者|以及/i
const DATE = /^\d{4}-\d{2}-\d{2}$/
const AMOUNT = /^\d+(?:\.\d+)?$/

export function validateTripForm(form: TripForm): { errors: FieldErrors; request?: ConfirmTripRequest } {
  const errors: FieldErrors = {}
  const origin = form.origin.trim()
  const destination = form.destination.trim()
  const timezone = form.timezone.trim()
  const budget = form.budgetAmount.replace(/,/g, '').trim()

  if (form.tripName.trim().length > 80) errors.trip_name = 'Use at most 80 characters for the trip name.'
  if (!origin) errors.origin = 'Enter where the trip starts.'
  if (!destination) errors.destination = 'Enter a destination.'
  else if (MULTI_DESTINATION.test(destination)) errors.destination = 'Choose a single destination.'

  if (!DATE.test(form.startDate)) errors.start_date = 'Choose a start date.'
  if (!DATE.test(form.endDate)) errors.end_date = 'Choose an end date.'
  if (!errors.start_date && !errors.end_date) {
    const days = inclusiveDays(form.startDate, form.endDate)
    if (days < 1) errors.end_date = 'The end date must be on or after the start date.'
    else if (days > 7) errors.end_date = `Trips can be 1 to 7 days long. This one is ${days} days.`
  }

  if (!timezone) errors.timezone = 'Enter the destination time zone, e.g. Asia/Tokyo.'
  else if (!isValidTimeZone(timezone)) errors.timezone = 'Use a valid IANA time zone, e.g. Asia/Tokyo.'

  if (!budget) errors.budget_amount = 'Enter your budget.'
  else if (!AMOUNT.test(budget)) errors.budget_amount = 'Use a number without symbols, e.g. 5000 or 5000.00.'

  if (!form.currency) errors.currency = 'Choose a currency.'
  if (!form.demoAck) errors.demo_ack = 'Tick this box to continue.'

  // 固定日程：时间按行程时区录入，换算成 UTC 后检查范围与重叠
  const events: FixedEvent[] = []
  form.events.forEach((row, index) => {
    const at = (field: string) => `event.${row.key}.${field}`
    if (!row.title.trim()) errors[at('title')] = 'Give this event a title.'
    if (!DATE.test(row.date)) errors[at('date')] = 'Choose the event date.'
    else if (!errors.start_date && !errors.end_date && (row.date < form.startDate || row.date > form.endDate)) {
      errors[at('date')] = 'Fixed events must be inside the trip dates.'
    }
    if (!row.start) errors[at('start')] = 'Enter a start time.'
    if (!row.end) errors[at('end')] = 'Enter an end time.'
    if (errors.timezone || errors[at('date')] || errors[at('start')] || errors[at('end')]) return

    const start = localToUtc(row.date, row.start, timezone)
    const end = localToUtc(row.date, row.end, timezone)
    const reason = (r: string) => r === 'nonexistent'
      ? 'This time does not exist in this time zone (clock change).'
      : r === 'ambiguous' ? 'This time happens twice in this time zone (clock change). Pick another time.'
      : 'Use a valid time.'
    if (!start.ok) { errors[at('start')] = reason(start.reason); return }
    if (!end.ok) { errors[at('end')] = reason(end.reason); return }
    if (end.utc <= start.utc) { errors[at('end')] = 'The end time must be after the start time.'; return }
    if (errors[at('title')]) return
    events.push({
      id: `E-${String(index + 1).padStart(2, '0')}`,
      title: row.title.trim(),
      start_utc: start.utc,
      end_utc: end.utc,
      tz: timezone,
      location: row.location.trim() || null,
      locked: true,
    })
  })

  const sorted = [...events].sort((a, b) => a.start_utc.localeCompare(b.start_utc))
  for (let i = 1; i < sorted.length; i++) {
    if (sorted[i].start_utc < sorted[i - 1].end_utc) {
      const row = form.events[Number(sorted[i].id.slice(2)) - 1]
      errors[`event.${row.key}.start`] = `This overlaps with "${sorted[i - 1].title}".`
    }
  }

  if (Object.keys(errors).length > 0) return { errors }
  return {
    errors,
    request: {
      origin, destination,
      start_date: form.startDate, end_date: form.endDate,
      timezone, budget_amount: budget, currency: form.currency as Currency,
      preferences: form.preferences.split(/[,\n]/).map(p => p.trim()).filter(Boolean),
      fixed_events: events,
    },
  }
}

// 服务端返回的草稿 → 表单（replace=true 时用新提取的非空值覆盖，适合用户修改描述后重新提取）
export function applyDraft(form: TripForm, draft: TripDraft, replace = false): TripForm {
  const pick = (current: string, next: string | null) =>
    replace ? (next ?? current) : (current.trim() ? current : next ?? '')
  const tz = pick(form.timezone, draft.timezone)
  const mappedEvents = tz && draft.fixed_events.length > 0
    ? draft.fixed_events.map(e => {
        const s = utcToLocal(e.start_utc, tz)
        return newEventRow({ title: e.title, date: s.date, start: s.time, end: utcToLocal(e.end_utc, tz).time, location: e.location ?? '' })
      })
    : null
  return {
    ...form,
    origin: pick(form.origin, draft.origin),
    destination: pick(form.destination, draft.destination),
    startDate: pick(form.startDate, draft.start_date),
    endDate: pick(form.endDate, draft.end_date),
    timezone: tz,
    budgetAmount: pick(form.budgetAmount, draft.budget_amount),
    currency: replace ? (draft.currency ?? form.currency) : (form.currency || draft.currency || ''),
    preferences: replace
      ? (draft.preferences.length > 0 ? draft.preferences.join(', ') : form.preferences)
      : (form.preferences.trim() ? form.preferences : draft.preferences.join(', ')),
    events: replace
      ? (mappedEvents ?? form.events)
      : (form.events.length > 0 || !mappedEvents ? form.events : mappedEvents),
  }
}

// 表单字段名 ↔ 服务端字段名，用于把服务端 400 错误定位回输入框
export const SERVER_FIELD: Record<string, string> = {
  origin: 'origin', destination: 'destination', start_date: 'start_date', end_date: 'end_date',
  timezone: 'timezone', budget_amount: 'budget_amount', currency: 'currency', title: 'trip_name',
}

export const FIELD_LABEL: Record<string, string> = {
  trip_name: 'Trip name', origin: 'From', destination: 'To', start_date: 'Start date', end_date: 'End date',
  timezone: 'Time zone', budget_amount: 'Budget', currency: 'Currency', raw_goal: 'Travel goal',
  fixed_events: 'Fixed events', demo_ack: 'Demo data acknowledgement',
}
