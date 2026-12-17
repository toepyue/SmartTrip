import type { OverallStatus } from '../types/smarttrip'

export default function ValidationBanner({
  status,
  reasons,
  onAskAgent,
}: {
  status: OverallStatus
  reasons: string[]
  onAskAgent?: () => void
}) {
  const styles: Record<OverallStatus, { box: string; badge: string; icon: string }> = {
    'Valid against evidence': {
      box: 'border-[#086053] bg-[#edf7f3] text-[#07564c]',
      badge: 'bg-[#086053] text-white',
      icon: '✓',
    },
    'Invalid': {
      box: 'border-[#9e2432] bg-[#fef2f3] text-[#8f2632]',
      badge: 'bg-[#9e2432] text-white',
      icon: '!',
    },
    'Needs attention': {
      box: 'border-[#b58100] bg-[#fff9e6] text-[#5c4300]',
      badge: 'bg-[#b58100] text-white',
      icon: '⚠',
    },
  }
  const s = styles[status]

  return (
    <div role="status" className={`rounded-2xl border-2 p-4 shadow-xs ${s.box}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <span aria-hidden="true" className={`inline-flex size-6 items-center justify-center rounded-full text-xs font-bold ${s.badge}`}>
            {s.icon}
          </span>
          <p className="font-bold">{status}</p>
        </div>
        {onAskAgent && status !== 'Valid against evidence' && (
          <button
            type="button"
            onClick={onAskAgent}
            className="rounded-lg bg-[#112426] px-3.5 py-1.5 text-sm font-semibold text-white shadow-xs hover:bg-[#1b3a3e]"
          >
            🤖 SmartTrip Agent 协助调整
          </button>
        )}
      </div>
      {reasons.length > 0 && (
        <ul className="mt-2.5 list-disc space-y-1 pl-5 text-sm text-[#182e35]">
          {reasons.map(r => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  )
}
