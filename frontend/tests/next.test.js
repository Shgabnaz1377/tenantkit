import { describe, expect, it } from 'vitest'
import { safeNext } from '../src/util/next.js'

describe('safeNext', () => {
  it.each([
    ['/join?token=abc', '/join?token=abc'],
    ['/projects', '/projects'],
    ['//evil.example', null],
    ['/\\evil.example', null],
    ['https://evil.example', null],
    ['projects', null],
    [undefined, null],
    [['/a'], null],
  ])('%s', (value, expected) => {
    expect(safeNext(value)).toBe(expected)
  })
})
