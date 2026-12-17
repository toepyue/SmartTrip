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

const nextStep = 'rounded-md border border-[#086053] px-4 py-2 font-semibold text-[#07564c] no-underline!'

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

  return <section aria-labelledby="decision-heading" className="grid gap-3 rounded-xl border border-[#cddad5] bg-white p-5">
    <h2 id="decision-heading" className="text-lg font-bold">Your decision</h2>

    {version.state === 'Accepted' && <p role="status" className="font-semibold text-[#07564c]">✓ This is your accepted plan.</p>}
    {version.state === 'Rejected' && <p role="status">You rejected this version. Your accepted plan is unchanged.</p>}
    {version.state === 'Historical' && <p role="status">This plan was replaced by a newer accepted version.</p>}

    {(!isCandidate || isValid) && <Link className={`${nextStep} justify-self-start`} to={editUrl}>
      Plan again
    </Link>}
    {isCandidate && <>
      {!isValid && <p className="text-[#5c4300]">
        This plan can&apos;t be accepted: it is <strong>{version.validation.status}</strong>.
        You can reject it, or <Link to={editUrl} className="font-semibold">plan again</Link> with different inputs.
      </p>}
      <div className="flex flex-wrap gap-3">
        {isValid && <button type="button" onClick={accept} disabled={busy !== null}
          className="rounded-md bg-[#086053] px-4 py-2.5 font-semibold text-white disabled:opacity-60">
          {busy === 'accept' ? 'Accepting…' : 'Accept this version'}
        </button>}
        <button type="button" onClick={reject} disabled={busy !== null}
          className="rounded-md border border-[#8f2632] px-4 py-2 font-semibold text-[#8f2632] disabled:opacity-60">
          {busy === 'reject' ? 'Rejecting…' : 'Reject'}
        </button>
      </div>
    </>}

    {(compareTo || simulateTo) && <div className="flex flex-wrap items-center gap-3">
      {version.state === 'Accepted' && <button type="button" onClick={shorterCommute}
        disabled={busy !== null} className={`${nextStep} disabled:opacity-60`}>
        {busy === 'replan' ? 'Finding a shorter commute…' : '缩短通勤 · Shorter commute'}
      </button>}
      {compareTo && <Link to={compareTo.to} className={nextStep}>{compareTo.label}</Link>}
      {simulateTo && <>
        <Link to={simulateTo} className={nextStep}>Simulate booking</Link>
        <span className="text-sm text-[#4e615b]">No real booking or payment.</span>
      </>}
    </div>}

    {error && <p role="alert" className="font-medium text-[#8f2632]">{error}</p>}
  </section>
}
