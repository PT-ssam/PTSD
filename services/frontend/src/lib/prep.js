// 발표 준비 계산 (누적 보고서 · 대시보드가 같은 내용을 쓰도록 한곳에)
//   · 준비 상태는 실전 기준, 실전이 없으면 연습
//   · items: RFP 평가 항목별 준비도 (최근 회차, 배점 순)
//   · repeat: 여러 번 막힌 질문 (2번 이상 6점 미만)
//   · todo: 발표 전 할 일. act 는 대시보드에서 바로 실행할 동작
import { dday } from './store.js'
import { METRICS, TEMPLATES, judgeOf } from './templates.js'
import { sessionResult, avgScore, LOW, meanOf, minScore, minIdx, nn } from './scoring.js'

const round1 = (x) => Math.round(x * 10) / 10
const avgOf = (xs) => round1(meanOf(xs))

export function prepPlan(p) {
  const tpl = TEMPLATES[p.template]
  const all = p.sessions.filter((s) => s.report >= 100).map((s) => {
    const r = sessionResult(p, s.no)
    return { ...s, ...r, score: avgScore(r) }
  })
  if (!tpl || !all.length) return null
  const real = all.filter((r) => r.mode === 'real')
  const prac = all.filter((r) => r.mode === 'practice')
  const base = real.length ? { label: '실전', list: real } : { label: '연습', list: prac }
  const last = base.list.at(-1)
  const first = base.list.length > 1 ? base.list[0] : null

  const items = [...last.items].sort((a, b) => b.pts - a.pts).map((it) => {
    if (!it.scores) return { ...it, got: null }
    const a = avgOf(it.scores)
    const lv = minScore(it.scores)
    const f = first?.items.find((x) => x.name === it.name)?.scores
    return { ...it, got: a, lowV: lv, lowM: METRICS[minIdx(it.scores)], diff: f ? round1(a - avgOf(f)) : null, ok: a >= LOW }
  })
  const weakItems = items.filter((i) => i.got != null && !i.ok)

  const repeat = all.length < 2 ? [] : tpl.questions.map((q) => {
    const asked = all.map((r) => ({ r, q: r.questions.find((x) => x.title === q.title) })).filter((x) => x.q)
    const lowsAt = asked.filter((x) => minScore(x.q.scores) < LOW)
    const lows = lowsAt.map((x) => x.q.scores)
    const low = METRICS.filter((_, m) => lows.filter((sc) => sc[m] != null && sc[m] < LOW).length * 2 >= lows.length)
    // 가장 자주 낮았던 지표 하나와 그 횟수 (여러 지표를 한 줄에 늘어놓으면 무엇이 몇 번 낮았는지 알 수 없음)
    const per = METRICS.map((name, m) => ({ name, n: lows.filter((sc) => sc[m] != null && sc[m] < LOW).length })).sort((a, b) => b.n - a.n)
    const lastSc = nn(asked.at(-1)?.q.scores || [])
    const last = lastSc.length ? Math.round((lastSc.reduce((a, b) => a + b, 0) / lastSc.length) * 10) / 10 : null // 가장 최근에 받았을 때 점수
    return { title: q.title, judge: q.judge, fb: q.fb, asked: asked.length, who: `${judgeOf(tpl, q.judge).name} · ${q.item}`, cnt: lows.length, low: low.join(' · '), top: per[0], last, no: lowsAt.at(-1)?.r.no }
  }).filter((r) => r.cnt >= 2).sort((a, b) => b.cnt - a.cnt).slice(0, 4)

  const dd = dday(p.date)
  const todo = []
  for (const w of [...weakItems].sort((a, b) => b.pts - a.pts).slice(0, 2)) todo.push({ h: `${w.name} ${w.lowM} 보완`, d: `배점 ${w.pts}점 · 근거 자료와 숫자 준비`, act: { type: 'field', key: w.judge } })
  for (const r of repeat.slice(0, 2)) todo.push({ h: `'${r.title}' 답변 다시 정리`, d: `${r.cnt}번 막힘 · ${r.low} 낮음`, act: { type: 'q', no: r.no } })
  if (!real.length) todo.push({ h: '실전 모드로 한 번 이상 진행', act: { type: 'real' } })
  else if (dd.n >= 0 && dd.n <= 7) todo.push({ h: '발표 전 실전 모드로 마지막 점검', d: `발표까지 ${dd.label}`, act: { type: 'real' } })
  if (!todo.length) todo.push({ h: '실전 모드로 한 번 더 진행해 점수 유지 확인', act: { type: 'real' } })

  return { all, real, prac, base, last, items, weakItems, repeat, todo }
}
