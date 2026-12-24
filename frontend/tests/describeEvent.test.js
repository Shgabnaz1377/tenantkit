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
    [
      'tenant.plan_changed',
      { from: 'free', to: 'team' },
      'alice moved the tenant from the free plan to team',
    ],
    ['api_key.created', { name: 'CI', read_only: true }, 'alice created API key “CI” (read only)'],
    ['api_key.revoked', { name: 'CI', owner: 'bob' }, "alice revoked bob's API key “CI”"],
    ['webhook.created', { url: 'https://x.test/' }, 'alice added a webhook to https://x.test/'],
    ['webhook.updated', { is_active: false }, 'alice turned the webhook to dave off'],
    [
      'webhook.updated',
      { url: 'u', events: [] },
      'alice changed the webhook to dave (url, events)',
    ],
    ['webhook.deleted', { url: 'https://x.test/' }, 'alice removed the webhook to https://x.test/'],
    ['webhook.secret_rotated', {}, 'alice rotated the secret of the webhook to dave'],
    [
      'webhook.disabled',
      { url: 'https://x.test/', failures: 30 },
      'The webhook to https://x.test/ turned off after 30 failed attempts',
    ],
    [
      'theme.updated',
      { primary_color: {}, logo_url: {} },
      'alice changed the theme (primary_color, logo_url)',
    ],
    ['project.deleted', { name: 'Roadmap' }, 'alice deleted project “Roadmap” for good'],
    [
      'project.deleted',
      { name: 'Roadmap', from_trash: true },
      'Project “Roadmap” was emptied from the trash',
    ],
    ['project.trashed', { name: 'Roadmap' }, 'alice moved project “Roadmap” to the trash'],
    [
      'project.created',
      { copied_from: 'Apollo', copied_from_id: 3 },
      'alice created project “dave” as a copy of “Apollo”',
    ],
    ['project.exported', { status: 'done' }, 'alice downloaded the projects as CSV'],
    ['member.exported', {}, 'alice downloaded the member list as CSV'],
    ['project.restored', {}, 'alice restored project “dave” from the trash'],
    [
      'project.restored',
      { renamed_from: 'Old' },
      'alice restored project “Old” from the trash as “dave”',
    ],
    [
      'project.updated',
      { changes: { name: ['Old', 'dave'] } },
      'alice changed project “dave”: renamed it from “Old” to “dave”',
    ],
    [
      'project.updated',
      { changes: { status: ['active', 'done'], due_on: [null, '2027-03-31'] } },
      'alice changed project “dave”: set the status to done (was active) and set the due date to 2027-03-31',
    ],
    [
      'project.updated',
      {
        changes: {
          description: ['a', ''],
          due_on: ['2027-03-31', '2027-04-02'],
          status: ['done', 'active'],
        },
      },
      'alice changed project “dave”: cleared the description, moved the due date to 2027-04-02 (was 2027-03-31) and set the status to active (was done)',
    ],
    [
      'project.updated',
      { changes: { due_on: ['2027-03-31', null], description: ['', 'b'] } },
      'alice changed project “dave”: cleared the due date and changed the description',
    ],
    [
      'project.owner_changed',
      { from: 'alice', to: 'erin' },
      'alice handed project “dave” from alice to erin',
    ],
    [
      'project.owner_changed',
      { from: null, to: 'erin' },
      'alice handed project “dave” from nobody to erin',
    ],
  ])('%s', (action, data, expected) => {
    expect(describeEvent({ ...base, action, data })).toBe(expected)
  })

  it('falls back to the label and to "System" without an actor', () => {
    expect(describeEvent({ ...base, actor: '', action: 'future.thing' })).toBe('System: Something')
  })
})
