import { ref } from 'vue'
import { sessions } from './api'
import { toast } from './store'

export function useSessionCancellation() {
  const cancelling = ref(false)
  async function cancelRound(sessionId, onCancelled) {
    if (cancelling.value || !window.confirm('이번 회차를 취소할까요? 진행 기록을 지우고 평가 없이 나갑니다.')) return
    cancelling.value = true
    try {
      await sessions.cancel(sessionId)
      await onCancelled()
    } catch (error) {
      toast(error.message || '회차를 취소하지 못했습니다.')
    } finally {
      cancelling.value = false
    }
  }
  return { cancelling, cancelRound }
}
