export function fmtFull(ts) {
  const d = new Date(ts)
  return `${d.getFullYear()}.${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`
}
export const durText = (sec) => `${Math.floor(sec / 60)}분 ${sec % 60}초`
