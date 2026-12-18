import { AlertTriangle, CircleAlert, CircleCheck, Sparkles } from 'lucide-react'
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
  const { Icon, tone } = {
    'Valid against evidence': { Icon: CircleCheck, tone: 'valid' },
    'Invalid': { Icon: CircleAlert, tone: 'invalid' },
    'Needs attention': { Icon: AlertTriangle, tone: 'warning' },
  }[status]

  return (
    <div role="status" className={`result-validation ${tone}${reasons.length ? ' with-reasons' : ''}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-2 font-bold">
          <Icon size={18} aria-hidden="true" />
          {status}
        </p>
        {onAskAgent && status !== 'Valid against evidence' && (
          <button type="button" onClick={onAskAgent} className="result-action primary">
            <Sparkles size={16} aria-hidden="true" /> Ask SmartTrip to adjust
          </button>
        )}
      </div>
      {reasons.length > 0 && (
        <ul className="mt-2.5 list-disc space-y-1 pl-5 text-sm">
          {reasons.map(r => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  )
}
