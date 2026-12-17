import type { CheckScheduleResponse, Source, VersionItem } from '../types/smarttrip'
import { formatDay, formatTime, localDate } from '../lib/format'

type RuleResult = CheckScheduleResponse['rule_results'][number]

function friendlySourceLabel(sourceId: string, source?: Source): string {
  if (sourceId.length <= 18 && !sourceId.includes('|')) return sourceId
  if (source?.category === 'transport') return `Flight · ${source.mode}`
  if (source?.category === 'lodging') return `Hotel · ${source.mode}`
  if (source?.category === 'route') {
    const mode = source.payload?.transit_mode
    if (mode === 'subway') return `Subway route · ${source.mode}`
    if (mode === 'walking') return `Walk route · ${source.mode}`
    return `Route · ${source.mode}`
  }
  if (source?.category === 'fx') return `FX · ${source.mode}`
  return `${sourceId.slice(0, 14)}…`
}

function typeVisual(item: VersionItem): { icon: string; dot: string; badgeText?: string; badgeClass?: string } {
  if (item.item_type === 'flight' || item.item_id === 'arrival' || item.item_id === 'return_flight') {
    return { icon: '✈️', dot: 'bg-[#086053] text-white' }
  }
  if (item.item_type === 'lodging' || item.item_id === 'hotel_checkin' || item.item_id === 'hotel_checkout') {
    return { icon: '🏨', dot: 'bg-[#1d6b87] text-white' }
  }
  if (item.locked || item.item_type === 'fixed_event') {
    return { icon: '📌', dot: 'bg-[#07564c] text-white' }
  }
  if (item.item_type === 'photo_spot') {
    return {
      icon: '📸',
      dot: 'bg-[#6b46c1] text-white',
      badgeText: 'Photo Spot · AI Suggested',
      badgeClass: 'bg-[#f3ecff] text-[#4c2889] border border-[#d6c2fa]',
    }
  }
  if (item.item_type === 'activity') {
    return {
      icon: '🗺️',
      dot: 'bg-[#0f766e] text-white',
      badgeText: item.source_badge === 'AI_SUGGESTED' ? 'AI Suggested' : 'Suggested walk',
      badgeClass: 'bg-[#e6f6f2] text-[#0b5c54] border border-[#b5e4d8]',
    }
  }
  if (item.item_type === 'transit') {
    return {
      icon: '🚇',
      dot: 'bg-[#334155] text-white',
      badgeText: 'Estimated Transit',
      badgeClass: 'bg-[#eef2f6] text-[#334155] border border-[#cbd5e1]',
    }
  }
  return { icon: '•', dot: 'bg-[#71837e] text-white' }
}

