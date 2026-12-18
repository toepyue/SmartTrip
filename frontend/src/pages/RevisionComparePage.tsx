import { ArrowLeft, Check, LockKeyhole } from 'lucide-react'
import './results.css'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/client'
import { acceptVersion, getVersion, listVersions, rejectVersion } from '../api/runs'
import ValidationBanner from '../components/ValidationBanner'
import { CATEGORY_LABEL, formatAmount, formatDay, formatTime, localDate } from '../lib/format'
import { subtractAmounts } from '../lib/money'
import type { Version } from '../types/smarttrip'
import { usePageTitle } from '../lib/usePageTitle'

const MESSAGES: Record<string, string> = {
  VERSION_CONFLICT: 'Another version was accepted in the meantime. Reload the page and compare again.',
  INPUT_VERSION_CONFLICT: 'Your trip inputs changed after this plan was made. Plan again to get an up-to-date version.',
  EVIDENCE_EXPIRED: 'Some prices or times in this plan have expired. Plan again to refresh them.',
}

function lodging(version: Version) {
  const source = version.evidence.find(e => e.category === 'lodging')
  return {
    id: source?.source_id ?? '—',
    commute: typeof source?.payload.commute_to_office_min === 'number' ? source.payload.commute_to_office_min : null,
  }
}

function Change({ before, after, currency, headroom = false }: { before: string | null; after: string | null; currency: string; headroom?: boolean }) {
  if (before === null || after === null) return <span className="text-[var(--muted)]">Unknown</span>
  const diff = subtractAmounts(after, before)
  if (/^-?0+(\.0+)?$/.test(diff)) return <span className="text-[var(--muted)]">No change</span>
  const up = !diff.startsWith('-')
  return <span className={`font-semibold ${up !== headroom ? 'text-[#8f2632]' : 'text-[var(--blue)]'}`}>
    {up ? '+' : ''}{formatAmount(diff, currency)}
  </span>
}

function Row({ label, before, after, change, strong }: {
  label: string; before: ReactNode; after: ReactNode; change: ReactNode; strong?: boolean
}) {
  return <tr className={strong ? 'compare-total' : undefined}>
    <th scope="row">{label}</th>
    <td><span aria-hidden="true">Accepted</span>{before}</td>
    <td><span aria-hidden="true">Candidate</span>{after}</td>
    <td><span aria-hidden="true">Change</span>{change}</td>
  </tr>
}

