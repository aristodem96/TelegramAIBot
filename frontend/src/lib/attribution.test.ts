import { beforeEach, describe, expect, it } from 'vitest'

import { captureTouch, currentSource, touchOf } from './attribution'

const NOW = new Date('2026-11-16T12:00:00Z')
const later = (days: number) => new Date(NOW.getTime() + days * 86400_000)

describe('where the visitor came from (ADR-054)', () => {
  beforeEach(() => localStorage.clear())

  it('reads utm marks, a tracked link, a search engine, another site and a direct visit', () => {
    expect(touchOf('https://telebot.my/?utm_source=lolz&utm_medium=forum&utm_campaign=review', '', NOW)).toMatchObject({
      kind: 'utm', source: 'lolz', medium: 'forum', campaign: 'review', landing: '/',
    })
    expect(touchOf('https://telebot.my/register?ref=abcd2345', 'https://t.me/', NOW)).toMatchObject({
      kind: 'link', ref: 'abcd2345', referrer: 't.me', landing: '/register',
    })
    expect(touchOf('https://telebot.my/ru/', 'https://www.google.com.ua/', NOW)).toMatchObject({ kind: 'search', source: 'google.com.ua' })
    expect(touchOf('https://telebot.my/', 'https://vc.ru/some-post', NOW)).toMatchObject({ kind: 'referral', source: 'vc.ru' })
    expect(touchOf('https://telebot.my/', '', NOW)).toMatchObject({ kind: 'direct' })
    expect(touchOf('https://telebot.my/login', 'https://telebot.my/', NOW)).toBeNull() // a page of the site itself
  })

  it('keeps the first touch, the last one wins, a direct visit does not take the credit', () => {
    captureTouch('https://telebot.my/?ref=chanA', '', NOW)
    captureTouch('https://telebot.my/?utm_source=forum', '', later(2))
    captureTouch('https://telebot.my/', '', later(3)) // typed the address later
    const source = currentSource()!
    expect(source.first).toMatchObject({ kind: 'link', ref: 'chanA' })
    expect(source.last).toMatchObject({ kind: 'utm', source: 'forum' })
    captureTouch('https://telebot.my/', '', later(40)) // a month later the old sources are gone
    expect(currentSource()).toMatchObject({ first: { kind: 'direct' }, last: { kind: 'direct' } })
  })
})
