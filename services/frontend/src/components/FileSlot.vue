<template>
  <div class="slot" :class="{ bad: errs.length }" @dragover.prevent="drag = canAdd" @dragleave="drag = false" @drop.prevent="onDrop">
    <div class="slh">
      {{ def.name }}<em v-if="def.req">*</em><i v-if="def.hint">{{ def.hint }}</i>
      <small v-if="def.multi" class="cnt">{{ files.length }}/{{ def.max }} · {{ def.req ? '필수' : '선택' }}</small>
      <span v-if="def.multi && files.length && !full && canAdd" class="more" @click="pick"><Icon n="plus" :s="13" :w="2.2" />파일 추가</span>
      <!-- 개수 초과 안내는 머리줄에 (칸 높이가 늘지 않게) -->
      <small v-if="note" class="noteh">{{ note }}</small>
    </div>
    <div v-if="!files.length" class="se" :class="{ drag: drag && canAdd, 'add-locked': !canAdd }" @click="pick">
      <template v-if="canAdd"><Icon n="upload" :s="16" />끌어 놓거나 눌러서 올리기</template>
      <template v-else>등록된 파일 없음</template>
    </div>
    <div v-else class="sfs">
      <div v-for="(f, i) in files" :key="f.name + i" class="sf" :class="{ fail: f.upErr || f.analysisFailed }">
        <span class="fi" :class="{ okf: !f.err && !f.upErr && !f.analysisFailed && !fileLocked(f) }"><Icon n="file" :s="18" /></span>
        <div class="sfn"><b :title="f.name">{{ f.name }}</b>
          <small>{{ f.meta }}<template v-if="f.analysisFailed"> · 분석 실패</template><template v-else-if="f.state === 'reselect'"> · 업로드 미완료</template><template v-else-if="f.state === 'up'"> · 올리는 중</template><template v-else-if="f.state === 'done' && !fileLocked(f)"> · 올림</template></small></div>
        <button v-if="canAdd && !fileLocked(f) && f.fileId && ['reselect', 'fail'].includes(f.state)" type="button" class="retry-file" @click="pick(f)">원본 다시 선택</button>
        <!-- 상태 아이콘: 올리는 중(빙글) · 올리기 실패(주황 경고) · 형식 오류(빨강 x) · 정상(초록 체크). 회색 x 는 '빼기' 버튼 -->
        <span class="st" :class="{ lk: fileLocked(f), okf: !f.err && !f.upErr && !f.analysisFailed && !fileLocked(f), warn: f.upErr || f.analysisFailed }">
          <Icon v-if="fileLocked(f)" n="lock" :s="16" /><i v-else-if="f.state === 'up'" class="spin" /><Icon v-else-if="f.analysisFailed || f.upErr || f.state === 'reselect'" n="alert" :s="17" /><Icon v-else-if="f.err" n="x" :s="16" :w="2.2" /><Icon v-else n="ccheck" :s="18" />
        </span>
        <button v-if="!fileLocked(f) && f.state !== 'up'" type="button" class="x2" :aria-label="`${f.name} 빼기`" @click="enqueue(() => remove(f))"><Icon n="x" :s="16" /></button>
      </div>
    </div>
    <p v-for="(e, i) in errs" :key="i" class="em" style="white-space:pre-line">{{ e }}</p>
    <input ref="inp" type="file" :multiple="def.multi" :disabled="!canAdd" @change="onPick" />
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { check } from '../lib/files'
import Icon from './Icon.vue'

// beforeRemove(item): 이미 서버에 올라간 파일을 뺄 때 부모가 서버에서 취소. false 를 돌려주면 빼지 않음
const props = defineProps({ def: Object, modelValue: Array, lock: Boolean, addLocked: Boolean, canRemove: Function, beforeRemove: Function })
const emit = defineEmits(['update:modelValue', 'pending'])
const inp = ref(null)
const drag = ref(false)
const files = computed(() => props.modelValue || [])
const fileLocked = f => props.lock || f.lockedDuringRepair === true || props.canRemove?.(f) === false
const canAdd = computed(() => !props.lock && !props.addLocked &&
  (props.def.multi || !files.value[0] || !fileLocked(files.value[0])))
// 칸 아래 오류는 형식 · 크기 오류와 개수 초과만 (올리기 실패 이유는 파일 줄과 창 위 안내에 짧게)
const note = ref('')
const errs = computed(() => [...new Set(files.value.map((f) => f.err || (f.state === 'reselect' && (f.upErr || '업로드가 끝나지 않았습니다. 같은 원본을 다시 선택하거나 파일을 빼 주세요.'))).filter(Boolean))])
const full = computed(() => !!props.def.max && files.value.length >= props.def.max)

