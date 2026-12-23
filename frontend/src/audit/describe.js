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
      return `${who} joined as ${event.data.role}`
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
      return `${who} created project “${what}”`
    case 'project.deleted':
      return `${who} deleted project “${event.data.name ?? what}”`
    case 'api_key.created':
      return `${who} created API key “${event.data.name}”${event.data.read_only ? ' (read only)' : ''}`
    case 'api_key.revoked':
      return `${who} revoked ${event.data.owner}'s API key “${event.data.name}”`
    case 'tenant.exported':
      return `${who} downloaded the tenant's data`
    case 'tenant.closed':
      return `${who} closed the tenant`
    default:
      return `${who}: ${event.action_label}`
  }
}
