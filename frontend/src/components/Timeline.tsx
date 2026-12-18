import { Clock3, Footprints, Info, LockKeyhole } from 'lucide-react'
import type { CheckScheduleResponse, Source, VersionItem } from '../types/smarttrip'
import { inclusiveDays } from '../lib/time'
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

function typeVisual(item: VersionItem): { icon: string; kind: string; badge?: string } {
  if (item.item_type === 'flight' || item.item_id === 'arrival' || item.item_id === 'return_flight') {
    return { icon: '✈️', kind: 'flight' }
  }
  if (item.item_type === 'lodging' || item.item_id === 'hotel_checkin' || item.item_id === 'hotel_checkout') {
    return { icon: '🏨', kind: 'lodging' }
  }
  if (item.locked || item.item_type === 'fixed_event') return { icon: '📌', kind: 'fixed_event' }
  if (item.item_type === 'photo_spot') return { icon: '📸', kind: 'photo_spot', badge: 'Photo Spot · AI Suggested' }
  if (item.item_type === 'activity') return {
    icon: '🗺️', kind: 'activity', badge: item.source_badge === 'AI_SUGGESTED' ? 'AI Suggested' : 'Suggested walk',
  }
  if (item.item_type === 'transit') return { icon: '🚇', kind: 'transit', badge: 'Estimated Transit' }
  return { icon: '•', kind: 'other' }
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

  // Keep both trip boundaries and every event. Collapse long empty stretches
  // without walking the whole date range or shifting dates across DST.
  if (startDate && !days.has(startDate)) days.set(startDate, [])
  if (endDate && !days.has(endDate)) days.set(endDate, [])
  const calendar: { day: string; until?: string; dayItems: VersionItem[] }[] = []
  const ordered = [...days.keys()].sort()
  const first = ordered[0]
  const dateAt = (n: number) => new Date(Date.parse(first) + n * 86_400_000).toISOString().slice(0, 10)
  for (const day of ordered) {
    const prev = calendar[calendar.length - 1]?.day
    if (prev) {
      const gap = inclusiveDays(prev, day) - 2
      const offset = inclusiveDays(first, prev)
      if (gap > 31) {
        calendar.push({ day: dateAt(offset), until: dateAt(offset + gap - 1), dayItems: [] })
      } else {
        for (let i = 0; i < gap; i++) calendar.push({ day: dateAt(offset + i), dayItems: [] })
      }
    }
    calendar.push({ day, dayItems: days.get(day)! })
  }
  const multipleZones = new Set(items.map(item => item.tz)).size > 1
  if (days.size === 0) {
    return <section className="st-card result-panel">
      <h2>Timeline</h2>
      <p className="mt-2 text-sm text-[var(--muted)]">No items in this version.</p>
    </section>
  }

  return <section className="st-card result-panel trip-timeline">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2>Timeline</h2>
      <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-[var(--muted)]">
        <Clock3 size={15} aria-hidden="true" />
        {multipleZones || !sorted.length ? 'Local times' : 'Local time · ' + sorted[0]?.tz}
      </span>
    </div>

    {calendar.map(({ day, until, dayItems }) => (
      <div key={day} className="itinerary-day">
        <h3 className="flex flex-wrap items-center gap-3 font-bold">
          <span className="day-label">
            {until ? 'Days ' : 'Day '}{inclusiveDays(first, day)}{until && '–' + inclusiveDays(first, until)}
          </span>
          <time dateTime={day}>{formatDay(day)}</time>
          {until && <>– <time dateTime={until}>{formatDay(until)}</time></>}
        </h3>

        {dayItems.length === 0 && <p className="day-empty">
          {until ? 'No activities scheduled for these days.' : sorted[0]?.item_id === 'arrival' && day < localDate(sorted[0].start_utc, sorted[0]?.tz)
            ? 'Outbound travel · Arrival is scheduled for a later day.'
            : 'No activities scheduled for this day.'}
        </p>}
        <ol className="day-stops">
          {dayItems.map(item => {
            const itemProblems = problems.get(item.item_id) ?? []
            const failed = itemProblems.some(r => r.status === 'fail')
            const { icon, kind, badge } = typeVisual(item)
            const start = formatTime(item.start_utc, item.tz)
            const end = formatTime(item.end_utc, item.tz)
            const isTransit = item.item_type === 'transit'
            const td = item.transit_details
            const issue = failed ? 'stop-error' : itemProblems.length > 0 ? 'stop-warning' : ''

            return (
              <li key={item.item_id} data-kind={kind} className={`day-stop ${issue}`}>
                <span aria-hidden="true" className="stop-icon">{icon}</span>
                <div className="stop-body">
                  <div className="stop-time">
                    <span className="font-bold tabular-nums">
                      {item.start_utc === item.end_utc ? start : `${start}–${end}`}
                    </span>
                    {isTransit && !!td?.duration_min && (
                      <span className="text-xs font-medium text-[var(--muted)]">~{td.duration_min} min</span>
                    )}
                  </div>

                  <div className="grid min-w-0 gap-1.5">
                    <div className="stop-heading">
                      <span>{item.title}{multipleZones ? ' · ' + item.tz : ''}</span>
                      {item.locked && <span className="result-tag is-locked">
                        <LockKeyhole size={12} aria-hidden="true" /> LOCKED
                      </span>}
                      {badge && <span className="result-tag">{badge}</span>}
                      {item.evidence_ids.map(id => (
                        <button key={id} type="button" onClick={() => onOpenEvidence(id)} title={id}
                          aria-label={`View source ${id}`} className="result-source">
                          {friendlySourceLabel(id, sourceById.get(id))}
                        </button>
                      ))}
                    </div>
                    {item.location && (item.item_type === 'activity' || item.item_type === 'photo_spot') && (
                      <p className="stop-location"><span aria-hidden="true">📍</span>{item.location}</p>
                    )}

                    {/* Structured Subway / Transit Guide (Case B) */}
                    {isTransit && td && (
                      <div className="mt-0.5 grid gap-1.5 rounded-lg border border-[var(--line)] bg-white/90 p-2.5 text-xs text-[var(--ink)]">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[var(--blue)]">
                            Leave {td.departure_local} → ETA {td.arrival_local}
                          </span>
                          {td.lines && td.lines.length > 0 && (
                            <span className="inline-flex flex-wrap gap-1">
                              {td.lines.map(line => (
                                <span
                                  key={line}
                                  className="rounded bg-[var(--ink)] px-1.5 py-0.5 font-bold text-white"
                                >
                                  {line}
                                </span>
                              ))}
                            </span>
                          )}
                          {td.boarding_station && td.alighting_station && (
                            <span className="font-medium text-[var(--muted)]">
                              {td.boarding_station} → {td.alighting_station}
                            </span>
                          )}
                          {td.transfers !== null && td.transfers !== undefined && (
                            <span className="rounded bg-[var(--wash)] px-1.5 py-0.5 text-[var(--ink)]">
                              {td.transfers === 0 ? 'Direct' : `${td.transfers} transfer${td.transfers > 1 ? 's' : ''}`}
                            </span>
                          )}
                          {td.walk_min ? (
                            <span className="text-[var(--muted)]"><Footprints size={14} aria-hidden="true" className="inline" /> ~{td.walk_min} min walk</span>
                          ) : null}
                        </div>
                        {td.steps && td.steps.length > 0 && (
                          <ol className="list-decimal space-y-0.5 pl-4 text-[var(--muted)]">
                            {td.steps.map((step, sIdx) => (
                              <li key={sIdx}>{step}</li>
                            ))}
                          </ol>
                        )}
                      </div>
                    )}

                    {/* Notes / Recommendation rationale */}
                    {item.notes && !(isTransit && td?.steps && td.steps.length > 0) && (
                      <p className="text-[0.8125rem] leading-relaxed text-[var(--muted)]">{item.notes}</p>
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
    <p className="mt-6 border-t border-[var(--line)] pt-4 text-xs leading-relaxed text-[var(--muted)]">
      <Info size={14} className="mr-1 inline" aria-hidden="true" />
      {multipleZones || !sorted.length ? 'Times shown in each location’s local time.' : 'Times shown in local time (' + sorted[0]?.tz + ').'} Activities and estimated transfers are suggestions. Check opening hours and travel times. Extra costs are excluded from the budget.
    </p>
  </section>
}
