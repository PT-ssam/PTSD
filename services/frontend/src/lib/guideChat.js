// 가이드 챗봇 대화 상태: 화면을 옮겨도(가이드가 다시 그려져도) 대화가 남도록 컴포넌트 밖에 둠.
//   '새 대화'를 누르면 지움. 로그아웃 · 새로고침하면 처음부터
import { ref } from 'vue'

export const chat = {
  log: ref([]), // [{ me, t } | { segs, n, wait, done, acts }]
  menu: ref(true), // 질문 목록 펼침
  cat: ref(0), // 고른 분류
  owner: null, // 대화한 계정 (다른 계정으로 바뀌면 지움)
}
