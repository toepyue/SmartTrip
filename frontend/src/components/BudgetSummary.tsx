import type { CalculateBudgetResponse } from '../types/smarttrip'
import { CATEGORY_LABEL, formatAmount } from '../lib/format'

export default function BudgetSummary({ budget }: { budget: CalculateBudgetResponse | null }) {
  // 1. No budget report at all
  if (budget === null) {
    return <section className="st-card p-6">
      <h2 className="text-lg font-bold">Budget</h2>
      <p className="mt-2 text-sm text-[#4a5e5a]">Budget was not calculated for this version.</p>
    </section>
  }

  // 2. Total unknown, e.g. missing exchange rate (exact text from docs/09)
  if (budget.grand_total === null) {
    return <section className="rounded-2xl border-2 border-[#b58100] bg-[#fff8e1] p-6 shadow-xs">
      <h2 className="text-lg font-bold text-[#112426]">Budget</h2>
      <p className="mt-2 font-semibold text-[#5c4300]">
        {budget.error_code === 'UNKNOWN_FX' ? 'Budget unavailable: missing exchange rate.' : 'Budget unavailable.'}
      </p>
      {budget.error_code && <p className="mt-1 text-sm text-[#4e615b]">Code: {budget.error_code}</p>}
    </section>
  }

  // 3. Normal case: visual progress bar + one row per category + total & headroom
  const currency = budget.base_currency
  const overBudget = budget.headroom?.startsWith('-') ?? false
  const order = Object.keys(CATEGORY_LABEL)
  const categories = Object.keys(budget.category_totals)
    .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))

  const totalNum = Number(budget.grand_total)
  const headroomNum = Number(budget.headroom ?? 0)
  const confirmedBudgetNum = totalNum + headroomNum
  const usedPct = confirmedBudgetNum > 0
    ? Math.min(100, Math.round((totalNum / confirmedBudgetNum) * 100))
    : 100

  return <section className="st-card p-6">
    <div className="flex items-center justify-between gap-2">
      <h2 className="text-lg font-bold text-[#112426]">Budget</h2>
      {budget.headroom !== null && <span className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
        overBudget ? 'bg-[#fde7e9] text-[#8f2632]' : 'bg-[#dff5eb] text-[#07564c]'
      }`}>
        {overBudget ? 'Over budget' : 'Within budget'}
      </span>}
    </div>

    {/* Visual utilization bar (purely decorative; exact Decimal values shown below) */}
    {budget.headroom !== null && <div className="mt-3 mb-4" aria-hidden="true">
      <div className="h-2.5 w-full overflow-hidden rounded-full bg-[#e6efec]">
        <div
          className={`h-full rounded-full transition-all ${overBudget ? 'bg-[#b42333]' : 'bg-[#086053]'}`}
          style={{ width: `${usedPct}%` }}
        />
      </div>
    </div>}

    <table className="w-full text-sm">
      <caption className="sr-only">Budget breakdown</caption>
      <thead className="sr-only">
        <tr><th scope="col">Category</th><th scope="col">Amount</th></tr>
      </thead>
      <tbody>
        {categories.map(cat => <tr key={cat} className="border-b border-[#ebf1ef]">
          <th scope="row" className="py-2 text-left font-normal text-[#384f4c]">{CATEGORY_LABEL[cat] ?? cat}</th>
          <td className="py-2 text-right font-medium tabular-nums text-[#162a2c]">{formatAmount(budget.category_totals[cat], currency)}</td>
        </tr>)}
      </tbody>
      <tfoot>
        <tr>
          <th scope="row" className="pt-3.5 text-left text-base font-bold text-[#112426]">Total</th>
          <td className="pt-3.5 text-right text-base font-bold tabular-nums text-[#112426]">{formatAmount(budget.grand_total, currency)}</td>
        </tr>
        {budget.headroom !== null && <tr className={overBudget ? 'text-[#8f2632]' : 'text-[#07564c]'}>
          <th scope="row" className="pt-1 text-left font-semibold">{overBudget ? 'Over budget by' : 'Remaining budget'}</th>
          <td className="pt-1 text-right font-bold tabular-nums">
            {formatAmount(overBudget ? budget.headroom!.slice(1) : budget.headroom, currency)}
          </td>
        </tr>}
      </tfoot>
    </table>
  </section>
}
