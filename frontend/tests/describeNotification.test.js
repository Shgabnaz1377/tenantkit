import { describe, expect, it } from 'vitest'
import { describeNotification, needsTenant, targetOf } from '../src/util/describeNotification.js'

const acme = { slug: 'acme', name: 'Acme' }
const mention = {
  kind: 'mention',
  actor: 'alice',
  tenant: acme,
  data: { project: 7, project_name: 'Apollo', excerpt: '@dave look' },
}

describe('describeNotification', () => {
  it('says what happened', () => {
    expect(describeNotification(mention)).toBe('alice mentioned you on Apollo in Acme')
    expect(
      describeNotification({
        kind: 'invitation',
        actor: 'alice',
        tenant: acme,
        data: { role: 'admin' },
      }),
    ).toBe('alice invited you to Acme as admin')
    expect(
      describeNotification({
        kind: 'role_changed',
        actor: '',
        tenant: acme,
        data: { from: 'member', to: 'admin' },
      }),
    ).toBe('Someone made you admin in Acme (was member)')
    expect(describeNotification({ kind: 'new_thing', actor: 'bob', data: {} })).toBe(
      'bob: new_thing',
    )
  })

  it('knows where each leads, and whether its tenant must be entered first', () => {
    expect(targetOf(mention)).toEqual({ name: 'projects', query: { comments: '7' } })
    expect(needsTenant(mention)).toBe(true)
    const invitation = { kind: 'invitation', tenant: acme, data: {} }
    expect(targetOf(invitation)).toEqual({ name: 'tenants' })
    expect(needsTenant(invitation)).toBe(false)
    expect(targetOf({ kind: 'role_changed', tenant: acme, data: {} })).toEqual({ name: 'members' })
    expect(targetOf({ kind: 'other', data: {} })).toBeNull()
  })
})
