import type { OverallStatus } from '../types/smarttrip'

export default function ValidationBanner({ status, reasons }: { status: OverallStatus; reasons: string[] }) {
  const styles: Record<OverallStatus, string> = {
    'Valid against evidence': 'border-[#086053] bg-[#eef5f2] text-[#07564c]', // ← green
    'Invalid': 'border-[#8f2632] bg-[#fdf1f2] text-[#8f2632]',                // ← red
    'Needs attention': 'border-[#b58100] bg-[#fff8e1] text-[#5c4300]',        // ← yellow
  }

  return (
    <div role="status" className={`rounded-xl border-2 p-4 ${styles[status]}`}> {/* ← */}
      <p className="font-semibold">{status}</p>
      {reasons.length > 0 && (                                                   // ← only if there are reasons
        <ul className="mt-2 list-disc pl-5 text-[#182e35]">
          {reasons.map(r => <li key={r}>{r}</li>)}
        </ul>
      )}
    </div>
  )
}