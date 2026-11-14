/** The card is only ever handled here, in the browser: it goes to the payment provider and the page keeps just the
 *  one-time token the provider gives back (ADR-045). Nothing of the card is sent to our server, logged or stored. */

export type Card = { number: string; expiry: string; cvc: string }

export type CardProblem = 'NUMBER' | 'EXPIRY' | 'CVC'

const digits = (text: string) => text.replace(/\D/g, '')

/** The Luhn check every card number passes: catches typos before the provider has to. */
export function luhnOk(number: string): boolean {
  const d = digits(number)
  if (d.length < 12 || d.length > 19) return false
  let sum = 0
  for (let i = 0; i < d.length; i++) {
    let n = Number(d[d.length - 1 - i])
    if (i % 2 === 1) {
      n *= 2
      if (n > 9) n -= 9
    }
    sum += n
  }
  return sum % 10 === 0
}

/** "12/27", "1227" or "12/2027" -> month "12", year "27"; null when it is not a month of a year to come. */
export function parseExpiry(text: string, now = new Date()): { month: string; year: string } | null {
  const d = digits(text)
  if (d.length !== 4 && d.length !== 6) return null
  const month = Number(d.slice(0, 2))
  const year = Number(d.length === 6 ? d.slice(2) : `20${d.slice(2)}`)
  if (month < 1 || month > 12) return null
  if (year < now.getFullYear() || (year === now.getFullYear() && month < now.getMonth() + 1)) return null
  return { month: String(month).padStart(2, '0'), year: String(year).slice(-2) }
}

export function cardProblems(card: Card, now = new Date()): CardProblem[] {
  const out: CardProblem[] = []
  if (!luhnOk(card.number)) out.push('NUMBER')
  if (!parseExpiry(card.expiry, now)) out.push('EXPIRY')
  if (!/^\d{3,4}$/.test(card.cvc.trim())) out.push('CVC')
  return out
}

/** "4242424242424242" -> "4242 4242 4242 4242" while typing. */
export const formatNumber = (text: string): string =>
  digits(text)
    .slice(0, 19)
    .replace(/(.{4})/g, '$1 ')
    .trim()

/** "1227" -> "12/27" while typing. */
export function formatExpiry(text: string): string {
  const d = digits(text).slice(0, 4)
  return d.length > 2 ? `${d.slice(0, 2)}/${d.slice(2)}` : d
}

export class TokenizeError extends Error {
  constructor(
    readonly code: 'NETWORK' | 'REFUSED',
    readonly status?: number,
  ) {
    super(code)
  }
}

type Target = { tokenize_url?: string | null; public_token?: string | null }

/** Sends the card straight to the provider (SmartGlocal: `POST tokenize_url` with the account's public key) and returns
 *  the one-time token. The error never carries card data. */
export async function tokenizeCard(target: Target, card: Card, fetchFn: typeof fetch = fetch): Promise<string> {
  const expiry = parseExpiry(card.expiry)
  if (!target.tokenize_url || !target.public_token || !expiry) throw new TokenizeError('REFUSED')
  let response: Response
  try {
    response = await fetchFn(target.tokenize_url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-PUBLIC-TOKEN': target.public_token },
      body: JSON.stringify({
        card: {
          number: digits(card.number),
          expiration_month: expiry.month,
          expiration_year: expiry.year,
          security_code: card.cvc.trim(),
        },
      }),
    })
  } catch {
    throw new TokenizeError('NETWORK')
  }
  const body = (await response.json().catch(() => null)) as { data?: { token?: string } } | null
  const token = body?.data?.token
  if (!response.ok || typeof token !== 'string' || token === '') throw new TokenizeError('REFUSED', response.status)
  return token
}
