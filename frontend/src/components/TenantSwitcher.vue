<script setup>
const props = defineProps({
  tenants: { type: Array, required: true },
  current: { type: String, default: null },
  disabled: { type: Boolean, default: false },
  // Without two-factor on, tenants that ask for it say so.
  twoFactor: { type: Boolean, default: true },
})
const emit = defineEmits(['switch'])

function needsCode(tenant) {
  return tenant.requires_two_factor && !props.twoFactor
}

function onChange(event) {
  emit('switch', event.target.value)
  // Show the tenant the session is in until the switch succeeds (the prop then
  // changes): a refused switch must not leave the other one showing.
  event.target.value = props.current
}
</script>

<template>
  <label class="switcher">
    <span class="switcher__label">Tenant</span>
    <select
      class="switcher__select"
      :value="current"
      :disabled="disabled || (current !== null && tenants.length < 2)"
      data-testid="tenant-switcher"
      @change="onChange"
    >
      <option v-if="current === null" :value="null" disabled>Choose a tenant</option>
      <option v-for="tenant in tenants" :key="tenant.slug" :value="tenant.slug">
        {{ tenant.name }} ({{ tenant.role }}{{ needsCode(tenant) ? ', needs two-factor' : '' }})
      </option>
    </select>
  </label>
</template>
