<template>
  <div ref="root" class="bell" @keydown.esc="open = false; trigger.focus()">
    <button ref="trigger" class="toggle" :aria-label="'안 읽은 알림 ' + inbox.unreadCount + '개'" :aria-expanded="open" @click="toggle">
      <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><path d="M5 16c2-2 2-4 2-7a5 5 0 0 1 10 0c0 3 0 5 2 7l1 2H4zM10 20a2 2 0 0 0 4 0"/></svg>
      <b v-if="inbox.unreadCount">{{ inbox.unreadCount }}</b>
    </button>
    <section v-if="open" class="panel" aria-label="알림">
      <header><strong>알림</strong><button :disabled="busy || !inbox.unreadCount" @click="read()">모두 읽음</button></header>
      <p v-if="inbox.error" role="alert">{{ inbox.error }} <button @click="refreshInbox()">다시 시도</button></p>
      <p v-else-if="!inbox.items.length">{{ inbox.loading ? '불러오는 중…' : '안 읽은 알림이 없습니다.' }}</p>
      <button v-for="n in inbox.items" :key="n.notificationId" class="item" :disabled="busy" @click="read(n)">{{ message(n) }}</button>
      <button v-if="inbox.nextCursor" :disabled="busy || inbox.loading" @click="refreshInbox(true)">더 보기</button>
    </section>
  </div>
</template>
<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { inbox, destination, markRead, message, refreshInbox } from '../lib/notifications'
import { getProposal, loadProjects, openStart, startMode, toast } from '../lib/store'
const router = useRouter()
const open = ref(false), busy = ref(false), root = ref(null), trigger = ref(null)
function toggle() {
  open.value = !open.value
  if (open.value) refreshInbox()
}
function outside(e) { if (!root.value?.contains(e.target)) open.value = false }
onMounted(() => document.addEventListener('click', outside))
onBeforeUnmount(() => document.removeEventListener('click', outside))
async function read(n) {
  if (busy.value) return
  busy.value = true
  try {
    if (!await markRead(n?.notificationId) || !n) return
    open.value = false
    if (n.type === 'SESSION_REPORT_FAILED' || n.type === 'QUESTIONS_READY') await loadProjects()
    await router.push(destination(n))
    if (n.type === 'QUESTIONS_READY') {
      const project = getProposal(n.projectId)
      if (project) await openStart(project, startMode())
    }
  } catch (e) { toast(e.message) }
  finally { busy.value = false }
}
</script>
<style scoped>
.bell { position: relative }
.toggle { display: flex; align-items: center; gap: 3px; background: transparent; border: 0; color: white; cursor: pointer }
.toggle b { border-radius: 1em; background: #b72b49; padding: 1px 5px; font-size: 11px }
.panel { position: absolute; z-index: 25; top: 32px; right: -48px; width: min(320px, 85vw); max-height: 60vh; overflow: auto; padding: 14px; background: var(--card, white); color: var(--text, #242438); border-radius: 12px; box-shadow: 0 6px 22px #0003 }
.panel header { display: flex; justify-content: space-between; align-items: center }
.panel button { color: inherit; background: transparent; border: 0; padding: 8px; cursor: pointer }
.panel button:disabled { opacity: .55 }
.panel .item { display: block; width: 100%; text-align: left; border-bottom: 1px solid #8884 }
</style>
