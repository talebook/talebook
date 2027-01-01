export function formatSeriesIndex(value) {
  if (value === null || value === undefined || value === '') {
    return '';
  }
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) {
    return '';
  }
  return String(number);
}

export function hasSeriesIndex(value) {
  return formatSeriesIndex(value) !== '';
}
