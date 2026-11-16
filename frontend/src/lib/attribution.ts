import type { components } from '@/api/schema'

/** Where a visitor came from (ADR-054). The first page of a visit looks at its address (`utm_*`, `ref` of a tracked
 * link) and at the site it was opened from; the browser keeps the first touch and the last one for 30 days and sends
 * both with the registration. A direct visit does not replace a known source. Nothing is sent before registering. */

export type Touch = components['schemas']['Touch']
export type Source = components['schemas']['SourceIn']

const KEY = 'tb_src'
const DAYS = 30
const SEARCH = /(^|\.)(google|bing|yandex|duckduckgo|yahoo|ecosia|baidu|startpage|brave|qwant)\./i
const UTM = ['source', 'medium', 'campaign', 'content', 'term'] as const

type Stored = { first?: Touch; last?: Touch }

function read(): Stored {
  try {
    const value = JSON.parse(localStorage.getItem(KEY) ?? '{}') as Stored
    return value && typeof value === 'object' ? value : {}
  } catch {
    return {}
  }
}

function write(value: Stored) {
  try {
    localStorage.setItem(KEY, JSON.stringify(value))
  } catch {
    /* private mode: the source is just not known */
  }
}

const cut = (value: string | null, max = 100) => (value ? value.trim().slice(0, max) || undefined : undefined)

/** The touch of this page view, or null when it is an inner navigation of the site. */
export function touchOf(href: string, referrer: string, now = new Date()): Touch | null {
  const url = new URL(href)
  const params = url.searchParams
  const landing = url.pathname.slice(0, 200)
  const at = now.toISOString()
  const utm = Object.fromEntries(UTM.map((k) => [k, cut(params.get(`utm_${k}`))]).filter(([, v]) => v))
  const ref = cut(params.get('ref'), 16)
  let host: string | undefined
  try {
    host = referrer ? new URL(referrer).hostname.replace(/^www\./, '') : undefined
  } catch {
    host = undefined
  }
  if (host && host === url.hostname.replace(/^www\./, '')) host = undefined // a page of this site
  if (ref) return { kind: 'link', ref, ...utm, referrer: host, landing, at }
  if (Object.keys(utm).length) return { kind: 'utm', ...utm, referrer: host, landing, at }
  if (host) return { kind: SEARCH.test(`${host}.`) || SEARCH.test(host) ? 'search' : 'referral', source: host, referrer: host, landing, at }
  if (referrer) return null // came from this site: not a new visit
  return { kind: 'direct', landing, at }
}

/** Called once when a page of the site is opened. */
export function captureTouch(href = location.href, referrer = document.referrer, now = new Date()) {
  const touch = touchOf(href, referrer, now)
  if (!touch) return
  const stored = read()
  const fresh = (t?: Touch) => t?.at && now.getTime() - new Date(t.at).getTime() < DAYS * 86400_000
  const next: Stored = { first: fresh(stored.first) ? stored.first : touch, last: stored.last }
  // A direct visit does not take the credit from a known source of the last 30 days.
  if (touch.kind !== 'direct' || !fresh(stored.last) || stored.last?.kind === 'direct') next.last = touch
  write(next)
}

/** What goes with the registration; undefined when nothing is known (the server then uses the link cookie). */
export function currentSource(): Source | undefined {
  const { first, last } = read()
  return first || last ? { first: first ?? null, last: last ?? null } : undefined
}
