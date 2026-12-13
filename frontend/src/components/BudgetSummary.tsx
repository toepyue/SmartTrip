import type { CalculateBudgetResponse } from '../types/smarttrip'
import { CATEGORY_LABEL, formatAmount } from '../lib/format'

export default function BudgetSummary({ budget }: { budget: CalculateBudgetResponse | null }) {
  // 1. No budget report at all
  if (budget === null) {
    return <section className="rounded-xl border border-[#cddad5] bg-white p-5">
      <h2 className="text-lg font-bold">Budget</h2>
      <p className="mt-2">Budget was not calculated for this version.</p>
    </section>
  }

  // 2. Total unknown, e.g. missing exchange rate (exact text from docs/09)
  if (budget.grand_total === null) {
    return <section className="rounded-xl border-2 border-[#b58100] bg-[#fff8e1] p-5">
      <h2 className="text-lg font-bold">Budget</h2>
      <p className="mt-2 font-semibold text-[#5c4300]">
        {budget.error_code === 'UNKNOWN_FX' ? 'Budget unavailable: missing exchange rate.' : 'Budget unavailable.'}
      </p>
      {budget.error_code && <p className="mt-1 text-sm text-[#4e615b]">Code: {budget.error_code}</p>}
    </section>
  }

  // 3. Normal case: one row per category, then total and remaining budget
  const currency = budget.base_currency
  const overBudget = budget.headroom?.startsWith('-') ?? false
  const order = Object.keys(CATEGORY_LABEL)
  const categories = Object.keys(budget.category_totals)
    .sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))

  return <section className="rounded-xl border border-[#cddad5] bg-white p-5">
    <table className="w-full">
      <caption className="mb-2 text-left text-lg font-bold">Budget</caption>
      <thead className="sr-only">
        <tr><th scope="col">Category</th><th scope="col">Amount</th></tr>
      </thead>
      <tbody>
        {categories.map(cat => <tr key={cat} className="border-b border-[#e3ece9]">
          <th scope="row" className="py-1.5 text-left font-normal">{CATEGORY_LABEL[cat] ?? cat}</th>
          <td className="py-1.5 text-right tabular-nums">{formatAmount(budget.category_totals[cat], currency)}</td>
        </tr>)}
      </tbody>
      <tfoot>
        <tr>
          <th scope="row" className="pt-3 text-left font-semibold">Total</th>
          <td className="pt-3 text-right font-semibold tabular-nums">{formatAmount(budget.grand_total, currency)}</td>
        </tr>
        {budget.headroom !== null && <tr className={overBudget ? 'text-[#8f2632]' : ''}>
          <th scope="row" className="py-1 text-left font-semibold">{overBudget ? 'Over budget by' : 'Remaining budget'}</th>
          <td className="py-1 text-right font-semibold tabular-nums">
            {formatAmount(overBudget ? budget.headroom!.slice(1) : budget.headroom, currency)}
          </td>
        </tr>}
      </tfoot>
    </table>
  </section>
}