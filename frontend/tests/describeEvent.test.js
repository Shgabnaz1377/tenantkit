import { describe, expect, it } from 'vitest'
import { describeEvent } from '../src/audit/describe.js'

const base = { actor: 'alice', target_repr: 'dave', data: {}, action_label: 'Something' }

describe('describeEvent', () => {
  it.each([
    [
      'member.invited',
      { identifier: 'erin@x.io', role: 'admin' },
      'alice invited erin@x.io as admin',
    ],
    [
      'invitation.revoked',
      { identifier: 'erin@x.io' },
      'alice withdrew the invitation for erin@x.io',
    ],
    ['member.joined', { role: 'member' }, 'alice joined as member'],
    [
      'member.role_changed',
      { from: 'member', to: 'admin' },
      'alice changed dave from member to admin',
    ],
    ['member.removed', {}, 'alice removed dave'],
    ['member.left', {}, 'alice left the tenant'],
    ['member.left', { account_deleted: true }, 'alice deleted their account and left the tenant'],
    ['tenant.closed', {}, 'alice closed the tenant'],
    ['tenant.exported', {}, "alice downloaded the tenant's data"],
    ['api_key.created', { name: 'CI', read_only: true }, 'alice created API key “CI” (read only)'],
    ['api_key.revoked', { name: 'CI', owner: 'bob' }, "alice revoked bob's API key “CI”"],
    [
      'theme.updated',
      { primary_color: {}, logo_url: {} },
      'alice changed the theme (primary_color, logo_url)',
    ],
    ['project.deleted', { name: 'Roadmap' }, 'alice deleted project “Roadmap”'],
  ])('%s', (action, data, expected) => {
    expect(describeEvent({ ...base, action, data })).toBe(expected)
  })

  it('falls back to the label and to "System" without an actor', () => {
    expect(describeEvent({ ...base, actor: '', action: 'future.thing' })).toBe('System: Something')
  })
})
