import { describe, expect, it } from 'vitest'
import { canMention, insertMention, mentionAt, suggest } from '../src/util/mentions.js'

describe('mentionAt', () => {
  it('finds the @name being typed', () => {
    expect(mentionAt('hi @da', 6)).toEqual({ start: 3, query: 'da' })
    expect(mentionAt('@', 1)).toEqual({ start: 0, query: '' })
    expect(mentionAt('line\n@b', 7)).toEqual({ start: 5, query: 'b' })
  })

  it('leaves emails, words and finished names alone', () => {
    expect(mentionAt('mail a@b', 8)).toBeNull()
    expect(mentionAt('hi @dave there', 14)).toBeNull()
    expect(mentionAt('no at here', 10)).toBeNull()
  })

  it('takes letters beyond ASCII, as the server does', () => {
    expect(mentionAt('hola @josé', 10)).toEqual({ start: 5, query: 'josé' })
    expect(mentionAt('é@bo', 4)).toBeNull() // Glued to a word: no mention.
  })

  it('not with the caret in the middle of a name', () => {
    expect(mentionAt('hi @dave', 6)).toBeNull()
  })
})

describe('suggest', () => {
  const names = ['dave', 'Daria', 'bob', 'adam', 'zed']

  it('starts-with first, then contains, alphabetically, case aside', () => {
    expect(suggest(names, 'da')).toEqual(['Daria', 'dave', 'adam'])
  })

  it('everyone for a bare @, up to the limit', () => {
    expect(suggest(names, '', 3)).toEqual(['adam', 'bob', 'Daria'])
  })

  it('drops a name already typed in full', () => {
    expect(suggest(names, 'bob')).toEqual([])
  })
})

describe('insertMention', () => {
  it('completes the name and adds a space', () => {
    expect(insertMention('hi @da', { start: 3 }, 6, 'dave')).toEqual({
      text: 'hi @dave ',
      caret: 9,
    })
  })

  it('keeps what follows, without doubling a space', () => {
    expect(insertMention('@d and', { start: 0 }, 2, 'dave')).toEqual({
      text: '@dave and',
      caret: 6,
    })
  })
})

describe('canMention', () => {
  it('only names the server reads back whole', () => {
    expect(canMention('dave')).toBe(true)
    expect(canMention('zoë.k+1')).toBe(true)
    expect(canMention('alice@acme')).toBe(false)
    expect(canMention('dave.')).toBe(true)
    expect(canMention('dave-')).toBe(true)
    expect(canMention('')).toBe(false)
  })
})
