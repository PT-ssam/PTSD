<template>
  <div class="avatar-picker" :class="{ up }" @click.stop>
    <p v-if="loading" role="status">심사위원 프로필을 불러오는 중입니다.</p>
    <template v-else-if="failed">
      <p role="status">심사위원 프로필을 불러오지 못했습니다.</p>
      <button type="button" @click="reload">다시 시도</button>
    </template>
    <p v-else-if="!groups.size">고를 수 있는 심사위원 프로필이 없습니다.</p>
    <div v-for="[code, entries] in ordered" :key="code" class="ap-g" role="group" :aria-label="entries[0].genderName">
      <small>{{ short(entries[0].genderName) }}</small>
      <div class="options">
        <button v-for="avatar in entries" :key="avatar.avatarId" type="button"
          :aria-label="[avatar.genderName, avatar.ageGroup, avatar.avatarId].filter(Boolean).join(' ')"
          :aria-pressed="selected === avatar.avatarId" @click="$emit('select', avatar.avatarId)">
          <span v-html="faceSvg(avatar)" />
        </button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { faceSvg } from '../lib/panel'
import { usePersonaOptions } from '../lib/personaOptions'

defineProps({ selected: String, up: Boolean }) // up: 위로 열기
defineEmits(['select'])
const { groups, loading, failed, reload } = usePersonaOptions()
// 남 → 여 순서, 이름은 '남' · '여'로 짧게 (서버 이름이 '남성' · '여성'이어도)
const short = (name = '') => (name.startsWith('남') ? '남' : name.startsWith('여') ? '여' : name)
const rank = (name = '') => (name.startsWith('남') ? 0 : name.startsWith('여') ? 1 : 2)
const ordered = computed(() => [...groups.value].sort((a, b) => rank(a[1][0].genderName) - rank(b[1][0].genderName)))
</script>

<style scoped>
.avatar-picker { position: absolute; z-index: 30; top: 50px; left: 0; width: max-content; max-width: min(30rem, 78vw); max-height: 50vh; overflow: auto; padding: 12px; background: var(--card); border: 1px solid var(--line2); border-radius: 12px }
.avatar-picker.up { top: auto; bottom: 50px }
.ap-g + .ap-g { margin-top: 14px } /* 남 · 여 묶음 사이 */
.ap-g small { display: block; margin-bottom: 6px; font-size: 12px; font-weight: 700; color: var(--ink2) }
.options { display: flex; flex-wrap: wrap; gap: 6px }
.options button { width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 11px; overflow: hidden; background: var(--seg); cursor: pointer }
.options button:hover, .options button[aria-pressed=true] { border-color: var(--pri) }
.options span, .options :deep(svg) { display: block; width: 100%; height: 100% }
</style>