export default function RevisionComparePage() {
  const { id } = useParams()
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const [pair, setPair] = useState<{ current: Version; candidate: Version } | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState<'accept' | 'keep' | null>(null)
  const keyRef = useRef<string | null>(null)
  const tripId = id ?? ''
  const candidateParam = searchParams.get('candidate')

  useEffect(() => {
    let ignore = false
    setPair(null); setNotice(''); setError('')
    listVersions(tripId)
      .then(async list => {
        const currentId = list.current_accepted_version_id
        const candidateId = candidateParam
          ?? list.versions.find(v => v.state === 'Candidate' && v.version_id !== currentId)?.version_id
        if (!currentId) { if (!ignore) setNotice('Accept a plan first. A new candidate is compared against your accepted plan.'); return }
        if (!candidateId) { if (!ignore) setNotice('There is no candidate version to compare yet.'); return }
        const [current, candidate] = await Promise.all([getVersion(tripId, currentId), getVersion(tripId, candidateId)])
        if (ignore) return
        if (candidate.base_version_id && candidate.base_version_id !== currentId) {
          setNotice('Your accepted plan has changed. Open it to request a new comparison.')
          return
        }
        setPair({ current, candidate })
      })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [tripId, candidateParam])

  async function accept() {
    if (!pair) return
    keyRef.current ??= crypto.randomUUID()
    setBusy('accept'); setError('')
    try {
      await acceptVersion(tripId, pair.candidate.version_id, pair.current.version_id, keyRef.current)
      keyRef.current = null
      navigate(`/trips/${tripId}?version=${pair.candidate.version_id}`)
    } catch (e) {
      if (e instanceof ApiError) { keyRef.current = null; setError(MESSAGES[e.code ?? ''] ?? e.message) }
      else setError('Could not reach SmartTrip. Try again; your click will not be applied twice.')
    } finally { setBusy(null) }
  }

  async function keep() {
    if (!pair) return
    setBusy('keep'); setError('')
    try {
      await rejectVersion(tripId, pair.candidate.version_id)
      navigate(`/trips/${tripId}?version=${pair.current.version_id}`)
    } catch (e) { setError(e instanceof Error ? e.message : 'Could not reach SmartTrip.') }
    finally { setBusy(null) }
  }

  usePageTitle(pair || notice ? 'Compare versions' : null)

  if (error && !pair) return <p role="alert">{error}</p>
  if (notice) return <section className="trip-results st-card p-6">
    <h1>Compare versions</h1>
    <p className="mt-2">{notice}</p>
    <Link to={`/trips/${tripId}`} className="mt-3 inline-block font-semibold">Back to the trip</Link>
  </section>
  if (!pair) return <p>Loading versions…</p>

  const { current, candidate } = pair
  const before = current.validation.budget
  const after = candidate.validation.budget
  const currency = after?.base_currency ?? before?.base_currency ?? 'CNY'
  const categories = Object.keys(CATEGORY_LABEL).filter(c =>
    before?.category_totals[c] !== undefined || after?.category_totals[c] !== undefined)
  const hotelBefore = lodging(current)
  const hotelAfter = lodging(candidate)
  const lockedBefore = current.items.filter(i => i.locked)
  const lockedAfter = candidate.items.filter(i => i.locked)
  const meetingsUnchanged = lockedBefore.length === lockedAfter.length && lockedBefore.every(b =>
    lockedAfter.some(a => a.item_id === b.item_id && a.start_utc === b.start_utc && a.end_utc === b.end_utc))
  const canAccept = candidate.state === 'Candidate' && candidate.validation.status === 'Valid against evidence'
  const money = (v: string | null | undefined) => v == null ? 'Unknown' : formatAmount(v, currency)

  return <section className="trip-results">
    <Link className="result-back" to={`/trips/${tripId}?version=${candidate.base_version_id ?? current.version_id}`}>
      <ArrowLeft size={16} aria-hidden="true" /> Back to previous plan
    </Link>
    <header className="result-heading">
      <div>
        <h1>Compare versions</h1>
        <p className="mt-2 text-sm font-semibold text-[var(--muted)]">Accepted version {current.version_num} and candidate version {candidate.version_num}</p>
      </div>
      <ValidationBanner status={candidate.validation.status} reasons={candidate.validation.reasons} />
    </header>

    <div className="st-card result-panel">
      <table className="version-table">
        <caption className="mb-3 text-left text-lg font-extrabold">What changes</caption>
        <thead>
          <tr>
            <th scope="col">Item</th>
            <th scope="col">Version {current.version_num} (accepted)</th>
            <th scope="col">Version {candidate.version_num} (candidate)</th>
            <th scope="col">Change</th>
          </tr>
        </thead>
        <tbody>
          <Row label="Hotel option" before={hotelBefore.id} after={hotelAfter.id}
            change={hotelBefore.id === hotelAfter.id ? <span className="text-[var(--muted)]">No change</span> : 'Different hotel'} />
          <Row label="Commute to office" before={hotelBefore.commute === null ? '—' : `${hotelBefore.commute} min`}
            after={hotelAfter.commute === null ? '—' : `${hotelAfter.commute} min`}
            change={hotelBefore.commute === null || hotelAfter.commute === null ? '—'
              : hotelAfter.commute === hotelBefore.commute ? <span className="text-[var(--muted)]">No change</span>
              : `${hotelAfter.commute > hotelBefore.commute ? '+' : '−'}${Math.abs(hotelAfter.commute - hotelBefore.commute)} min`} />
          {categories.map(c => <Row key={c} label={CATEGORY_LABEL[c]}
            before={money(before?.category_totals[c])} after={money(after?.category_totals[c])}
            change={<Change before={before?.category_totals[c] ?? null} after={after?.category_totals[c] ?? null} currency={currency} />} />)}
          <Row strong label="Total" before={money(before?.grand_total)} after={money(after?.grand_total)}
            change={<Change before={before?.grand_total ?? null} after={after?.grand_total ?? null} currency={currency} />} />
          <Row label="Remaining budget" before={money(before?.headroom)} after={money(after?.headroom)}
            change={<Change before={before?.headroom ?? null} after={after?.headroom ?? null} currency={currency} headroom />} />
        </tbody>
      </table>
    </div>

    {(lockedBefore.length > 0 || lockedAfter.length > 0) && <section className="st-card result-panel">
      <h2><LockKeyhole size={18} aria-hidden="true" /> Fixed events</h2>
      <p className={`mt-1 font-semibold ${meetingsUnchanged ? 'text-[var(--blue)]' : 'text-[#8f2632]'}`}>
        {meetingsUnchanged ? 'Unchanged in the new version.' : 'Changed in the new version. Check the times below.'}
      </p>
      <ul className="mt-2 grid gap-1">
        {lockedAfter.map(item => <li key={item.item_id}>
          {formatDay(localDate(item.start_utc, item.tz))}, {formatTime(item.start_utc, item.tz)}–{formatTime(item.end_utc, item.tz)} · {item.title}
          <span className="result-tag is-locked ml-2">LOCKED</span>
        </li>)}
      </ul>
    </section>}

    <section aria-labelledby="compare-decision" className="st-card result-panel grid gap-3">
      <h2 id="compare-decision" className="text-lg font-bold">Your decision</h2>
      {!canAccept && candidate.state === 'Candidate' && <p className="text-[#5c4300]">
        Version {candidate.version_num} can&apos;t be accepted: it is <strong>{candidate.validation.status}</strong>.
      </p>}
      {candidate.state !== 'Candidate' && <p>Version {candidate.version_num} is already {candidate.state.toLowerCase()}.</p>}
      {candidate.state === 'Candidate' && <div className="flex flex-wrap gap-3">
        {canAccept && <button type="button" onClick={accept} disabled={busy !== null}
          className="result-action primary">
          <Check size={17} aria-hidden="true" />
          {busy === 'accept' ? 'Accepting…' : `Accept version ${candidate.version_num}`}
        </button>}
        <button type="button" onClick={keep} disabled={busy !== null}
          className="result-action">
          {busy === 'keep' ? 'Keeping…' : `Keep version ${current.version_num}`}
        </button>
      </div>}
      {error && <p role="alert" className="font-medium text-[#8f2632]">{error}</p>}
    </section>
  </section>
}
