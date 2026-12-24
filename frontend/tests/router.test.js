import { afterEach, describe, expect, it, vi } from 'vitest'
import { reloadOnStaleChunk } from '../src/router/index.js'

describe('reloadOnStaleChunk', () => {
  afterEach(() => {
    sessionStorage.clear()
    vi.unstubAllGlobals()
  })

  it('loads the page afresh once when its chunk is gone, and not again', () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    const gone = new TypeError('Failed to fetch dynamically imported module: /assets/X.js')
    expect(reloadOnStaleChunk(gone, { fullPath: '/members' })).toBe(true)
    expect(assign).toHaveBeenCalledWith('/members')
    expect(reloadOnStaleChunk(gone, { fullPath: '/members' })).toBe(false)
    expect(assign).toHaveBeenCalledTimes(1)
  })

  it('may reload again after the page loaded once (the next deploy)', async () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    const { router } = await import('../src/router/index.js')
    const gone = new TypeError('Failed to fetch dynamically imported module: /assets/X.js')
    expect(reloadOnStaleChunk(gone, { fullPath: '/login' })).toBe(true)
    await router.push('/login')
    expect(reloadOnStaleChunk(gone, { fullPath: '/login' })).toBe(true)
    expect(assign).toHaveBeenCalledTimes(2)
  })

  it('leaves other errors alone', () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    expect(reloadOnStaleChunk(new Error('boom'), { fullPath: '/members' })).toBe(false)
    expect(assign).not.toHaveBeenCalled()
  })
})
