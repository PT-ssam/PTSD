<template>
  <Modal title="마이크 · 스피커 점검" sub="시작 전에 소리가 잘 들어오고 나가는지 확인합니다." icon="mic" :width="560" @close="emit('close')">
    <template v-if="state === 'denied'">
      <div class="badbar"><Icon n="micoff" :s="16" />브라우저에서 마이크 사용이 차단되어 있습니다.</div>
      <ol class="howto"><li><b>1</b>주소창 왼쪽의 자물쇠 아이콘을 누릅니다.</li><li><b>2</b>마이크를 <em>허용</em>으로 바꿉니다.</li><li><b>3</b>아래 <em>다시 확인</em>을 누릅니다.</li></ol>
    </template>
    <template v-else-if="state === 'wait'">
      <div class="rcn"><i class="spin" />마이크 사용 허용을 기다리고 있습니다.</div>
      <p class="note2">브라우저 주소창 아래에 뜬 알림에서 마이크 사용을 허용해 주세요.</p>
    </template>
    <template v-else-if="state === 'nodevice'">
      <div class="badbar"><Icon n="micoff" :s="16" />연결된 마이크를 찾지 못했습니다.</div>
      <p class="note2">마이크나 헤드셋을 연결한 뒤 다시 확인을 눌러 주세요.</p>
    </template>
    <template v-else>
      <span class="lab">마이크</span>
      <label class="fld"><select v-model="micId" @change="restart"><option v-for="d in mics" :key="d.deviceId" :value="d.deviceId">{{ d.label || '기본 마이크' }}</option></select><span class="r"><Icon n="down" :s="15" /></span></label>
      <div style="display:flex;align-items:center;gap:12px;margin:12px 0 18px">
        <div class="lv"><i v-for="i in 24" :key="i" :class="{ on: i <= Math.round(level * 24) }" /></div>
        <span v-if="heard" class="bdg ok"><Icon n="check" :s="12" :w="2.4" />소리가 들어옵니다.</span>
        <span v-else class="bdg">말해 보세요</span>
      </div>
      <span class="lab">스피커</span>
      <label class="fld"><select v-model="spkId"><option v-for="d in spks" :key="d.deviceId" :value="d.deviceId">{{ d.label || '기본 스피커' }}</option><option v-if="!spks.length" value="">기본 스피커</option></select><span class="r"><Icon n="down" :s="15" /></span></label>
      <div style="display:flex;align-items:center;gap:12px;margin-top:12px">
        <button class="btn" @click="test"><Icon n="spk" :s="15" />테스트 소리 재생</button>
        <span v-if="played" class="bdg ok"><Icon n="check" :s="12" :w="2.4" />들렸습니다.</span>
      </div>
    </template>
    <template #foot>
      <span class="h" />
      <button class="btn" @click="emit('close')">취소</button>
      <button v-if="state === 'ok' || state === 'wait'" class="btn" :class="heard ? 'pri' : 'off'" :disabled="!heard" @click="done">다음</button>
      <button v-else class="btn pri" @click="restart">다시 확인</button>
    </template>
  </Modal>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { openMic, listDevices, playTest, device } from '../lib/audio'
import Modal from './Modal.vue'
import Icon from './Icon.vue'

const emit = defineEmits(['close', 'done'])
const state = ref('wait')
const mics = ref([]), spks = ref([])
const micId = ref(device.micId), spkId = ref(device.spkId)
const level = ref(0), heard = ref(false), played = ref(false)
let mic = null, raf = 0

async function restart() {
  stop()
  try {
    mic = await openMic(micId.value)
    const ds = await listDevices()
    mics.value = ds.mics; spks.value = ds.spks
    if (!micId.value) micId.value = mic.stream.getAudioTracks()[0]?.getSettings().deviceId || ds.mics[0]?.deviceId || ''
    if (!spkId.value) spkId.value = ds.spks[0]?.deviceId || ''
    state.value = 'ok'
    const tick = () => {
      level.value = mic.level()
      if (level.value > 0.12) heard.value = true
      raf = requestAnimationFrame(tick)
    }
    tick()
  } catch (e) {
    state.value = e.name === 'NotAllowedError' || e.name === 'SecurityError' ? 'denied' : 'nodevice'
  }
}
function stop() { cancelAnimationFrame(raf); mic?.close(); mic = null }
function test() { playTest(); played.value = true }
function done() { device.micId = micId.value; device.spkId = spkId.value; stop(); emit('done') }
onMounted(restart)
onBeforeUnmount(stop)
</script>
