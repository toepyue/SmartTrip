import { ArrowLeft, CircleCheck, ShieldCheck, Ticket } from 'lucide-react'
import './results.css'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { createSimulation, getVersion, listVersions } from '../api/runs'
import { formatAmount } from '../lib/format'
import type { SimulationReceipt, Source, Version } from '../types/smarttrip'
import { usePageTitle } from '../lib/usePageTitle'

const MESSAGES: Record<string, string> = {
  VERSION_NOT_ACCEPTED: 'This plan is no longer your accepted plan. Go back and review it again.',
  EVIDENCE_EXPIRED: 'The price for this option has expired. Plan again to refresh it.',
}

function describe(option: Source): { label: string; detail: string; amount: string | null; currency: string } {
  const p = option.payload
  const currency = typeof p.currency === 'string' ? p.currency : 'CNY'
  if (option.category === 'lodging') {
    return {
      label: `Hotel ${option.source_id}`,
      detail: `${p.nights ?? '?'} nights`,
      amount: typeof p.total === 'string' ? p.total : null, currency,
    }
  }
  return {
    label: `Flight ${option.source_id}`,
    detail: p.round_trip ? 'Round trip' : 'One way',
    amount: typeof p.price === 'string' ? p.price : null, currency,
  }
}

export default function SimulationPage() {
  const { id } = useParams()
  const [searchParams] = useSearchParams()
  const tripId = id ?? ''
  const versionParam = searchParams.get('version')
  const [version, setVersion] = useState<Version | null>(null)
  const [notice, setNotice] = useState('')
  const [choice, setChoice] = useState('')
  const [understood, setUnderstood] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [receipt, setReceipt] = useState<SimulationReceipt | null>(null)
  const keyRef = useRef<string | null>(null)

  useEffect(() => {
    let ignore = false
    setVersion(null); setNotice(''); setError('')
    listVersions(tripId)
      .then(async list => {
        const versionId = versionParam ?? list.current_accepted_version_id
        if (!versionId) { if (!ignore) setNotice('Accept a plan first. Only your accepted plan can be handed off.'); return }
        const loaded = await getVersion(tripId, versionId)
        if (ignore) return
        if (loaded.state !== 'Accepted') { setNotice('Only your accepted plan can be handed off.'); return }
        setVersion(loaded)
        setChoice(loaded.evidence.find(e => e.category === 'lodging')?.source_id
          ?? loaded.evidence.find(e => e.category === 'transport')?.source_id ?? '')
      })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [tripId, versionParam])

  async function confirm() {
    if (!version || !choice || !understood) return
    keyRef.current ??= crypto.randomUUID()
    setBusy(true); setError('')
    try {
      setReceipt(await createSimulation(tripId, version.version_id, choice, keyRef.current))
      keyRef.current = null
    } catch (e) {
      if (e instanceof ApiError) { keyRef.current = null; setError(MESSAGES[e.code ?? ''] ?? e.message) }
      else setError('Could not reach SmartTrip. Try again; no second receipt will be created.')
    } finally { setBusy(false) }
  }

  const back = <Link to={`/trips/${tripId}${version ? `?version=${version.version_id}` : ''}`} className="result-back"><ArrowLeft size={16} aria-hidden="true" /> Back to the plan</Link>

  usePageTitle(receipt ? 'Simulation complete' : version || notice ? 'Simulate booking' : null, receipt ? 'receipt' : '')

  if (error && !version) return <p role="alert">{error}</p>
  if (notice) return <section className="trip-results st-card p-6">
    <h1>Simulate booking</h1><p className="mt-2">{notice}</p><p className="mt-3">{back}</p>
  </section>
  if (!version) return <p>Loading plan…</p>

  const options = version.evidence.filter(e => e.category === 'lodging' || e.category === 'transport')
  const selected = options.find(o => o.source_id === choice)
  const summary = selected ? describe(selected) : null

  if (receipt) return <section className="trip-results mx-auto max-w-3xl">
    <h1>Simulation complete</h1>
    <div role="status" className="st-card result-panel grid gap-2">
      <p className="flex items-center gap-2 text-lg font-bold text-[var(--blue)]"><CircleCheck size={20} aria-hidden="true" /> Actual charge {formatAmount(receipt.actual_charge, receipt.currency)}</p>
      <p>Nothing was booked or paid, and no data was sent to anyone.</p>
      <dl className="mt-2 simulation-values">
        <dt className="font-semibold">Receipt</dt><dd className="break-all">{receipt.receipt_id}</dd>
        <dt className="font-semibold">Option</dt><dd>{receipt.option_source_id} (version {receipt.version_num})</dd>
        <dt className="font-semibold">Disclosed price</dt><dd>{formatAmount(receipt.disclosed_amount, receipt.currency)}</dd>
        <dt className="font-semibold">Mode</dt><dd>{receipt.mode}</dd>
        <dt className="font-semibold">External sharing</dt><dd>{receipt.external_sharing}</dd>
      </dl>
    </div>
    <p>{back}</p>
  </section>

  return <section className="trip-results">
    {back}
    <div className="flex flex-wrap items-center gap-3">
      <h1>Simulate booking</h1>
      <span className="result-tag is-locked">MOCK</span>
    </div>
    <p className="text-[var(--muted)]">A rehearsal of the booking step for your accepted plan (version {version.version_num}). No real booking or payment is made.</p>

    <div className="grid items-start gap-4 lg:grid-cols-2">
      <section className="st-card result-panel grid gap-3">
        <h2><Ticket size={20} aria-hidden="true" /> What would be booked</h2>
        <fieldset className="grid min-w-0 gap-2">
          <legend className="sr-only">Option</legend>
          {options.map(o => {
            const d = describe(o)
            return <label key={o.source_id} className="simulation-option">
              <input type="radio" name="option" value={o.source_id} checked={choice === o.source_id}
                onChange={() => { setChoice(o.source_id); keyRef.current = null }} className="size-4 shrink-0" />
              <span>
                <strong className="block">{d.label}</strong>
                {d.detail} · {d.amount === null ? 'Unknown' : formatAmount(d.amount, d.currency)}
              </span>
            </label>
          })}
        </fieldset>
        {summary && <p className="text-sm font-semibold text-[var(--blue)]">{summary.label} / {summary.detail} / {summary.amount === null ? 'Unknown' : formatAmount(summary.amount, summary.currency)}</p>}
      </section>

      <section className="st-card result-panel grid gap-2">
        <h2><ShieldCheck size={20} aria-hidden="true" /> What actually happens</h2>
        <dl className="simulation-values">
          <dt className="font-semibold">Mode</dt><dd>MOCK</dd>
          <dt className="font-semibold">Checks</dt><dd>{version.validation.status === 'Valid against evidence' ? 'Checks passed' : version.validation.status}</dd>
          <dt className="font-semibold">External sharing</dt><dd>none</dd>
          <dt className="font-semibold">Actual charge</dt><dd>{formatAmount('0', summary?.currency ?? 'CNY')}</dd>
        </dl>
      </section>
    </div>

    <section className="st-card result-panel grid gap-3">
      <label className="flex gap-3">
        <input type="checkbox" checked={understood} onChange={e => setUnderstood(e.target.checked)} className="mt-1 size-5 shrink-0" />
        <span>I understand this is only a simulation and no booking is made.</span>
      </label>
      <div className="flex flex-wrap items-center gap-4">
        <button type="button" onClick={confirm} disabled={!understood || !choice || busy}
          className="result-action primary">
          {busy ? 'Confirming…' : 'Confirm simulation'}
        </button>
        <Link to={`/trips/${tripId}?version=${version.version_id}`} className="font-semibold">Cancel</Link>
      </div>
      {error && <p role="alert" className="font-medium text-[#8f2632]">{error}</p>}
    </section>
  </section>
}
