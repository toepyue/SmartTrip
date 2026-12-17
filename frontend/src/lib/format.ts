// 显示用的格式化。金额始终是后端给的十进制字符串，这里只加千分位，绝不转成浮点数计算。

export function formatAmount(amount: string | null, currency: string): string {
  if (amount === null) return 'Unknown'
  const negative = amount.startsWith('-')
  const [whole, fraction] = amount.replace('-', '').split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${negative ? '−' : ''}${currency} ${grouped}${fraction ? '.' + fraction : ''}`
}

export function formatTime(utc: string, tz: string): string {
  return new Intl.DateTimeFormat('en-GB', { timeZone: tz, hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(utc))
}

// 当地日期（YYYY-MM-DD），用于按天分组
export function localDate(utc: string, tz: string): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(utc))
}

export function formatDay(date: string): string {
  return new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
    .format(new Date(date + 'T00:00:00Z'))
}

export const CATEGORY_LABEL: Record<string, string> = {
  transport: 'Flights', lodging: 'Hotel', local: 'Local transport', meals: 'Meals (estimate)', contingency: 'Contingency (estimate)',
}

export function formatDateRange(start: string, end: string): string {
  const parse = (d: string) => { const [y, m, day] = d.split('-').map(Number); return new Date(Date.UTC(y, m - 1, day)) }
  const a = parse(start)
  const b = parse(end)
  const fmt = (d: Date, opts: Intl.DateTimeFormatOptions) =>
    new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...opts }).format(d)
  if (start === end) return fmt(a, { day: 'numeric', month: 'short', year: 'numeric' })
  if (a.getUTCFullYear() !== b.getUTCFullYear()) {
    return `${fmt(a, { day: 'numeric', month: 'short', year: 'numeric' })} – ${fmt(b, { day: 'numeric', month: 'short', year: 'numeric' })}`
  }
  if (a.getUTCMonth() !== b.getUTCMonth()) {
    return `${fmt(a, { day: 'numeric', month: 'short' })} – ${fmt(b, { day: 'numeric', month: 'short', year: 'numeric' })}`
  }
  return `${a.getUTCDate()}–${fmt(b, { day: 'numeric', month: 'short', year: 'numeric' })}`
}
