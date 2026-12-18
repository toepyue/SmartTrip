import { Check, CircleCheck, GitCompare, PencilLine, TrainFront } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ApiError } from '../api/client'
import { acceptVersion, rejectVersion, replanRun, waitForRun } from '../api/runs'
import type { Version } from '../types/smarttrip'

const MESSAGES: Record<string, string> = {
  VERSION_CONFLICT: 'Another version was accepted in the meantime. Reload the page and review again.',
  INPUT_VERSION_CONFLICT: 'Your trip inputs changed after this plan was made. Plan again to get an up-to-date version.',
  EVIDENCE_EXPIRED: 'Some prices or times in this plan have expired. Plan again to refresh them.',
}

export default function VersionActions({ onReplanned, version, currentAcceptedId, onChanged, compareTo, simulateTo }: {
  onReplanned: (id: string, preferences: string[], signal: AbortSignal) => Promise<void>
  version: Version; currentAcceptedId: string | null; onChanged: (version: Version) => void
  compareTo?: { to: string; label: string }; simulateTo?: string
}) {
  const [busy, setBusy] = useState<'accept' | 'reject' | 'replan' | null>(null)
  const [error, setError] = useState('')
  const keyRef = useRef<string | null>(null)

  const navigate = useNavigate()
  const pendingReplan = useRef<AbortController | null>(null)
  useEffect(() => () => pendingReplan.current?.abort(), [version.trip_id, version.version_id])

  async function shorterCommute() {
    if (pendingReplan.current) return
    const controller = new AbortController()
    pendingReplan.current = controller
    setBusy('replan')
    setError('')
    try {
      const run = await replanRun(version, ['shorter commute'])
      const result = await waitForRun(version.trip_id, run, () => {}, controller.signal)
      if (controller.signal.aborted) return
      if (!result.version_id) throw new Error(result.failure_reason || 'No candidate was generated. Please try again.')
      await onReplanned(result.version_id, ['shorter commute'], controller.signal)
      if (controller.signal.aborted) return
      navigate(`/trips/${version.trip_id}/compare?candidate=${encodeURIComponent(result.version_id)}`)
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : 'Could not generate a new version.')
    } finally {
      pendingReplan.current = null
      if (!controller.signal.aborted) setBusy(null)
    }
  }

  const editUrl = `/trips/${encodeURIComponent(version.trip_id)}/plan-again/${encodeURIComponent(version.version_id)}`
  const isCandidate = version.state === 'Candidate'
  const isValid = version.validation.status === 'Valid against evidence'

  async function accept() {
    keyRef.current ??= crypto.randomUUID()
    setBusy('accept'); setError('')
    try {
      onChanged(await acceptVersion(version.trip_id, version.version_id, currentAcceptedId, keyRef.current))
      keyRef.current = null
    } catch (e) {
      if (e instanceof ApiError) {
        keyRef.current = null
        setError(MESSAGES[e.code ?? ''] ?? e.message)
      } else {
        setError('Could not reach SmartTrip. Try again; your click will not be applied twice.')
      }
    } finally { setBusy(null) }
  }

  async function reject() {
    setBusy('reject'); setError('')
    try { onChanged(await rejectVersion(version.trip_id, version.version_id)) }
    catch (e) { setError(e instanceof Error ? e.message : 'Could not reach SmartTrip.') }
    finally { setBusy(null) }
  }

  return <section aria-labelledby="decision-heading" className="st-card result-panel grid gap-3">
    <h2 id="decision-heading">Your decision</h2>
    {version.state === 'Accepted' && <p role="status" className="flex items-center gap-2 text-sm font-semibold text-[var(--blue)]">
      <CircleCheck size={16} aria-hidden="true" /> This is your accepted plan.
    </p>}
    {version.state === 'Rejected' && <p role="status">You rejected this version. Your accepted plan is unchanged.</p>}
    {version.state === 'Historical' && <p role="status">This plan was replaced by a newer accepted version.</p>}
    {isCandidate && !isValid && <p className="text-sm text-[#795000]">
      This plan can’t be accepted until the issues are resolved. You can reject it or <Link to={editUrl} className="font-bold">plan again</Link> with different inputs.
    </p>}

    {isCandidate && isValid && <button type="button" onClick={accept} disabled={busy !== null} className="result-action primary">
      <Check size={18} aria-hidden="true" />
      {busy === 'accept' ? 'Accepting…' : 'Accept this version'}
    </button>}
    {compareTo && <Link to={compareTo.to} className="result-action">
      <GitCompare size={17} aria-hidden="true" /> {compareTo.label}
    </Link>}
    {version.state === 'Accepted' && (compareTo || simulateTo) && <button type="button" onClick={shorterCommute}
      disabled={busy !== null} className="result-action primary">
      <TrainFront size={17} aria-hidden="true" />
      {busy === 'replan' ? 'Finding a shorter commute…' : '缩短通勤 · Shorter commute'}
    </button>}
    <div className="flex flex-wrap gap-2">
      {(!isCandidate || isValid) && <Link className="result-action grow" to={editUrl}>
        <PencilLine size={16} aria-hidden="true" /> Plan again
      </Link>}
      {isCandidate && <button type="button" onClick={reject} disabled={busy !== null} className="result-action danger grow">
        {busy === 'reject' ? 'Rejecting…' : 'Reject'}
      </button>}
    </div>
    {simulateTo && <div className="grid gap-1 border-t border-[var(--line)] pt-3 text-sm">
      <Link to={simulateTo} className="justify-self-start font-bold">Simulate booking</Link>
      <span className="text-xs text-[var(--muted)]">No real booking or payment.</span>
    </div>}
    {error && <p role="alert" className="font-medium text-[#8f2632]">{error}</p>}
  </section>
}
