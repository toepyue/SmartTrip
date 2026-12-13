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
  const bad = run.status === 'Failed' || run.status === 'Canceled'

  return <section aria-labelledby="run-heading" className="grid gap-3 rounded-xl border border-[#cddad5] bg-white p-5">
    <h2 id="run-heading" className="text-lg font-bold">Planning</h2>

    <ol className="grid grid-cols-3 gap-2" aria-label="Progress">
      {STEPS.map((label, i) => <li key={label} aria-current={i === step ? 'step' : undefined}
        className={`rounded-md px-2 py-1 text-center text-sm font-semibold ${
          i <= step ? (bad && i === 2 ? 'bg-[#8f2632] text-white' : 'bg-[#086053] text-white') : 'bg-[#e3ece9] text-[#4e615b]'}`}>
        {i === 2 && !active ? run.status : label}
      </li>)}
    </ol>

    <p role="status" aria-live="polite" className={bad ? 'font-semibold text-[#8f2632]' : 'font-semibold'}>
      {MESSAGE[run.status]}
    </p>
    {run.failure_reason && <p className="text-[#8f2632]">{run.failure_reason}</p>}

    <p className="text-sm text-[#4e615b]">
      Planner: {run.planner_mode} · External calls: {run.external_calls_count} · Model calls: {run.model_calls_count} · Cost: USD {run.estimated_cost_usd}
    </p>

    {active && <div>
      <button type="button" onClick={onStop} disabled={stopping}
        className="rounded-md border border-[#8f2632] px-4 py-2 font-semibold text-[#8f2632] disabled:opacity-60">
        {stopping ? 'Stopping…' : 'Stop planning'}
      </button>
    </div>}
  </section>
}