let retryRow = null
function pick(row) {
  retryRow = files.value.includes(row) ? row : null
  if (canAdd.value && (retryRow ? !fileLocked(retryRow) : !full.value)) inp.value.click()
}
let queue = Promise.resolve()
let pending = 0
function enqueue(action) {
  pending++
  emit('pending', true)
  queue = queue.then(action).catch(() => {
    note.value = '파일을 처리하지 못했습니다. 다시 시도해 주세요.'
  }).finally(() => {
    if (--pending === 0) emit('pending', false)
  })
  return queue
}
async function add(list, target) {
  if (!canAdd.value || !list.length) return
  note.value = ''
  // 같은 이름 · 크기의 파일은 한 번만 (서버도 같은 파일을 하나로 봄)
  const same = (a, b) => a.name === b.name && (a.file?.size ?? a.size) === (b.file?.size ?? b.size)
  const remaining = []
  let rows = [...files.value]
  for (const file of list) {
    const row = target || rows.find(x => x.state === 'reselect' && same(x, file))
    if (!row) { remaining.push(file); continue }
    if (!rows.includes(row) || fileLocked(row)) return
    if (file.size !== row.size || file.name.split('.').pop().toLowerCase() !== row.name.split('.').pop().toLowerCase()) {
      note.value = '미완료 파일과 같은 원본을 선택해 주세요.'
      return
    }
    const checked = await check(file)
    if (checked.err) { note.value = checked.err; return }
    rows[rows.indexOf(row)] = { ...row, file, state: 'selected', upErr: null }
    if (target) break
  }
  if (rows.some((row, i) => row !== files.value[i])) emit('update:modelValue', rows)
  if (!props.def.multi && rows.some(row => row.state === 'reselect')) {
    if (remaining.length) note.value = '같은 원본을 다시 선택하거나 미완료 파일을 빼 주세요.'
    return
  }
  const fresh = remaining.filter((f, i, arr) => arr.findIndex((g) => same(g, f)) === i && !rows.some((x) => (x.file || x.size != null ? same(x, f) : x.name === f.name)))  // 다시 열어 복원한 줄은 이름으로 비교
  if (!fresh.length) return
  let picked = fresh
  if (props.def.max && props.def.multi) {
    const room = props.def.max - files.value.length
    if (picked.length > room) note.value = `최대 ${props.def.max}개까지 올릴 수 있습니다.`
    picked = picked.slice(0, Math.max(0, room))
    if (!picked.length) return
  }
  const checked = await Promise.all(picked.map(check))
  if (props.def.multi) return emit('update:modelValue', [...rows, ...checked])
  // 한 파일만 받는 칸: 이미 서버에 올라간 파일이 있으면 먼저 취소 (그대로 두면 새 파일이 '이미 등록됨'으로 거절됨)
  const old = files.value[0]
  if (old && fileLocked(old)) return
  if (old?.fileId && props.beforeRemove && (await props.beforeRemove(old)) === false) return
  emit('update:modelValue', checked.slice(0, 1))
}
function onPick(e) { const list = [...e.target.files]; const row = retryRow; retryRow = null; if (canAdd.value) enqueue(() => add(list, row)); e.target.value = '' }
function onDrop(e) {
  drag.value = false
  if (!canAdd.value) return
  const list = [...e.dataTransfer.files]
  enqueue(() => add(list))
}
async function remove(f) {
  note.value = ''
  if (fileLocked(f) || !files.value.includes(f)) return
  if (props.beforeRemove && f.fileId && (await props.beforeRemove(f)) === false) return
  emit('update:modelValue', files.value.filter((x) => x !== f))
}
</script>

<style scoped>
.se.add-locked { cursor: default }
.sf button.x2 { background: none; border: 0; padding: 0 }
.retry-file { flex: none; color: var(--pri); cursor: pointer }
.st .spin { width: 16px; height: 16px; border-width: 2px }
/* 상태 아이콘(체크 · 경고)을 빼기 x 와 같은 높이에: 다른 화면의 .st(단계 목록) 아래 여백 · 세로줄이 여기 붙지 않게 */
.sf .st { padding-bottom: 0; gap: 0; align-items: center }
.sf .st::before { display: none }
/* 칸 높이: 처음엔 네 칸 모두 같은 높이(파일 한 줄 = 빈 칸의 올리기 영역). RFP · 참고자료는 파일이 늘면 그 칸만 2줄까지 커지고
   (창 아래 남는 자리를 씀), 3개째부터는 그 칸 안에서 스크롤. 옆 칸은 따라 커지지 않음 */
.sfs { max-height: 110px; overflow-y: auto; scroll-snap-type: y mandatory; overscroll-behavior: contain; scrollbar-width: thin }
.sfs .sf { flex: none; height: 52px; padding-top: 0; padding-bottom: 0; box-sizing: border-box; scroll-snap-align: start }
.sfn b, .sfn small { line-height: 1.35 }
.noteh { margin-left: auto; font-size: 11.5px; font-weight: 700; color: #d97706 }
.cnt { margin-left: 6px; font-size: 11.5px; font-weight: 700; color: var(--ink4) }
.slot .sf .st.warn { color: #d97706 } /* 올리기 실패: 주황 경고 (빼기 버튼의 회색 x 와 구분) */
.sf.fail { border-color: rgba(217, 119, 6, .45) }
.em { overflow-wrap: anywhere }
</style>
