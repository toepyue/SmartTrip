function toUnits(amount: string, scale: number): bigint {
  const negative = amount.startsWith('-')
  const [whole, fraction = ''] = amount.replace('-', '').split('.')
  const units = BigInt(whole + fraction.padEnd(scale, '0'))
  return negative ? -units : units
}

export function subtractAmounts(after: string, before: string): string {
  const scale = Math.max(after.split('.')[1]?.length ?? 0, before.split('.')[1]?.length ?? 0)
  const diff = toUnits(after, scale) - toUnits(before, scale)
  const negative = diff < 0n
  const digits = (negative ? -diff : diff).toString().padStart(scale + 1, '0')
  const text = scale === 0 ? digits : `${digits.slice(0, -scale)}.${digits.slice(-scale)}`
  return negative ? `-${text}` : text
}
