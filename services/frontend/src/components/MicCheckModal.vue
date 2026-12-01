<template>
  <Modal title="마이크 · 스피커 점검" sub="소리가 잘 들어오고 나가는지 확인합니다." icon="mic" :width="560" @close="emit('close')">
    <div v-if="mics.length">
      <span class="lab">마이크</span>
      <label class="fld"><select v-model="micId" @change="restart"><option v-for="d in mics" :key="d.deviceId" :value="d.deviceId">{{ d.label || '기본 마이크' }}</option></select><span class="r"><Icon n="down" :s="15" /></span></label>
    </div>
    <template v-if="state === 'denied'">
      <div class="badbar"><Icon n="micoff" :s="16" />브라우저에서 마이크 사용이 차단되어 있습니다.</div>
      <!-- 브라우저마다 허용 위치가 다름 -->
      <ol class="howto"><li><b>1</b>{{ HOW[browser] }}</li><li><b>2</b>마이크를 <em>허용</em>으로 바꿉니다.</li><li><b>3</b>아래 <em>다시 확인</em>을 누릅니다.</li></ol>
      <p v-if="browser === 'inapp'" class="note2">카카오톡 · 네이버 등 앱 안의 브라우저는 마이크를 막는 경우가 많습니다. Chrome · Edge · Safari로 열어 주세요.</p>
    </template>
    <template v-else-if="state === 'wait'">
      <div class="rcn"><i class="spin" />{{ stage }}</div>
      
    </template>
    <template v-else-if="state === 'error'">
      <div class="badbar">{{ problem }}</div>
    </template>
    <template v-else-if="state === 'nodevice'">
      <div class="badbar"><Icon n="micoff" :s="16" />연결된 마이크를 찾지 못했습니다.</div>
      <p class="note2">마이크나 헤드셋을 연결한 뒤 다시 확인을 눌러 주세요.</p>
    </template>
    <template v-else>
      <div style="display:flex;align-items:center;gap:12px;margin:12px 0 18px">
        <div class="lv"><i v-for="i in 24" :key="i" :class="{ on: i <= Math.round(level * 24) }" /></div>
        <span v-if="heard" class="bdg ok"><Icon n="check" :s="12" :w="2.4" />소리가 들어옵니다.</span>
        <span v-else class="bdg">말해 보세요.</span>
      </div>
      <span class="lab">스피커</span>
      <label class="fld"><select v-model="spkId"><option v-for="d in spks" :key="d.deviceId" :value="d.deviceId">{{ d.label || '기본 스피커' }}</option><option v-if="!spks.some(d => d.deviceId === 'default')" value="">기본 스피커</option></select><span class="r"><Icon n="down" :s="15" /></span></label>
      <div style="display:flex;align-items:center;gap:12px;margin-top:12px">
        <button class="btn" :disabled="playing" @click="test"><Icon n="spk" :s="15" />테스트 소리 재생</button>
        <span v-if="played" class="bdg ok"><Icon n="check" :s="12" :w="2.4" />재생 완료</span>
      </div>
    </template>
    <template #foot>
      <span class="h" />
      <button class="btn" @click="emit('close')">취소</button>
      <button v-if="state === 'wait' && slow" class="btn" @click="restart">다시 확인</button>
      <button v-if="state === 'ok' || state === 'wait'" class="btn" :class="heard ? 'pri' : 'off'" :disabled="!heard" @click="done">다음</button>
      <button v-else class="btn pri" @click="restart">다시 확인</button>
    </template>
  </Modal>
</template>

<script setup>
// 브라우저별 마이크 허용 위치 안내
import { browser as BR } from '../lib/browser'
const browser = ['brave', 'whale', 'samsung', 'opera'].includes(BR) ? 'chrome' : BR // Chrome 계열은 Chrome과 같은 자리
const HOW = {
  chrome: '주소창 좌측의 자물쇠(사이트 정보) 아이콘을 누릅니다.',
  edge: '주소창 좌측의 자물쇠 아이콘 → 이 사이트에 대한 권한을 누릅니다.',
  firefox: '주소창 좌측의 마이크(줄 그어진) 아이콘을 누릅니다.',
  safari: 'Safari 메뉴 → 설정 → 웹사이트 → 마이크에서 이 사이트를 찾습니다.',
  inapp: '앱의 메뉴(⋯)에서 다른 브라우저로 열기를 누릅니다.',
}
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { openMic, listDevices, device } from '../lib/audio'
import Modal from './Modal.vue'
import Icon from './Icon.vue'

