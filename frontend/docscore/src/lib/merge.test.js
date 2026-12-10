import { describe, it, expect } from 'vitest'
import { merge3 } from './merge'

const base = 'The Board meets four times a year. Minutes are kept by the secretary.'

describe('merge3', () => {
  it('keeps both people\'s changes when they are in different places', () => {
    const mine = 'The Board meets six times a year. Minutes are kept by the secretary.'
    const theirs = 'The Board meets four times a year. Minutes are kept by the company secretary.'
    expect(merge3(base, mine, theirs)).toEqual({
      text: 'The Board meets six times a year. Minutes are kept by the company secretary.', clashes: 0,
    })
  })

  it('keeps mine where both changed the same words, and theirs elsewhere', () => {
    const mine = 'The Board meets six times a year. Minutes are kept by the secretary.'
    const theirs = 'The Board meets eight times a year. Minutes are kept by the secretary. Agendas go out a week ahead.'
    expect(merge3(base, mine, theirs)).toEqual({
      text: 'The Board meets six times a year. Minutes are kept by the secretary. Agendas go out a week ahead.', clashes: 1,
    })
  })

  it('takes theirs when I changed nothing, and mine when they changed nothing', () => {
    const changed = 'The Board meets monthly.'
    expect(merge3(base, base, changed).text).toBe(changed)
    expect(merge3(base, changed, base).text).toBe(changed)
  })

  it('keeps both additions at different places in the same paragraph', () => {
    const mine = 'New first line. ' + base
    const theirs = base + ' New last line.'
    expect(merge3(base, mine, theirs).text).toBe('New first line. ' + base + ' New last line.')
  })
})
