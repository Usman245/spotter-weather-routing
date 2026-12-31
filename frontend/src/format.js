export const RISK_NAMES = ['Low', 'Moderate', 'High', 'Severe', 'No Travel']
export const COLORS = ['#337a56', '#b7a128', '#dc8825', '#c34e43', '#702b63']
export const ROUTE_COLORS = ['#1b6651', '#547ea6', '#9d7654']

export function number(value, digits = 0) {
  return new Intl.NumberFormat(undefined, {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(value)
}

export function duration(seconds) {
  const minutes = Math.round(seconds / 60)
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`
}

export function time(value) {
  return new Date(value).toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}
