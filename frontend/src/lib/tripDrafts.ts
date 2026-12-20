import { getTrip, getVersionInput } from '../api/trips'
import { applyDraft, emptyForm, newEventRow, type TripForm } from './tripValidation'

const prefix = 'smarttrip:draft:v1:'
const lifetime = 24 * 60 * 60 * 1000

export function draftKey(account: string, trip: string, version: string) {
  return prefix + JSON.stringify([account, trip, version])
}

export function clearDrafts(expiredOnly = false) {
  removeDrafts(prefix, expiredOnly)
}

export function clearTripDrafts(account: string, trip: string) {
  // Match every version and preference suffix, including the comma after the
  // exact trip ID so a similarly named trip cannot match.
  removeDrafts(prefix + JSON.stringify([account, trip]).slice(0, -1) + ',', false)
}

// Only remove SmartTrip drafts. Storage may be unavailable in private browsing.
function removeDrafts(keyPrefix: string, expiredOnly: boolean) {
  try {
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(keyPrefix)) continue
      if (expiredOnly) {
        try { if (JSON.parse(localStorage.getItem(key) ?? 'null')?.expires > Date.now()) continue }
        catch { /* discard unreadable drafts */ }
      }
      localStorage.removeItem(key)
    }
  } catch { /* storage disabled */ }
}

function read(key: string) {
  try {
    const item = JSON.parse(localStorage.getItem(key) ?? 'null')
    return item?.expires > Date.now() ? item.value : null
  } catch { return null }
}

function save(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify({ expires: Date.now() + lifetime, value }))
    return true
  } catch { return false }
}

export function saveForm(key: string, form: TripForm) {
  const { demoAck, modelConsent, ...fields } = form
  return save(key, fields)
}

export function loadForm(key: string): TripForm | null {
  const fields = read(key)
  if (!fields || !Array.isArray(fields.events)) return null
  const form: TripForm = { ...emptyForm, events: [] }
  for (const name of Object.keys(emptyForm) as (keyof TripForm)[]) {
    if (name === 'events' || name === 'demoAck' || name === 'modelConsent') continue
    if (name === 'tripName' && fields[name] === undefined) continue
    if (typeof fields[name] !== 'string') return null
    if (name === 'currency') {
      const currency = fields.currency
      if (!['', 'CNY', 'USD', 'EUR', 'GBP', 'JPY', 'HKD', 'SGD'].includes(currency)) return null
      form.currency = currency
    } else form[name] = fields[name]
  }
  for (const row of fields.events) {
    if (!row || !['title', 'location', 'date', 'start', 'end'].every(k => typeof row[k] === 'string')) return null
    const { title, location, date, start, end } = row
    form.events.push(newEventRow({ title, location, date, start, end }))
  }
  return form
}

export async function restoreVersion(key: string, trip: string, version: string, signal: AbortSignal) {
  const [data, summary] = await Promise.all([
    getVersionInput(trip, version, signal),
    getTrip(trip, signal).catch(() => null),
  ])
  const form = applyDraft({ ...emptyForm, rawGoal: data.raw_goal ?? '' }, data)
  if (summary && summary.title.trim() !== form.destination.trim()) form.tripName = summary.title
  const extra = loadPreferences(key + ':applied')
  if (extra) form.preferences = [...new Set([...data.preferences, ...extra.split(', ')])].join(', ')
  return form
}

export function savePreferences(key: string, text: string) {
  return save(key + ':prefs', text)
}

export function loadPreferences(key: string): string {
  const text = read(key + ':prefs')
  return typeof text === 'string' ? text : ''
}
