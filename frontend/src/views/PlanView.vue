<script setup>
import { onMounted, ref, watch } from 'vue'
import { currentMembership, getPlan, session } from '../auth/session.js'

const plan = ref(null)
const error = ref('')

const RESOURCES = [
  { key: 'members', label: 'Members', note: 'Pending invitations take a seat too.' },
  { key: 'projects', label: 'Projects', note: 'Archived projects count.' },
  { key: 'webhooks', label: 'Webhooks', note: '' },
]

async function load() {
  error.value = ''
  const tenant = session.tenant
  try {
    const found = await getPlan()
    // An answer for a tenant the session has since left: drop it (a newer load runs).
    if (tenant === session.tenant) plan.value = found
  } catch (e) {
    if (tenant === session.tenant) error.value = e.message
  }
}

onMounted(load)
watch(
  () => session.tenant,
  () => {
    plan.value = null // Not the old tenant's usage under the new one's name.
    load()
  },
)

function summary({ used, limit }) {
  if (limit === null) return `${used} (no limit)`
  return `${used} of ${limit}`
}

const full = ({ used, limit }) => limit !== null && used >= limit
</script>

<template>
  <section class="card">
    <h1>Plan</h1>
    <p v-if="error" class="alert" role="alert">{{ error }}</p>
    <template v-if="plan">
      <p>
        {{ currentMembership()?.name }} is on the <strong>{{ plan.label }}</strong> plan. Plans are
        changed by whoever runs this service: ask them for a bigger one.
      </p>
      <ul class="usage" data-testid="usage">
        <li v-for="resource in RESOURCES" :key="resource.key" class="usage__item">
          <div class="usage__head">
            <strong :id="`usage-${resource.key}`">{{ resource.label }}</strong>
            <span>{{ summary(plan.usage[resource.key]) }}</span>
          </div>
          <progress
            v-if="plan.usage[resource.key].limit !== null"
            :aria-labelledby="`usage-${resource.key}`"
            :max="Math.max(plan.usage[resource.key].limit, 1)"
            :value="Math.min(plan.usage[resource.key].used, plan.usage[resource.key].limit)"
          ></progress>
          <p v-if="full(plan.usage[resource.key])" class="field-error">
            {{
              plan.usage[resource.key].used > plan.usage[resource.key].limit
                ? 'Over the limit: nothing was removed, but no more can be added.'
                : 'Limit reached: no more can be added.'
            }}
          </p>
          <p v-if="resource.note" class="muted small">{{ resource.note }}</p>
        </li>
      </ul>
    </template>
  </section>
</template>
