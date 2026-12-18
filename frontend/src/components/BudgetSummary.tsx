import { BedDouble, Bus, CircleDollarSign, Plane, Shield, Utensils, type LucideIcon } from 'lucide-react'
import type { CalculateBudgetResponse } from '../types/smarttrip'
import { CATEGORY_LABEL, formatAmount } from '../lib/format'

const categoryIcons: Record<string, LucideIcon> = {
  transport: Plane, lodging: BedDouble, local: Bus, meals: Utensils, contingency: Shield,
}

export default function BudgetSummary({ budget }: { budget: CalculateBudgetResponse | null }) {
  // 1. No budget report at all
  if (budget === null) {
    return <section className="st-card result-panel">
      <h2 className="text-lg font-bold">Budget</h2>
      <p className="mt-2 text-sm text-[var(--muted)]">Budget was not calculated for this version.</p>
    </section>
  }

  // 2. Total unknown, e.g. missing exchange rate (exact text from docs/09)
  if (budget.grand_total === null) {
    return <section className="rounded-2xl border-2 border-[#b58100] bg-[#fff8e1] p-6 shadow-xs">
      <h2 className="text-lg font-bold text-[var(--ink)]">Budget</h2>
      <p className="mt-2 font-semibold text-[#5c4300]">
        {budget.error_code === 'UNKNOWN_FX' ? 'Budget unavailable: missing exchange rate.' : 'Budget unavailable.'}
      </p>
      {budget.error_code && <p className="mt-1 text-sm text-[var(--muted)]">Code: {budget.error_code}</p>}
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

  return <section className="st-card result-panel budget-breakdown">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2>Budget</h2>
      {budget.headroom !== null && <span className={`result-tag ${overBudget ? 'is-negative' : ''}`}>
        {overBudget ? 'Over budget' : 'Within budget'}
      </span>}
    </div>

    <p className="mt-5 text-xs font-bold text-[var(--muted)]">Total</p>
    <p className="budget-total">{formatAmount(budget.grand_total, currency)}</p>
    {budget.headroom !== null && <>
      <div aria-hidden="true" className="mt-3 h-2 overflow-hidden rounded-full bg-[#e8eefb]">
        <div className={`h-full rounded-full ${overBudget ? 'bg-[#bd2a42]' : 'bg-[var(--blue)]'}`}
          style={{ width: `${usedPct}%` }} />
      </div>
      <p className={`mt-2 flex flex-wrap justify-between gap-x-2 text-[0.8125rem] font-semibold ${overBudget ? 'text-[#9e2432]' : 'text-[var(--blue)]'}`}>
        <span>{overBudget ? 'Over budget by' : 'Remaining budget'}</span>
        <strong className="tabular-nums">
          {formatAmount(overBudget ? budget.headroom.slice(1) : budget.headroom, currency)}
        </strong>
      </p>
    </>}

    <table className="mt-5 w-full text-[0.8125rem]">
      <caption className="sr-only">Budget breakdown</caption>
      <thead className="sr-only">
        <tr><th scope="col">Category</th><th scope="col">Amount</th></tr>
      </thead>
      <tbody>
        {categories.map(cat => {
          const Icon = categoryIcons[cat] ?? CircleDollarSign
          return <tr key={cat} className="border-t border-[var(--line)]">
            <th scope="row" className="py-3 pr-2 text-left font-medium text-[var(--muted)]">
              <span className="flex items-center gap-2">
                <Icon size={16} className="shrink-0" aria-hidden="true" />
                {CATEGORY_LABEL[cat] ?? cat}
              </span>
            </th>
            <td className="py-3 text-right font-bold tabular-nums">
              {formatAmount(budget.category_totals[cat], currency)}
            </td>
          </tr>
        })}
      </tbody>
    </table>
  </section>
}
