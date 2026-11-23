// 모달에서 모달로 바로 넘어갈 때(예: 심사 시작 → 심사위원 설정 → 장치 점검, 취소로 되돌아오기) 어두운 배경이 다시 깜빡이고
// 창이 매번 떠오르며 나타나 어지럽지 않게: 다른 모달이 아직 열려 있거나 방금(0.3초 안) 닫혔으면 '바꿔 끼우기'로 보고 효과를 줄임
let open = 0
let lastClose = 0
// 모달이 만들어질 때 부름: 바꿔 끼우기인지 돌려주고, 열린 모달 수를 셈
export function modalOpened() {
  const swap = open > 0 || Date.now() - lastClose < 300
  open++
  return swap
}
export function markModalClose() {
  open = Math.max(0, open - 1)
  lastClose = Date.now()
}
