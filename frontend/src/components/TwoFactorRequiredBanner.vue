<script setup>
import { computed } from 'vue'
import { tenantsNeedingTwoFactor } from '../auth/session.js'

const waiting = computed(() => tenantsNeedingTwoFactor())

function names(tenants) {
  const list = tenants.map((t) => t.name)
  return list.length < 3 ? list.join(' and ') : `${list.slice(0, -1).join(', ')} and ${list.at(-1)}`
}
</script>

<template>
  <div v-if="waiting.length" class="banner" role="status" data-testid="two-factor-required">
    <span>
      {{ names(waiting) }} {{ waiting.length === 1 ? 'asks' : 'ask' }} every member to use
      two-factor sign-in. Turn it on to open {{ waiting.length === 1 ? 'it' : 'them' }}.
    </span>
    <RouterLink class="button button--ghost button--small" :to="{ name: 'account' }">
      Turn it on
    </RouterLink>
  </div>
</template>
