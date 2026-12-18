import { Check, LoaderCircle, PlaneTakeoff, Square, TriangleAlert } from 'lucide-react'
import '../chat.css'
import type { Run, RunStatus } from '../types/smarttrip'

const STEPS = ['Queued', 'Running', 'Done'] as const
const MESSAGE: Record<RunStatus, string> = {
  'Queued': 'Waiting to start planning…',
  'Running': 'Planning your itinerary…',
  'Completed': 'Planning finished.',
  'Needs attention': 'Planning finished, but the plan needs your attention.',
  'Failed': 'Planning failed.',
  'Canceled': 'Planning was stopped. Your inputs are unchanged.',
}

export default function RunProgressBar({ run, onStop, stopping }: {
  run: Run; onStop: () => void; stopping: boolean
}) {
  const active = run.status === 'Queued' || run.status === 'Running'
  const step = run.status === 'Queued' ? 0 : run.status === 'Running' ? 1 : 2
  const stopped = run.status === 'Failed' || run.status === 'Canceled'
  const state = stopped ? 'stopped' : run.status === 'Needs attention' ? 'attention' : 'normal'
  const StatusIcon = active ? PlaneTakeoff : state === 'normal' ? Check : TriangleAlert

  return (
    <section aria-labelledby="run-heading" className="st-card run-progress" data-state={state}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="run-heading" className="flex items-center gap-2 text-lg font-bold">
          <StatusIcon size={21} aria-hidden /> Planning
        </h2>
        {active && <button type="button" onClick={onStop} disabled={stopping}>
          <Square size={12} aria-hidden />{stopping ? 'Stopping…' : 'Stop planning'}
        </button>}
      </div>
      <ol aria-label="Progress">
        {STEPS.map((label, i) => (
          <li key={label} aria-current={i === step ? 'step' : undefined} className={i <= step ? 'reached' : ''}>
            {i === 2 && !active ? run.status : label}
          </li>
        ))}
      </ol>
      <p role="status" aria-live="polite" className="flex items-center gap-2 text-sm font-semibold">
        {active && <LoaderCircle size={18} className="shrink-0 motion-safe:animate-spin" aria-hidden />}
        {MESSAGE[run.status]}
      </p>
      {run.failure_reason && <p className="chat-error">{run.failure_reason}</p>}
      <dl>
        <div><dt>Planner</dt><dd>{run.planner_mode}</dd></div>
        <div><dt>External calls</dt><dd>{run.external_calls_count}</dd></div>
        <div><dt>Model calls</dt><dd>{run.model_calls_count}</dd></div>
        <div><dt>Cost</dt><dd>USD {run.estimated_cost_usd}</dd></div>
      </dl>
    </section>
  )
}
