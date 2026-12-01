// 홈 '자주 하는 실수': 최근 회차들(제안 상관없이)에서 되풀이되는 약점을 찾아 많이 나온 순서로
//   · 지표: 6점 미만이 가장 많이 나온 지표 하나 (질문 수 중 몇 개)
//   · 꼬리질문: 첫 답이 부족해 꼬리질문을 받은 질문 수
//   · 끼어들기: 답이 길거나 벗어나 끼어들기를 받은 질문 수
// 입력: 회차 결과 목록 [{ questions, counts }] (sessionResult 결과). 출력: [{ k, t, tip, n, of, rate }]
import { LOW } from './scoring.js'

const METRIC_TIP = {
  정확성: '제안서의 수치 · 쪽수를 근거로 들어 답해 보세요.',
  논리성: '결론 → 근거 → 정리 순서로 답해 보세요.',
  설득력: '기대 효과를 발주처 입장의 숫자로 말해 보세요.',
  대응태도: '모르는 내용은 확인 후 답하겠다고 짧게 말해 보세요.',
}

export function habits(results, metrics) {
  const qs = results.flatMap((r) => r.questions || [])
  if (!qs.length) return []
  const out = []
  const low = metrics.map((name, m) => {
    const scored = qs.filter((q) => q.scores?.[m] != null)
    return { name, n: scored.filter((q) => q.scores[m] < LOW).length, of: scored.length }
  }).sort((a, b) => b.n / Math.max(1, b.of) - a.n / Math.max(1, a.of))[0]
  if (low?.n) out.push({ k: 'metric', t: `${low.name} 점수가 낮은 답변이 가장 많습니다.`, tip: METRIC_TIP[low.name] || '', n: low.n, of: low.of })
  const tail = qs.filter((q) => q.tail).length
  if (tail) out.push({ k: 'tail', t: '첫 답이 부족해 꼬리질문을 자주 받습니다.', tip: '첫 답에 근거 하나를 먼저 넣어 보세요.', n: tail, of: qs.length })
  const intr = qs.filter((q) => q.intr).length
  if (intr) out.push({ k: 'intr', t: '답이 길어져 중간에 끼어들기를 받습니다.', tip: '결론부터 30초 안에 말해 보세요.', n: intr, of: qs.length })
  return out.map((x) => ({ ...x, rate: x.n / Math.max(1, x.of) })).sort((a, b) => b.rate - a.rate)
}
