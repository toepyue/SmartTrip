import { ArrowLeft, CalendarDays, FileSearch, RotateCw, SlidersHorizontal, Sparkles } from 'lucide-react'
import { formatDay } from '../lib/format'
import './results.css'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'
import { getVersion, listVersions, MOCK_CASES, replanRun, stopRun, waitForRun } from '../api/runs'
import type { MockCase } from '../api/runs'
import { api } from '../api/client'
import { getVersionInput, USE_MOCK } from '../api/trips'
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

const QUICK_PREFS = ['direct flight', 'morning flight', 'shorter commute', 'lower hotel tier', '2 photo spots', 'subway from hotel']

function flightQuoteLabel(evidence: Version['evidence']): string {
  const fares = evidence.filter(s => s.category === 'transport')
  const providers = fares.map(s => s.payload.provider).filter((p): p is string => typeof p === 'string' && !!p)
  const label = fares.some(s => s.payload.round_trip === true) ? 'Round-trip fare'
    : fares.length === 2 ? 'Two one-way fares' : 'Flight quote'
  return providers.length ? label + ' from ' + [...new Set(providers)].join(' and ') : label
}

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
  const [tripTitle, setTripTitle] = useState('')
  useEffect(() => {
    if (!id || USE_MOCK) return
    const controller = new AbortController()
    setTripTitle('')
    api<{ title: string }>('/api/v1/trips/' + encodeURIComponent(id), { signal: controller.signal })
      .then(trip => { if (!controller.signal.aborted) setTripTitle(trip.title) })
      .catch(() => { /* A name is optional. Keep the itinerary accessible if it cannot be fetched. */ })
    return () => controller.abort()
  }, [id])
  const versionId = versionParam ?? (USE_MOCK ? MOCK_VERSION_IDS[mockCase] : null)
  const [version, setVersion] = useState<Version | null>(null)
  // Some versions contain only timed items. Use that version's confirmed dates
  // for empty days, without mixing in edits from a later planning form.
  const [range, setRange] = useState<Pick<Version, 'version_id' | 'start_date' | 'end_date'> | null>(null)
  const startDate = version?.start_date ?? (range?.version_id === versionId ? range?.start_date : undefined)
  const endDate = version?.end_date ?? (range?.version_id === versionId ? range?.end_date : undefined)
  useEffect(() => {
    if (!id || !versionId || version?.version_id !== versionId || USE_MOCK
      || version.validation.ai_assisted !== undefined || (startDate && endDate)) return
    const controller = new AbortController()
    getVersionInput(id, versionId, controller.signal)
      .then(({ start_date, end_date }) => {
        if (!controller.signal.aborted) setRange({ version_id: versionId, start_date, end_date })
      })
      .catch(() => { /* Older plans can still display the dates of their timed items. */ })
    return () => controller.abort()
  }, [id, versionId, version?.version_id, version?.validation.ai_assisted, startDate, endDate])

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

  return <section className="trip-results">
    {USE_MOCK && <div className="flex flex-wrap items-center gap-2">
      <span className="rounded bg-[#fff1c2] px-2 py-0.5 text-sm font-bold text-[#5c4300]">MOCK</span>
      {MOCK_CASES.map(c =>
        <button key={c.id} type="button" className="preference-chip"
          aria-pressed={activeCase === c.id}
          onClick={() => { setMockCase(c.id); setSearchParams({}) }}>
          {c.label}
        </button>
      )}
    </div>}

    {error && <p role="alert">{error}</p>}
    {noVersions && <section className="st-card result-panel">
      <h1>No itinerary yet</h1>
      <p className="mt-2">This trip has not been planned yet.</p>
      <Link to="/trips/new" className="mt-3 inline-block font-semibold">Plan a trip</Link>
    </section>}
    {!version && !error && !noVersions && <p role="status">Loading itinerary…</p>}

    {version && <>
      <Link className="result-back" to={version.base_version_id
        ? `/trips/${version.trip_id}?version=${encodeURIComponent(version.base_version_id)}`
        : location.state?.previousPlan || '/'}>
        <ArrowLeft size={16} aria-hidden="true" />
        {version.base_version_id ? 'Back to previous plan' : location.state?.previousPlan ? 'Back to original plan' : 'My trips'}
      </Link>
      <header className="result-heading">
        <div>
          <div className="flex flex-wrap items-center gap-3">
            <h1>{tripTitle || 'Trip itinerary'}</h1>
            <span className={`result-tag ${version.state === 'Rejected' ? 'is-negative' : version.state === 'Candidate' ? 'is-locked' : ''}`}>
              Version {version.version_num} · {version.state}
            </span>
          </div>
          {startDate && endDate && <p className="mt-2 flex items-center gap-2 text-sm font-semibold text-[var(--muted)]">
            <CalendarDays size={16} aria-hidden="true" className="shrink-0" />
            {formatDay(startDate)}{startDate !== endDate && ` – ${formatDay(endDate)}`}
          </p>}
        </div>
        <ValidationBanner
          status={version.validation.status}
          reasons={version.validation.reasons}
          onAskAgent={() => openProactiveAgent({
            tripId: version.trip_id,
            versionId: version.version_id,
            mode: 'resolve_conflict',
          })}
        />
      </header>

      {version.validation.ai_assisted !== undefined && <p className="text-sm text-[var(--muted)]">
        {flightQuoteLabel(version.evidence)} · {version.validation.ai_assisted ? 'Selected with DeepSeek' : 'Lowest available total'}
      </p>}
      {(version.validation.day_ideas?.length ?? 0) > 0 && <section className="st-card result-panel">
        <h2><Sparkles size={20} aria-hidden="true" /> Suggested activities · DeepSeek</h2>
        <ul className="mt-3 grid gap-2">{version.validation.day_ideas?.map(idea => <li key={idea.day}>{idea.day} · {idea.activity}</li>)}</ul>
      </section>}
      <div className="itinerary-layout">
        <Timeline
          items={version.items}
          startDate={startDate}
          endDate={endDate}
          ruleResults={version.validation.schedule?.rule_results ?? []}
          evidence={version.evidence}
          onOpenEvidence={setOpenSource}
        />
        <div className="itinerary-side grid min-w-0 gap-5">
          <BudgetSummary budget={version.validation.budget} />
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
        </div>

        {version.validation.ai_assisted === undefined && <section aria-labelledby="replan-heading" className="st-card result-panel grid gap-3">
          <h2 id="replan-heading"><SlidersHorizontal size={19} aria-hidden="true" /> Adjust preferences &amp; replan</h2>
          <p className="text-sm text-[var(--muted)]">
            Create an alternative to version {version.version_num}. Your accepted plan stays unchanged.
          </p>
          <div className="flex flex-wrap gap-2">
            {QUICK_PREFS.map(pref => {
              const active = replanInput.toLowerCase().includes(pref.toLowerCase())
              return <button key={pref} type="button" aria-pressed={active} disabled={replanning}
                onClick={() => toggleQuickPref(pref)}
                className="preference-chip">
                {pref}
              </button>
            })}
          </div>
          <div className="flex flex-wrap gap-3">
            <label htmlFor="replan-prefs" className="sr-only">Preferences for replanning</label>
            <input id="replan-prefs" type="text" value={replanInput} disabled={replanning}
              onChange={e => updatePreferences(e.target.value)}
              placeholder="e.g. direct flight, 2 photo spots, subway from hotel"
              className="preference-input" />
            <button type="button" onClick={startReplan} disabled={replanning}
              className="result-action primary">
              <RotateCw size={16} aria-hidden="true" />
              {replanning ? 'Replanning…' : 'Replan'}
            </button>
          </div>
          {replanError && <p role="alert" className="font-medium text-[#8f2632]">{replanError}</p>}
          {replanRunState && <RunProgressBar run={replanRunState} onStop={stopReplan} stopping={stopping} />}
        </section>}
      </div>

      <ExportLinks version={version} />

      {version.validation.assumptions.length > 0 && <div className="st-card result-panel text-sm text-[var(--muted)]">
        <h2>Assumptions &amp; notes</h2>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {version.validation.assumptions.map((a, i) => (
            <li key={i} className={a.toLowerCase().startsWith('preference not met') ? 'font-medium text-[#7c4d00]' : ''}>
              {a}
            </li>
          ))}
        </ul>
      </div>}

      {version.evidence.length > 0 && <section className="st-card result-panel">
        <h2><FileSearch size={19} aria-hidden="true" /> Sources</h2>
        <ul className="mt-3 flex flex-wrap gap-2">
          {version.evidence.map(src => <li key={src.source_id} className="max-w-full">
            <button type="button" onClick={() => setOpenSource(src.source_id)} title={src.source_id}
              className="result-source">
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
