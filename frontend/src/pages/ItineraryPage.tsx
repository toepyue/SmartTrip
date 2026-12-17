import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { getVersion, listVersions, MOCK_CASES, replanRun, stopRun, waitForRun } from '../api/runs'
import type { MockCase } from '../api/runs'
import { USE_MOCK } from '../api/trips'
import type { Run, Version, VersionList } from '../types/smarttrip'
import ValidationBanner from '../components/ValidationBanner'
import BudgetSummary from '../components/BudgetSummary'
import Timeline from '../components/Timeline'
import EvidenceDrawer from '../components/EvidenceDrawer'
import VersionActions from '../components/VersionActions'
import ExportLinks from '../components/ExportLinks'
import RunProgressBar from '../components/RunProgressBar'
import { openProactiveAgent } from '../lib/agentBridge'
import { draftKey, loadPreferences, savePreferences, loadForm, saveForm, restoreVersion } from '../lib/tripDrafts'
import { usePageTitle } from '../lib/usePageTitle'

// version_id of each mock case (from tokyoCases.json)
const MOCK_VERSION_IDS: Record<MockCase, string> = {
  baseline: '00000000-0000-4000-8000-000000000040',
  transfer_conflict: '00000000-0000-4000-8000-000000000041',
  missing_fx: '00000000-0000-4000-8000-000000000042',
}

const caseButton = 'rounded-lg border border-[#086053] px-3 py-1.5 font-semibold text-[#07564c] aria-pressed:bg-[#086053] aria-pressed:text-white'
const QUICK_PREFS = ['direct flight', 'morning flight', 'shorter commute', 'lower hotel tier', '2 photo spots', 'subway from hotel']

function sourceChipLabel(src: Version['evidence'][number]): string {
  if (src.source_id.length <= 22 && !src.source_id.includes('|')) {
    return `${src.source_id} · ${src.mode}`
  }
  const cat = { transport: 'Flight', lodging: 'Hotel', route: 'Route', fx: 'FX', weather: 'Weather', calendar: 'Calendar' }[src.category] ?? src.category
  return `${cat} (${src.source_id.slice(0, 10)}…) · ${src.mode}`
}

