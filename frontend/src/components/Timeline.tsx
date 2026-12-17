import type { CheckScheduleResponse, VersionItem } from '../types/smarttrip'
import { formatDay, formatTime, localDate } from '../lib/format'

type RuleResult = CheckScheduleResponse['rule_results'][number]

export default function Timeline({ items, ruleResults, onOpenEvidence }: {
  items: VersionItem[]; ruleResults: RuleResult[]; onOpenEvidence: (sourceId: string) => void
}) {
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

  const multipleZones = new Set(items.map(item => item.tz)).size > 1
  if (items.length === 0) {
    return <section className="rounded-xl border border-[#cddad5] bg-white p-5">
      <h2 className="text-lg font-bold">Timeline</h2>
      <p className="mt-2 italic text-[#4e615b]">No items in this version.</p>
    </section>
  }

  return <section className="rounded-xl border border-[#cddad5] bg-white p-5">
    <h2 className="text-lg font-bold">Timeline</h2>
    {[...days].map(([day, dayItems]) => <div key={day} className="mt-4">
      <h3 className="font-semibold text-[#07564c]">{formatDay(day)}</h3>
      <ol className="mt-2 grid gap-2">
        {dayItems.map(item => {
          const itemProblems = problems.get(item.item_id) ?? []
          const failed = itemProblems.some(r => r.status === 'fail')
          const frame = failed ? 'border-2 border-[#8f2632] bg-[#fdf1f2]'
            : itemProblems.length > 0 ? 'border-2 border-[#b58100] bg-[#fff8e1]'
            : 'border border-[#cddad5]'
          const start = formatTime(item.start_utc, item.tz)
          const end = formatTime(item.end_utc, item.tz)
          return <li key={item.item_id} className={`grid gap-1 rounded-lg p-3 sm:grid-cols-[7rem_1fr] ${frame}`}>
            <span className="font-semibold tabular-nums">
              {item.start_utc === item.end_utc ? start : `${start}–${end}`}
            </span>
            <div className="grid gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <span>{item.title}{multipleZones ? ' · ' + item.tz : ''}</span>
                {item.locked && <span className="rounded bg-[#e3ece9] px-2 py-0.5 text-xs font-bold">LOCKED</span>}
                {item.evidence_ids.map(id => <button key={id} type="button" onClick={() => onOpenEvidence(id)}
                  title={id} aria-label={`View source ${id}`}
                  className="max-w-[12rem] truncate rounded border border-[#71837e] px-1.5 text-xs underline-offset-2 hover:underline">{id}</button>)}
              </div>
              {itemProblems.map(rule => <p key={rule.rule_id} className={failed ? 'text-[#8f2632]' : 'text-[#5c4300]'}>
                <span className="font-semibold">{rule.rule_id}:</span> {rule.message ?? (rule.status === 'fail' ? 'Rule failed.' : 'Could not be verified.')}
              </p>)}
            </div>
          </li>
        })}
      </ol>
    </div>)}
    <p className="mt-4 text-sm text-[#4e615b]">{multipleZones ? 'Times shown in each airport’s local time.' : 'Times shown in local time (' + sorted[0].tz + ').'}</p>
  </section>
}