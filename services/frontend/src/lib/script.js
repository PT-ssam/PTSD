// 질의응답 진행 순서. 실제 서비스에서는 서버가 답변을 듣고 다음 행동을 정합니다.
// ask: 심사위원 질문, intr: 끼어들기, answer: 내 답변 (cont = 끼어들기 뒤 이어서 답변)
// cats: 연습 모드에서 고른 질문 분야(비어 있으면 RFP 배점 기준 전체)
// fields: 이번에 앉은 심사위원 분야. 그 분야 위원이 없으면 끼어들기는 빼고 진행합니다.
// skip: 사용자가 '별로예요'로 뺀 질문 제목 (다 빠지면 빼지 않음)
export function buildScript(tpl, cats = [], fields = null, skip = []) {
  const steps = []
  const inCats = (q) => !cats.length || cats.includes(q.judge)
  const useSkip = tpl.questions.some((q) => inCats(q) && !skip.includes(q.title))
  tpl.questions.forEach((q, qi) => {
    if (!inCats(q) || (useSkip && skip.includes(q.title))) return
    steps.push({ t: 'ask', qi, judge: q.judge, text: q.text })
    if (q.intr && (!cats.length || cats.includes(q.intr.judge)) && (!fields || fields.includes(q.intr.judge))) {
      steps.push({ t: 'answer', qi, dur: 8 })
      steps.push({ t: 'intr', qi, judge: q.intr.judge, text: q.intr.text })
      steps.push({ t: 'answer', qi, dur: 4 })
      steps.push({ t: 'answer', qi, dur: 6, cont: true, done: q.intr.judge })
    } else steps.push({ t: 'answer', qi, dur: 7 })
    if (q.tail) {
      steps.push({ t: 'ask', qi, judge: q.judge, text: q.tail.text, tail: true })
      steps.push({ t: 'answer', qi, dur: 6 })
    }
  })
  return steps.map((s) => (s.t === 'answer' ? s : { ...s, dur: Math.max(3.5, s.text.length * 0.12) }))
}
