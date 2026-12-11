// 把“某 IANA 时区的当地日期 + 时间”换算成 UTC 时间戳，不依赖第三方库。
// 只做表单录入用的换算；可行性与冲突判定始终以后端计算接口为准（BR-02）。

export type LocalToUtc =
  | { ok: true; utc: string }
  | { ok: false; reason: 'invalid' | 'nonexistent' | 'ambiguous' }

export function isValidTimeZone(tz: string): boolean {
  if (!tz.trim()) return false
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz })
    return true
  } catch {
    return false
  }
}

// 该时区在 ms 这一瞬间相对 UTC 的偏移（毫秒）
function offsetAt(ms: number, tz: string): number {
  const parts = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, hourCycle: 'h23',
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  }).formatToParts(new Date(ms))
  const get = (type: string) => Number(parts.find(p => p.type === type)?.value)
  const asUtc = Date.UTC(get('year'), get('month') - 1, get('day'), get('hour'), get('minute'), get('second'))
  return asUtc - Math.floor(ms / 1000) * 1000
}

export function localToUtc(date: string, time: string, tz: string): LocalToUtc {
  const d = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date)
  const t = /^(\d{2}):(\d{2})$/.exec(time)
  if (!d || !t || !isValidTimeZone(tz)) return { ok: false, reason: 'invalid' }
  const wall = Date.UTC(+d[1], +d[2] - 1, +d[3], +t[1], +t[2])
  const check = new Date(wall)
  if (check.getUTCFullYear() !== +d[1] || check.getUTCMonth() !== +d[2] - 1 || check.getUTCDate() !== +d[3]
    || +t[1] > 23 || +t[2] > 59) return { ok: false, reason: 'invalid' }

  // 夏令时切换前后的偏移各试一次：0 个能还原 = 不存在的时间，2 个 = 有歧义的时间
  const offsets = new Set([offsetAt(wall - 86_400_000, tz), offsetAt(wall + 86_400_000, tz), offsetAt(wall, tz)])
  const matches = new Set<number>()
  for (const off of offsets) {
    const utc = wall - off
    if (utc + offsetAt(utc, tz) === wall) matches.add(utc)
  }
  if (matches.size === 0) return { ok: false, reason: 'nonexistent' }
  if (matches.size > 1) return { ok: false, reason: 'ambiguous' }
  const [utc] = matches
  return { ok: true, utc: new Date(utc).toISOString().replace('.000Z', 'Z') }
}

// UTC 时间戳 → 该时区的当地日期与时间（用于把已保存的固定日程填回表单）
export function utcToLocal(utc: string, tz: string): { date: string; time: string } {
  const ms = Date.parse(utc)
  const local = new Date(ms + offsetAt(ms, tz)).toISOString()
  return { date: local.slice(0, 10), time: local.slice(11, 16) }
}

// 首尾都计入的天数，例如 16–18 日为 3 天
export function inclusiveDays(start: string, end: string): number {
  return Math.round((Date.parse(end + 'T00:00:00Z') - Date.parse(start + 'T00:00:00Z')) / 86_400_000) + 1
}
