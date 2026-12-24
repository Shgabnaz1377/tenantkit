import { describe, expect, it } from 'vitest'
import { today } from '../src/util/download.js'

describe('today', () => {
  it('is the local date, not the UTC one', () => {
    // 23:30 local on Mar 3: in any zone west of UTC, toISOString() says Mar 4.
    expect(today(new Date(2026, 2, 3, 23, 30))).toBe('2026-03-03')
    expect(today(new Date(2026, 11, 31, 0, 5))).toBe('2026-12-31')
  })
})