export default function Timeline({
  items,
  startDate,
  endDate,
  ruleResults,
  evidence = [],
  onOpenEvidence,
}: {
  items: VersionItem[]
  startDate?: string
  endDate?: string
  ruleResults: RuleResult[]
  evidence?: Source[]
  onOpenEvidence: (sourceId: string) => void
}) {
  const sourceById = new Map(evidence.map(s => [s.source_id, s]))

  // 1. Which items does a failed (or unverifiable) rule point at?
  const problems = new Map<string, RuleResult[]>()
  for (const rule of ruleResults) {
    if (rule.status === 'pass') continue
    for (const id of rule.affected_item_ids) problems.set(id, [...(problems.get(id) ?? []), rule])
  }

  // 2. Sort by start time, then group by LOCAL date (not the UTC date)
  const sorted = [...items].sort((a, b) => a.start_utc.localeCompare(b.start_utc))
  const days = new Map<string, VersionItem[]>()
  for (const item of sorted) {
    const day = localDate(item.start_utc, item.tz)
    days.set(day, [...(days.get(day) ?? []), item])
  }

  // Include calendar days without items. Iterate date labels in UTC to avoid DST shifts.
  const first = startDate ?? days.keys().next().value
  const last = endDate ?? [...days.keys()][days.size - 1]
  if (first && last) {
    const cursor = new Date(first + 'T00:00:00Z')
    for (let n = 0; n < 7 && cursor.getTime() <= Date.parse(last + 'T00:00:00Z'); n++) {
      const label = cursor.toISOString().slice(0, 10)
      if (!days.has(label)) days.set(label, [])
      cursor.setUTCDate(cursor.getUTCDate() + 1)
    }
  }
  const multipleZones = new Set(items.map(item => item.tz)).size > 1
  if (items.length === 0) {
    return <section className="st-card p-6">
      <h2 className="text-lg font-bold">Timeline</h2>
      <p className="mt-2 italic text-[#4a5e5a]">No items in this version.</p>
    </section>
  }

  return <section className="st-card p-6">
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#e4ece9] pb-3">
      <h2 className="text-lg font-bold text-[#112426]">Timeline</h2>
      <span className="rounded-full bg-[#eef5f2] px-2.5 py-0.5 text-xs font-semibold text-[#07564c]">
        {multipleZones ? 'Local times' : 'Local time · ' + sorted[0].tz}
      </span>
    </div>

    {[...days].sort(([a], [b]) => a.localeCompare(b)).map(([day, dayItems], dayIdx) => (
      <div key={day} className="mt-5 first:mt-4">
        <div className="mb-3 flex items-center gap-2.5">
          <span className="inline-flex h-6 items-center rounded-full bg-[#086053] px-2.5 text-xs font-bold text-white">
            Day {dayIdx + 1}
          </span>
          <h3 className="text-base font-bold text-[#0f3834]">{formatDay(day)}</h3>
        </div>

        {dayItems.length === 0 && <p className="ml-3 border-l-2 border-[#d4e2dd] py-2 pl-5 text-sm text-[#4a5e5a]">
          {sorted[0].item_id === 'arrival' && day < localDate(sorted[0].start_utc, sorted[0].tz)
            ? 'Outbound travel · Arrival is scheduled for a later day.'
            : 'No activities scheduled for this day.'}
        </p>}
        <ol className="relative ml-3 grid gap-3 border-l-2 border-[#d4e2dd] pl-5">
          {dayItems.map(item => {
            const itemProblems = problems.get(item.item_id) ?? []
            const failed = itemProblems.some(r => r.status === 'fail')
            const visual = typeVisual(item)
            const start = formatTime(item.start_utc, item.tz)
            const end = formatTime(item.end_utc, item.tz)
            const isTransit = item.item_type === 'transit'
            const td = item.transit_details

            const frame = failed
              ? 'border-2 border-[#8f2632] bg-[#fdf1f2]'
              : itemProblems.length > 0
                ? 'border-2 border-[#b58100] bg-[#fff8e1]'
                : isTransit
                  ? 'border border-dashed border-[#94a8a3] bg-[#f5f9f8]'
                  : item.item_type === 'photo_spot'
                    ? 'border border-[#d9ccf7] bg-[#fcfaff]'
                    : item.locked
                      ? 'border border-[#8cbcb3] bg-[#f3faf7]'
                      : 'border border-[#d8e4e0] bg-white'

            return (
              <li key={item.item_id} className={`relative rounded-xl p-3.5 transition-shadow hover:shadow-sm ${frame}`}>
                {/* Rail node */}
                <span
                  aria-hidden="true"
                  className={`absolute -left-[1.95rem] top-3.5 flex size-6 items-center justify-center rounded-full text-xs shadow-xs ring-2 ring-white ${visual.dot}`}
                >
                  {visual.icon}
                </span>

                <div className="grid gap-1.5 sm:grid-cols-[6.75rem_1fr]">
                  <div className="flex flex-col">
                    <span className="font-bold tabular-nums text-[#112426]">
                      {item.start_utc === item.end_utc ? start : `${start}–${end}`}
                    </span>
                    {isTransit && td?.duration_min && (
                      <span className="text-xs font-medium text-[#4a5e5a]">~{td.duration_min} min</span>
                    )}
                  </div>

                  <div className="grid gap-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`font-semibold ${isTransit ? 'text-sm text-[#1e3536]' : 'text-[#112426]'}`}>
                        {item.title}{multipleZones ? ' · ' + item.tz : ''}
                      </span>
                      {item.locked && (
                        <span className="rounded-md bg-[#086053] px-2 py-0.5 text-[11px] font-bold tracking-wide text-white">
                          LOCKED
                        </span>
                      )}
                      {visual.badgeText && (
                        <span className={`rounded-md px-2 py-0.5 text-[11px] font-semibold ${visual.badgeClass}`}>
                          {visual.badgeText}
                        </span>
                      )}
                      {item.evidence_ids.map(id => (
                        <button
                          key={id}
                          type="button"
                          onClick={() => onOpenEvidence(id)}
                          title={id}
                          aria-label={`View source ${id}`}
                          className="max-w-[14rem] truncate rounded-md border border-[#9ab0aa] bg-white px-2 py-0.5 text-xs font-medium text-[#07564c] hover:border-[#086053] hover:bg-[#eef6f3]"
                        >
                          {friendlySourceLabel(id, sourceById.get(id))}
                        </button>
                      ))}
                    </div>

                    {/* Location line for activities & photo spots */}
                    {item.location && (item.item_type === 'activity' || item.item_type === 'photo_spot') && (
                      <p className="text-xs font-medium text-[#3b5753]">📍 {item.location}</p>
                    )}

                    {/* Structured Subway / Transit Guide (Case B) */}
                    {isTransit && td && (
                      <div className="mt-0.5 grid gap-1.5 rounded-lg border border-[#d6e2df] bg-white/90 p-2.5 text-xs text-[#233b3d]">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[#07564c]">
                            Leave {td.departure_local} → ETA {td.arrival_local}
                          </span>
                          {td.lines && td.lines.length > 0 && (
                            <span className="inline-flex flex-wrap gap-1">
                              {td.lines.map(line => (
                                <span
                                  key={line}
                                  className="rounded bg-[#0f4c5c] px-1.5 py-0.5 font-bold text-white"
                                >
                                  {line}
                                </span>
                              ))}
                            </span>
                          )}
                          {td.boarding_station && td.alighting_station && (
                            <span className="font-medium text-[#334e50]">
                              {td.boarding_station} → {td.alighting_station}
                            </span>
                          )}
                          {td.transfers !== null && td.transfers !== undefined && (
                            <span className="rounded bg-[#edf3f1] px-1.5 py-0.5 text-[#3b5250]">
                              {td.transfers === 0 ? 'Direct' : `${td.transfers} transfer${td.transfers > 1 ? 's' : ''}`}
                            </span>
                          )}
                          {td.walk_min ? (
                            <span className="text-[#4a5e5a]">🚶 ~{td.walk_min} min walk</span>
                          ) : null}
                        </div>
                        {td.steps && td.steps.length > 0 && (
                          <ol className="list-decimal space-y-0.5 pl-4 text-[#3b5152]">
                            {td.steps.map((step, sIdx) => (
                              <li key={sIdx}>{step}</li>
                            ))}
                          </ol>
                        )}
                      </div>
                    )}

                    {/* Notes / Recommendation rationale */}
                    {item.notes && !(isTransit && td?.steps && td.steps.length > 0) && (
                      <p className="text-xs leading-relaxed text-[#465c59]">{item.notes}</p>
                    )}

                    {/* Validation rule issues */}
                    {itemProblems.map(rule => (
                      <p key={rule.rule_id} className={`text-sm ${failed ? 'text-[#8f2632]' : 'text-[#5c4300]'}`}>
                        <span className="font-semibold">{rule.rule_id}:</span>{' '}
                        {rule.message ?? (rule.status === 'fail' ? 'Rule failed.' : 'Could not be verified.')}
                      </p>
                    ))}
                  </div>
                </div>
              </li>
            )
          })}
        </ol>
      </div>
    ))}
    <p className="mt-5 text-xs text-[#4a5e5a]">
      {multipleZones ? 'Times shown in each location’s local time.' : 'Times shown in local time (' + sorted[0].tz + ').'} Activities and estimated transfers are suggestions. Check opening hours and travel times. Extra costs are excluded from the budget.
    </p>
  </section>
}
