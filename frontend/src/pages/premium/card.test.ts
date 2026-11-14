import { describe, expect, it, vi } from 'vitest'

import { cardProblems, formatExpiry, formatNumber, luhnOk, parseExpiry, tokenizeCard, TokenizeError } from './card'

const NOW = new Date('2026-11-15T10:00:00Z')

describe('card checks', () => {
  it('accepts a number that passes the Luhn check and refuses a typo', () => {
    expect(luhnOk('4242 4242 4242 4242')).toBe(true)
    expect(luhnOk('4242 4242 4242 4243')).toBe(false)
    expect(luhnOk('1234')).toBe(false)
  })
  it('reads the expiry in the usual shapes and refuses a past or impossible month', () => {
    expect(parseExpiry('12/27', NOW)).toEqual({ month: '12', year: '27' })
    expect(parseExpiry('1227', NOW)).toEqual({ month: '12', year: '27' })
    expect(parseExpiry('01/2028', NOW)).toEqual({ month: '01', year: '28' })
    expect(parseExpiry('10/26', NOW)).toBeNull() // last month
    expect(parseExpiry('11/26', NOW)).toEqual({ month: '11', year: '26' }) // this month is still good
    expect(parseExpiry('13/27', NOW)).toBeNull()
    expect(parseExpiry('1', NOW)).toBeNull()
  })
  it('lists what is wrong with a card', () => {
    expect(cardProblems({ number: '4242424242424242', expiry: '12/27', cvc: '123' }, NOW)).toEqual([])
    expect(cardProblems({ number: '4242', expiry: '99', cvc: '1' }, NOW)).toEqual(['NUMBER', 'EXPIRY', 'CVC'])
  })
  it('formats while typing', () => {
    expect(formatNumber('4242424242424242')).toBe('4242 4242 4242 4242')
    expect(formatNumber('42 42a')).toBe('4242')
    expect(formatExpiry('1227')).toBe('12/27')
    expect(formatExpiry('1')).toBe('1')
  })
})

describe('tokenizing in the browser', () => {
  const target = { tokenize_url: 'https://provider.example/tokenize', public_token: 'tg_pub' }
  const card = { number: '4242 4242 4242 4242', expiry: '12/99', cvc: '123' }

  it('sends the card to the provider with the public key and returns only the token', async () => {
    const fetchFn = vi.fn(async () => new Response(JSON.stringify({ data: { token: 'tok_abc' } }), { status: 200 }))
    expect(await tokenizeCard(target, card, fetchFn as unknown as typeof fetch)).toBe('tok_abc')
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://provider.example/tokenize')
    expect((init.headers as Record<string, string>)['X-PUBLIC-TOKEN']).toBe('tg_pub')
    expect(JSON.parse(init.body as string)).toEqual({
      card: { number: '4242424242424242', expiration_month: '12', expiration_year: '99', security_code: '123' },
    })
  })
  it('says refused or network without ever carrying the card in the error', async () => {
    const refused = vi.fn(async () => new Response(JSON.stringify({ error: 'card_declined' }), { status: 400 }))
    const error = await tokenizeCard(target, card, refused as unknown as typeof fetch).catch((e) => e)
    expect(error).toBeInstanceOf(TokenizeError)
    expect(error.code).toBe('REFUSED')
    expect(JSON.stringify([error.message, error.code, error.status])).not.toContain('4242')
    const down = vi.fn(async () => {
      throw new TypeError('Failed to fetch')
    })
    expect((await tokenizeCard(target, card, down as unknown as typeof fetch).catch((e) => e)).code).toBe('NETWORK')
    expect((await tokenizeCard({ tokenize_url: null, public_token: null }, card).catch((e) => e)).code).toBe('REFUSED')
  })
})
