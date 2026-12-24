// Turns an audit event from GET /api/audit/ into one readable sentence.

/** One readable line per event, e.g. "alice changed dave from member to admin". */
export function describeEvent(event) {
  const who = event.actor || 'System'
  const what = event.target_repr
  switch (event.action) {
    case 'member.invited':
      return `${who} invited ${event.data.identifier} as ${event.data.role}`
    case 'invitation.revoked':
      return `${who} withdrew the invitation for ${event.data.identifier}`
    case 'member.joined':
      return event.data.via === 'invite_link'
        ? `${who} joined as ${event.data.role} through an invite link`
        : `${who} joined as ${event.data.role}`
    case 'invite_link.created':
      return `${who} made an invite link for ${event.data.role}s`
    case 'invite_link.revoked':
      return `${who} revoked an invite link for ${event.data.role}s, used ${event.data.uses} times`
    case 'member.role_changed':
      return `${who} changed ${what} from ${event.data.from} to ${event.data.to}`
    case 'member.removed':
      return `${who} removed ${what}`
    case 'member.left':
      return event.data.account_deleted
        ? `${who} deleted their account and left the tenant`
        : `${who} left the tenant`
    case 'theme.updated':
      return `${who} changed the theme (${Object.keys(event.data).join(', ')})`
    case 'project.created':
      return event.data.copied_from
        ? `${who} created project “${what}” as a copy of “${event.data.copied_from}”`
        : `${who} created project “${what}”`
    case 'project.trashed':
      return `${who} moved project “${event.data.name ?? what}” to the trash`
    case 'project.restored':
      return event.data.renamed_from
        ? `${who} restored project “${event.data.renamed_from}” from the trash as “${what}”`
        : `${who} restored project “${what}” from the trash`
    case 'project.updated':
      return `${who} changed project “${what}”: ${describeChanges(event.data.changes ?? {})}`
    case 'project.owner_changed':
      return `${who} handed project “${what}” from ${event.data.from ?? 'nobody'} to ${event.data.to}`
    case 'project.deleted':
      return event.data.from_trash
        ? `Project “${event.data.name ?? what}” was emptied from the trash`
        : `${who} deleted project “${event.data.name ?? what}” for good`
    case 'api_key.created':
      return `${who} created API key “${event.data.name}”${event.data.read_only ? ' (read only)' : ''}`
    case 'api_key.renamed':
      return `${who} renamed API key “${event.data.from}” to “${event.data.to}”`
    case 'api_key.revoked':
      return `${who} revoked ${event.data.owner}'s API key “${event.data.name}”`
    case 'webhook.created':
      return `${who} added a webhook to ${event.data.url}`
    case 'webhook.updated':
      if (Object.keys(event.data).length === 1 && 'is_active' in event.data)
        return `${who} turned the webhook to ${what} ${event.data.is_active ? 'on' : 'off'}`
      return `${who} changed the webhook to ${what} (${Object.keys(event.data).join(', ')})`
    case 'webhook.deleted':
      return `${who} removed the webhook to ${event.data.url}`
    case 'webhook.secret_rotated':
      return `${who} rotated the secret of the webhook to ${what}`
    case 'webhook.disabled':
      return `The webhook to ${event.data.url} turned off after ${event.data.failures} failed attempts`
    case 'tenant.plan_changed':
      return `${who} moved the tenant from the ${event.data.from} plan to ${event.data.to}`
    case 'tenant.two_factor_required':
      return `${who} made two-factor sign-in required for every member`
    case 'tenant.two_factor_optional':
      return `${who} made two-factor sign-in optional`
    case 'member.exported':
      return `${who} downloaded the member list as CSV`
    case 'project.exported':
      return `${who} downloaded the projects as CSV`
    case 'tenant.exported':
      return `${who} downloaded the tenant's data`
    case 'tenant.closed':
      return `${who} closed the tenant`
    default:
      return `${who}: ${event.action_label}`
  }
}

// "renamed it from “A” to “B”, set the status to done and cleared the due date"
function describeChanges(changes) {
  const parts = Object.entries(changes).map(([field, [before, after]]) => {
    if (field === 'name') return `renamed it from “${before}” to “${after}”`
    if (field === 'status') return `set the status to ${after} (was ${before})`
    if (field === 'due_on') {
      if (!after) return 'cleared the due date'
      return before
        ? `moved the due date to ${after} (was ${before})`
        : `set the due date to ${after}`
    }
    if (field === 'description')
      return after ? 'changed the description' : 'cleared the description'
    return `changed ${field}`
  })
  if (!parts.length) return 'changed nothing'
  if (parts.length === 1) return parts[0]
  return `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}`
}
