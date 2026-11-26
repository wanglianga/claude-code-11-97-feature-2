<template>
  <span v-if="!b" class="muted">未表决</span>
  <span v-else style="white-space:nowrap">
    <span v-if="b.status === 'active'">
      <span class="tag" :class="b.choice === 'approve' ? 'tag-green' : 'tag-red'">
        {{ b.choice === 'approve' ? '赞成' : '反对' }}
      </span>
      <span class="tag" :class="b.capacity === 'proxy' ? 'tag-purple' : 'tag-blue'" style="margin-left:4px">
        {{ b.capacity === 'proxy' ? '代理' : '本人' }}
      </span>
    </span>
    <span v-else class="tag" :class="tag(BALLOT_STATUS, b.status).cls">{{ tag(BALLOT_STATUS, b.status).text }}</span>
  </span>
</template>

<script setup>
import { BALLOT_STATUS, tag } from '../../labels'
defineProps({ ballot: Object })
</script>
