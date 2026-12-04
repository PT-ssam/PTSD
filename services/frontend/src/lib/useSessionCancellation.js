import { ref } from 'vue'
import { sessions } from './api'
import { toast } from './store'

export function useSessionCancellation() {
  const cancelling = ref(false)
  async function cancelRound(sessionId, onCancelled, cancel = sessions.cancel) {
    // 확인은 부르는 쪽(시뮬레이션 화면의 경고 창)에서 먼저 받음
    if (cancelling.value) return
    cancelling.value = true
    try {
      await cancel(sessionId)
      await onCancelled()
    } catch (error) {
      toast(error.message || '회차를 취소하지 못했습니다.')
    } finally {
      cancelling.value = false
    }
  }
  return { cancelling, cancelRound }
}
