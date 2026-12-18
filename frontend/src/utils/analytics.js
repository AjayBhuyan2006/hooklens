/** 0.9333 -> "93.3%". null (nothing finished yet) is a dash, never "0%". */
export function formatRate(rate) {
  if (rate === null || rate === undefined) return '–'
  return `${Math.round(rate * 1000) / 10}%`
}