const props = defineProps({ keepInput: Boolean })
const emit = defineEmits(['close', 'done'])
const state = ref('wait'), stage = ref(''), problem = ref('')
const slow = ref(false)
let attempt = 0, timer, controller
const mics = ref([]), spks = ref([])
const micId = ref(device.micId || 'default'), spkId = ref(device.spkId)
const level = ref(0), heard = ref(false), played = ref(false), playing = ref(false)
let mic = null, raf = 0

async function restart() {
  stop()
  controller = new AbortController()
  const current = attempt
  slow.value = false
  playing.value = played.value = false
  heard.value = false
  level.value = 0
  state.value = 'wait'
  stage.value = '마이크 장치를 여는 중입니다.'
  const fail = message => {
    if (current !== attempt) return
    stop()
    problem.value = message
    state.value = 'error'
  }
  timer = setTimeout(() => { slow.value = true }, 10000)
  try {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      fail(browser === 'inapp' ? '이 앱 안의 브라우저는 마이크를 쓸 수 없습니다. Chrome · Edge · Safari로 열어 주세요.' : '마이크를 사용하려면 HTTPS 또는 localhost로 접속하세요.')
      return
    }
    // 이미 허용한 브라우저는 입력이 열리기 전에도 장치를 바꿀 수 있다.
    listDevices().then(ds => {
      if (current === attempt && ds.mics.some(d => d.deviceId)) mics.value = ds.mics
    }).catch(() => {})
    const opened = await openMic(micId.value, () => { if (current === attempt) stage.value = '마이크 연결됨 · 음량 측정 준비 중' }, controller.signal)
    if (current !== attempt) { opened.close(); return }
    mic = opened
    // Safari 등: 권한 창을 거치면 소리 처리가 '멈춤'으로 남아 resume 이 끝나지 않을 수 있음 → 기다리지 않고 진행(다음 클릭 때 다시 깨움)
    await Promise.race([mic.resume(), new Promise((r) => setTimeout(r, 800))])
    if (current !== attempt) return
    clearTimeout(timer)
    state.value = 'ok'
    const track = mic.stream.getAudioTracks()[0]
    micId.value = track.getSettings().deviceId || ''
    mics.value = [{ deviceId: micId.value, label: track.label }]
    listDevices().then(ds => {
      if (current !== attempt) return
      if (ds.mics.length) mics.value = ds.mics
      spks.value = ds.spks
      if (!spkId.value) spkId.value = ds.spks.find(d => d.deviceId === 'default')?.deviceId || ''
    }).catch(() => {})
    const tick = () => {
      level.value = mic.level()
      if (!playing.value && level.value > 0.04) heard.value = true
      raf = requestAnimationFrame(tick)
    }
    tick()
  } catch (e) {
    if (current !== attempt) return
    stop()
    problem.value = '마이크를 시작하지 못했습니다. (' + e.name + ')'
    state.value = e.name === 'NotAllowedError' || e.name === 'SecurityError' ? 'denied' : e.name === 'NotFoundError' ? 'nodevice' : 'error'
  }
}
function stop() { controller?.abort(); attempt++; clearTimeout(timer); cancelAnimationFrame(raf); mic?.close(); mic = null }
async function test() {
  if (!mic || playing.value) return
  const current = attempt
  playing.value = true
  played.value = false
  let deadline
  try {
    await Promise.race([
      mic.testSpeaker(spkId.value),
      new Promise((_, reject) => { deadline = setTimeout(() => reject(new Error()), 4000) }),
    ])
    if (current === attempt) played.value = true
  } catch {
    if (current !== attempt) return
    stop()
    problem.value = '스피커가 응답하지 않습니다. 장치를 확인한 뒤 다시 시도하세요.'
    state.value = 'error'
  } finally {
    clearTimeout(deadline)
    if (current === attempt) playing.value = false
  }
}
function done() {
  device.micId = micId.value
  device.spkId = spkId.value
  const checked = props.keepInput ? mic : null
  if (checked) {
    checked.disconnectMeter()
    mic = null
  }
  stop()
  emit('done', checked)
}
onMounted(restart)
onBeforeUnmount(stop)
</script>
