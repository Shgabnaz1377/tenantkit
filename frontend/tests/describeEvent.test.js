import { describe, expect, it } from 'vitest'
import { describeEvent } from '../src/audit/describe.js'

const base = { actor: 'alice', target_repr: 'dave', data: {}, action_label: 'Something' }

describe('describeEvent', () => {
  it.each([
    ['member.added', { role: 'admin' }, 'alice added dave as admin'],
    [
      'member.role_changed',
      { from: 'member', to: 'admin' },
      'alice changed dave from member to admin',
    ],
    ['member.removed', {}, 'alice removed dave'],
    ['member.left', {}, 'alice left the tenant'],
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
