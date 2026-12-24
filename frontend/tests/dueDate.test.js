import { describe, expect, it } from 'vitest'
import { daysUntil, dueWords, formatDay } from '../src/util/dueDate.js'

// Noon, so no time-zone edge moves the day.
const now = new Date(2027, 2, 15, 12)

describe('dueDate', () => {
  it('counts whole local days', () => {
    expect(daysUntil('2027-03-15', now)).toBe(0)
    expect(daysUntil('2027-03-16', now)).toBe(1)
    expect(daysUntil('2027-03-14', now)).toBe(-1)
    expect(daysUntil('2027-04-15', now)).toBe(31) // Across a DST change too.
  })

  it('shows the year only when it is not this one', () => {
    expect(formatDay('2027-03-31', now)).not.toMatch(/2027/)
    expect(formatDay('2028-01-02', now)).toMatch(/2028/)
  })

  it('words', () => {
    expect(dueWords('2027-03-15', now)).toBe('due today')
    expect(dueWords('2027-03-16', now)).toBe('due tomorrow')
    expect(dueWords('2027-03-20', now)).toBe(`due ${formatDay('2027-03-20', now)}`)
    expect(dueWords('2027-03-10', now)).toBe(`was due ${formatDay('2027-03-10', now)}`)
  })
})
