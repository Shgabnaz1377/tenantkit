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

describe('due reminders', () => {
  const iso = (offset) => {
    const d = new Date()
    d.setDate(d.getDate() + offset)
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
  }
  const due = (data) => ({ kind: 'project_due', actor: '', tenant: acme, data })

  it('says when, as the date is now', () => {
    const base = { project: 7, project_name: 'Apollo' }
    expect(describeNotification(due({ ...base, due_on: iso(1) }))).toBe(
      'Apollo is due tomorrow in Acme',
    )
    expect(describeNotification(due({ ...base, due_on: iso(0) }))).toBe(
      'Apollo is due today in Acme',
    )
    expect(describeNotification(due({ ...base, due_on: iso(-3), is_overdue: true }))).toMatch(
      /^Apollo was due \w+ \d+(, \d{4})? in Acme$/,
    )
    expect(describeNotification(due({ ...base, due_on: null }))).toBe(
      'Apollo no longer has a due date in Acme',
    )
  })

  it('opens the projects due soon, or overdue ones', () => {
    expect(targetOf(due({ is_overdue: false }))).toEqual({
      name: 'projects',
      query: { due: 'soon' },
    })
    expect(targetOf(due({ is_overdue: true }))).toEqual({
      name: 'projects',
      query: { due: 'overdue' },
    })
    expect(needsTenant(due({}))).toBe(true)
  })
})

describe('a project given to you', () => {
  const item = {
    kind: 'project_assigned',
    actor: 'alice',
    tenant: acme,
    data: { project: 7, project_name: 'Apollo', from: 'alice' },
  }
  it('says who gave it, and opens it', () => {
    expect(describeNotification(item)).toBe('alice gave you Apollo to own in Acme')
    expect(targetOf(item)).toEqual({ name: 'projects', query: { comments: '7' } })
  })
})

describe('an API key that expires soon', () => {
  const now = new Date('2027-03-01T12:00:00Z')
  const item = (expires_at) => ({
    kind: 'api_key_expiring',
    actor: '',
    tenant: acme,
    data: { name: 'CI deploy', expires_at },
  })
  const day = (iso) =>
    new Date(iso).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })

  it('names the key, the day and the tenant, and leads to the API keys page', () => {
    const soon = '2027-03-05T09:00:00Z'
    expect(describeNotification(item(soon), now)).toBe(
      `Your API key "CI deploy" expires ${day(soon)} in Acme`,
    )
    expect(targetOf(item(soon))).toEqual({ name: 'api-keys' })
    expect(needsTenant(item(soon))).toBe(true)
  })

  it('says expired once the day has passed', () => {
    const past = '2027-02-27T09:00:00Z'
    expect(describeNotification(item(past), now)).toBe(
      `Your API key "CI deploy" expired ${day(past)} in Acme`,
    )
  })
})
