// What a notification says, and where it leads. The server sends facts (kind,
// actor, tenant, data); the words live here, like the activity log's.
import { dueWords } from './dueDate.js'

export function describeNotification(item, now = new Date()) {
  const who = item.actor || 'Someone'
  const where = item.tenant?.name ?? 'a tenant'
  switch (item.kind) {
    case 'mention':
      return `${who} mentioned you on ${item.data.project_name} in ${where}`
    case 'invitation':
      return `${who} invited you to ${where} as ${item.data.role}`
    case 'role_changed':
      return `${who} made you ${item.data.to} in ${where} (was ${item.data.from})`
    case 'project_assigned':
      return `${who} gave you ${item.data.project_name} to own in ${where}`
    case 'project_due': {
      // The date as it is now: it may have moved, or passed, since the reminder.
      const when = item.data.due_on ? dueWords(item.data.due_on) : 'no longer has a due date'
      const verb = when.startsWith('due') ? 'is ' : ''
      return `${item.data.project_name} ${verb}${when} in ${where}`
    }
    case 'api_key_expiring': {
      const at = item.data.expires_at ? new Date(item.data.expires_at) : null
      const when = at ? at.toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) : ''
      const verb = at && at <= now ? 'expired' : 'expires'
      return `Your API key "${item.data.name}" ${verb} ${when} in ${where}`.trimEnd()
    }
    default:
      return `${who}: ${item.kind}`
  }
}

/** The page a notification opens; null when it has nowhere to go. */
export function targetOf(item) {
  switch (item.kind) {
    case 'mention':
      return { name: 'projects', query: { comments: String(item.data.project) } }
    case 'invitation':
      return { name: 'tenants' }
    case 'role_changed':
      return { name: 'members' }
    case 'project_assigned':
      return { name: 'projects', query: { comments: String(item.data.project) } }
    case 'api_key_expiring':
      return { name: 'api-keys' }
    case 'project_due':
      return { name: 'projects', query: { due: item.data.is_overdue ? 'overdue' : 'soon' } }
    default:
      return null
  }
}

/** Whether opening it means first moving into its tenant (invitations: not yet a member). */
export function needsTenant(item) {
  return item.kind !== 'invitation' && Boolean(item.tenant)
}
