<!-- 가운데 아이콘이 있는 확인 모달 -->
<template>
  <Teleport to="body">
    <div class="dim" :class="{ swap }" @click="dismissable && emit('cancel')" />
    <div class="modal" :class="{ swap }" :style="{ width: width + 'px' }" role="dialog" aria-modal="true">
      <div class="cm">
        <div class="cmi" :class="tone"><Icon :n="icon" :s="24" :w="icon === 'check' ? 2.4 : 1.8" /></div>
        <h2>{{ title }}</h2>
        <slot />
        <div class="ma">
          <button v-if="cancel" class="btn grow" @click="emit('cancel')">{{ cancel }}</button>
          <button v-if="alt" class="btn grow" @click="emit('alt')">{{ alt }}</button>
          <button v-if="ok" :disabled="okDisabled" class="btn grow" :class="tone === 'red' && danger ? 'redf' : 'pri'" @click="emit('ok')">{{ ok }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { onBeforeUnmount } from 'vue'
import Icon from './Icon.vue'
import { modalOpened, markModalClose } from '../lib/modalSwap'
const swap = modalOpened()
onBeforeUnmount(markModalClose)
defineProps({
  title: String, icon: { type: String, default: 'info' }, tone: { type: String, default: '' }, ok: String, cancel: String, alt: String,
  width: { type: Number, default: 440 }, danger: Boolean, okDisabled: Boolean, dismissable: { type: Boolean, default: true },
})
const emit = defineEmits(['ok', 'cancel', 'alt'])
</script>
