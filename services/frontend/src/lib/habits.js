// 홈 '자주 하는 실수': 최근 회차들(제안 상관없이)에서 부족한 것을 많이 나온 순서로 (홈은 3개만)
//   · 지표 4개: 그 지표가 6점 미만인 답변 비율
//   · 꼬리질문: 첫 답이 부족해 꼬리질문을 받은 질문 비율
//   (끼어들기는 이유가 여러 가지라 뺌)
// 입력: 회차 결과 목록 [{ questions }] (sessionResult 결과). 출력: [{ k, t, tip, n, of, rate }] 비율 높은 순
import { LOW } from './scoring.js'

const METRIC_TIP = {
  정확성: '제안서의 수치를 근거로 들어 답해 보세요.',
  논리성: '결론 → 근거 → 정리 순서로 답해 보세요.',
  설득력: '기대 효과를 발주처 입장의 숫자로 말해 보세요.',
  대응태도: '바로 답하기 어려운 내용은 확인 방법과 일정을 함께 말해 보세요.',
}

export function habits(results, metrics) {
  const qs = results.flatMap((r) => r.questions || [])
  if (!qs.length) return []
  const out = metrics.map((name, m) => {
    const scored = qs.filter((q) => q.scores?.[m] != null)
    return { k: 'm' + m, t: `${name} 점수가 낮은 답변이 많습니다.`, tip: METRIC_TIP[name] || '', n: scored.filter((q) => q.scores[m] < LOW).length, of: scored.length }
  })
  out.push({ k: 'tail', t: '첫 답이 부족해 꼬리질문을 자주 받습니다.', tip: '첫 답에 근거 하나를 먼저 넣어 보세요.', n: qs.filter((q) => q.tail).length, of: qs.length })
  return out.filter((x) => x.n > 0).map((x) => ({ ...x, rate: x.n / Math.max(1, x.of) })).sort((a, b) => b.rate - a.rate)
}