export default function ItineraryPage({ accountId }: { accountId: string }) {
  const location = useLocation()
  const { id } = useParams()
  const [searchParams, setSearchParams] = useSearchParams()
  const versionParam = searchParams.get('version')
  const savedParam = searchParams.get('saved')
  const [mockCase, setMockCase] = useState<MockCase>('baseline')
  const [version, setVersion] = useState<Version | null>(null)
  const [error, setError] = useState('')
  const [openSource, setOpenSource] = useState<string | null>(null)
  const [list, setList] = useState<VersionList | null>(null)
  const [noVersions, setNoVersions] = useState(false)
  const [replanInput, setReplanInput] = useState('')
  const [replanRunState, setReplanRunState] = useState<Run | null>(null)
  const [replanError, setReplanError] = useState('')
  const [stopping, setStopping] = useState(false)
  const pollRef = useRef<AbortController | null>(null)
  const promptedConflictRef = useRef<string | null>(null)
  const versionId = versionParam ?? (USE_MOCK ? MOCK_VERSION_IDS[mockCase] : null)
  const storageKey = draftKey(accountId, id ?? '', versionId ?? '')
  useEffect(() => { setReplanInput(loadPreferences(storageKey)) }, [storageKey])
  function updatePreferences(text: string) {
    setReplanInput(text)
    savePreferences(storageKey, text)
  }
  async function rememberReplan(candidateId: string, preferences: string[], signal: AbortSignal) {
    if (!id || signal.aborted) return
    const next = draftKey(accountId, id, candidateId)
    const text = preferences.join(', ')
    savePreferences(next, text)
    savePreferences(next + ':applied', text)
    if (USE_MOCK) {
      const original = loadForm(storageKey)
      if (original) saveForm(next, { ...original, preferences: [original.preferences, text].filter(Boolean).join(', ') })
      return
    }
    try {
      // The new candidate may use a more recent input than the base plan.
      const form = await restoreVersion(next, id, candidateId, signal)
      if (!signal.aborted) saveForm(next, form)
    } catch { /* Plan again retries the read if the snapshot was unavailable. */ }
  }
  const activeCase = (Object.keys(MOCK_VERSION_IDS) as MockCase[]).find(c => MOCK_VERSION_IDS[c] === versionId)
  const replanning = replanRunState?.status === 'Queued' || replanRunState?.status === 'Running'

  useEffect(() => () => pollRef.current?.abort(), [])

  useEffect(() => {
    if (versionId) return
    let ignore = false
    setNoVersions(false)
    listVersions(id ?? '')
      .then(list => {
        if (ignore) return
        const pick = list.current_accepted_version_id ?? list.versions[0]?.version_id
        if (pick) setSearchParams({ version: pick }, { replace: true })
        else setNoVersions(true)
      })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [id, versionId, setSearchParams])

  useEffect(() => {
    if (!versionId) return
    let ignore = false
    setVersion(null)
    setError('')
    getVersion(id ?? '', versionId)
      .then(v => { if (!ignore) setVersion(v) })
      .catch(e => { if (!ignore) setError(e.message) })
    listVersions(id ?? '')
      .then(l => { if (!ignore) setList(l) })
      .catch(e => { if (!ignore) setError(e.message) })
    return () => { ignore = true }
  }, [id, versionId, savedParam])

  // Proactively prompt ONLY when a candidate version has a budget/schedule conflict
  useEffect(() => {
    if (USE_MOCK || !version) return
    if (version.state !== 'Candidate' || version.validation.status === 'Valid against evidence') return
    if (promptedConflictRef.current === version.version_id) return
    promptedConflictRef.current = version.version_id
    openProactiveAgent({
      tripId: version.trip_id,
      versionId: version.version_id,
      mode: 'resolve_conflict',
    })
  }, [version])

  const acceptedId = list?.current_accepted_version_id ?? null
  const compareTarget = !acceptedId || !version ? undefined
    : version.state === 'Candidate' && version.version_id !== acceptedId ? version
    : version.version_id === acceptedId
      ? list?.versions.find(v => v.state === 'Candidate' && v.validation_status === 'Valid against evidence')
      : undefined

  function toggleQuickPref(pref: string) {
    const current = replanInput.split(/[,\n]/).map(s => s.trim()).filter(Boolean)
    const exists = current.some(p => p.toLowerCase() === pref.toLowerCase())
    const next = exists
      ? current.filter(p => p.toLowerCase() !== pref.toLowerCase())
      : [...current, pref]
    updatePreferences(next.join(', '))
  }

  async function startReplan() {
    if (!version || !id) return
    const prefs = replanInput.split(/[,\n]/).map(s => s.trim()).filter(Boolean)
    pollRef.current?.abort()
    const controller = new AbortController()
    pollRef.current = controller
    setReplanError('')
    setStopping(false)
    try {
      const started = await replanRun(version, prefs)
      setReplanRunState(started)
      const finished = await waitForRun(id, started, setReplanRunState, controller.signal)
      if (finished.version_id) {
        await rememberReplan(finished.version_id, prefs, controller.signal)
        if (controller.signal.aborted) return
        setSearchParams({ version: finished.version_id })
        setReplanRunState(null)
      }
    } catch (e) {
      if (e instanceof DOMException && e.name === 'AbortError') return
      setReplanError(e instanceof Error ? e.message : 'Could not start replanning.')
    }
  }

  async function stopReplan() {
    if (!replanRunState || !id) return
    setStopping(true)
    try {
      const stopped = await stopRun(id, replanRunState.run_id)
      pollRef.current?.abort()
      setReplanRunState(stopped)
    } catch (e) {
      setReplanError(e instanceof Error ? e.message : 'Could not stop replanning.')
    } finally {
      setStopping(false)
    }
  }

  usePageTitle(version ? `Version ${version.version_num} · ${version.state}` : noVersions ? 'No itinerary yet' : error ? 'Itinerary' : null)

  return <section className="mx-auto grid max-w-6xl gap-4">
    {USE_MOCK && <div className="flex flex-wrap items-center gap-2">
      <span className="rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]">MOCK</span>
      {MOCK_CASES.map(c =>
        <button key={c.id} type="button" className={caseButton}
          aria-pressed={activeCase === c.id}
          onClick={() => { setMockCase(c.id); setSearchParams({}) }}>
          {c.label}
        </button>
      )}
    </div>}

    {error && <p role="alert">{error}</p>}
    {noVersions && <section className="rounded-xl border border-[#cddad5] bg-white p-5">
      <h1>No itinerary yet</h1>
      <p className="mt-2">This trip has not been planned yet.</p>
      <Link to="/trips/new" className="mt-3 inline-block font-semibold">Plan a trip</Link>
    </section>}
    {!version && !error && !noVersions && <p>Loading itinerary…</p>}

    {version && <>
      {version.base_version_id
        ? <Link className="font-semibold" to={`/trips/${version.trip_id}?version=${encodeURIComponent(version.base_version_id)}`}>← Back to previous plan</Link>
        : location.state?.previousPlan && <Link className="font-semibold" to={location.state.previousPlan}>← Back to original plan</Link>}
      <div className="flex flex-wrap items-center gap-2.5">
        <h1>Version {version.version_num} · {version.state}</h1>
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
          version.state === 'Accepted'
            ? 'bg-[#d6f5e6] text-[#07564c]'
            : version.state === 'Rejected'
              ? 'bg-[#fde7e9] text-[#8f2632]'
              : 'bg-[#e3ece9] text-[#162a2c]'
        }`}>
          {version.state}
        </span>
      </div>

      {version.validation.ai_assisted !== undefined && <p>Live flight quotes from Google Flights via SerpApi · {version.validation.ai_assisted ? 'Selected with DeepSeek' : 'Lowest combined fare'}</p>}
      {(version.validation.day_ideas?.length ?? 0) > 0 && <section className="rounded-xl border border-[#cddad5] bg-white p-5">
        <h2 className="font-bold">Suggested activities · DeepSeek</h2>
        <ul>{version.validation.day_ideas?.map(idea => <li key={idea.day}>{idea.day} · {idea.activity}</li>)}</ul>
      </section>}
      <ValidationBanner
        status={version.validation.status}
        reasons={version.validation.reasons}
        onAskAgent={() => openProactiveAgent({
          tripId: version.trip_id,
          versionId: version.version_id,
          mode: 'resolve_conflict',
        })}
      />
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(19rem,1fr)]">
        <Timeline
          items={version.items}
          startDate={version.start_date}
          endDate={version.end_date}
          ruleResults={version.validation.schedule?.rule_results ?? []}
          evidence={version.evidence}
          onOpenEvidence={setOpenSource}
        />
        <BudgetSummary budget={version.validation.budget} />
      </div>
      <VersionActions onReplanned={rememberReplan} version={version} currentAcceptedId={list?.current_accepted_version_id ?? null}
        compareTo={compareTarget && {
          to: `/trips/${version.trip_id}/compare?candidate=${compareTarget.version_id}`,
          label: compareTarget.version_id === version.version_id
            ? 'Compare with your accepted plan'
            : `Compare with newer candidate (version ${compareTarget.version_num})`,
        }}
        simulateTo={version.state === 'Accepted' && version.validation.ai_assisted === undefined ? `/trips/${version.trip_id}/simulate?version=${version.version_id}` : undefined}
        onChanged={updated => {
          setVersion(updated)
          listVersions(id ?? '').then(setList).catch(() => {})
        }} />

      {version.validation.ai_assisted === undefined && <section aria-labelledby="replan-heading" className="st-card grid gap-3 p-6">
        <h2 id="replan-heading" className="text-lg font-bold text-[#112426]">Adjust preferences &amp; replan</h2>
        <p className="text-sm text-[#4a5e5a]">
          Generate a new candidate version based on version {version.version_num} without changing your accepted plan.
        </p>
        <div className="flex flex-wrap gap-2">
          {QUICK_PREFS.map(pref => {
            const active = replanInput.toLowerCase().includes(pref.toLowerCase())
            return <button key={pref} type="button" aria-pressed={active} disabled={replanning}
              onClick={() => toggleQuickPref(pref)}
              className={`rounded-full border px-3 py-1 text-xs font-semibold transition-colors ${active ? 'border-[#086053] bg-[#086053] text-white' : 'border-[#8ca09a] bg-white text-[#07564c] hover:bg-[#eef6f3]'}`}>
              {pref}
            </button>
          })}
        </div>
        <div className="flex flex-wrap gap-3">
          <label htmlFor="replan-prefs" className="sr-only">Preferences for replanning</label>
          <input id="replan-prefs" type="text" value={replanInput} disabled={replanning}
            onChange={e => updatePreferences(e.target.value)}
            placeholder="e.g. direct flight, 2 photo spots, subway from hotel"
            className="min-w-[16rem] flex-1 rounded-lg border border-[#8ca09a] bg-white px-3 py-2 text-sm" />
          <button type="button" onClick={startReplan} disabled={replanning}
            className="rounded-xl bg-[#086053] px-4 py-2 text-sm font-bold text-white shadow-xs hover:bg-[#0a7464] disabled:opacity-60">
            {replanning ? 'Replanning…' : 'Replan'}
          </button>
        </div>
        {replanError && <p role="alert" className="font-medium text-[#8f2632]">{replanError}</p>}
        {replanRunState && <RunProgressBar run={replanRunState} onStop={stopReplan} stopping={stopping} />}
      </section>}

      <ExportLinks version={version} />

      {version.validation.assumptions.length > 0 && <div className="st-card p-5 text-sm text-[#3d5451]">
        <p className="font-bold text-[#112426]">Assumptions &amp; notes</p>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {version.validation.assumptions.map((a, i) => (
            <li key={i} className={a.toLowerCase().startsWith('preference not met') ? 'font-medium text-[#7c4d00]' : ''}>
              {a}
            </li>
          ))}
        </ul>
      </div>}

      {version.evidence.length > 0 && <section className="st-card p-6">
        <h2 className="text-lg font-bold text-[#112426]">Sources</h2>
        <ul className="mt-3 flex flex-wrap gap-2">
          {version.evidence.map(src => <li key={src.source_id} className="max-w-full">
            <button type="button" onClick={() => setOpenSource(src.source_id)} title={src.source_id}
              className={`max-w-[18rem] truncate rounded-lg border px-2.5 py-1 text-xs font-semibold transition-colors ${src.mode === 'LIVE' ? 'border-[#086053] bg-[#eef8f3] text-[#07564c] hover:bg-[#dff2ea]' : 'border-[#8ca09a] bg-white text-[#2e4442] hover:bg-[#f2f6f5]'}`}>
              {sourceChipLabel(src)}
            </button>
          </li>)}
        </ul>
      </section>}

      <EvidenceDrawer sourceId={openSource} source={version.evidence.find(s => s.source_id === openSource)}
        tz={version.items[0]?.tz ?? 'UTC'} onClose={() => setOpenSource(null)} />
    </>}
  </section>
}