import { act, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { json, mockApi, renderApp } from '@/test-utils'

import { ConnectionFields, emptyConnection, type ConnectionValue } from './ConnectionFields'
import { parseProxy } from './proxyLink'

// Made-up addresses (the documentation range) and credentials: no real proxy appears in the repository.
const SECRET = 'dd' + 'ab'.repeat(16)

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('reading what a proxy seller gives', () => {
  it('reads Telegram links and the host:port:login:password line', () => {
    expect(parseProxy(`tg://proxy?server=203.0.113.4&port=443&secret=${SECRET}`)).toMatchObject({
      proxyType: 'mtproto', host: '203.0.113.4', port: '443', secret: SECRET,
    })
    expect(parseProxy('https://t.me/proxy?server=px.example.com&port=8443&secret=7hXn')).toMatchObject({ proxyType: 'mtproto', host: 'px.example.com' })
    expect(parseProxy('tg://socks?server=203.0.113.5&port=1080&user=u&pass=p')).toMatchObject({ proxyType: 'socks5', username: 'u', password: 'p' })
    expect(parseProxy('203.0.113.9:1080:someuser:somepass')).toEqual({
      proxyOn: true, proxyType: 'socks5', host: '203.0.113.9', port: '1080', username: 'someuser', password: 'somepass', secret: '',
    })
    expect(parseProxy('203.0.113.9:1080')).toMatchObject({ host: '203.0.113.9', port: '1080', username: '' })
    for (const not of ['', 'hello', 'tg://proxy?server=203.0.113.4&port=443', 'https://example.com/a:b', '203.0.113.9:abc']) expect(parseProxy(not)).toBeNull()
  })

  it('reads proxy URLs and the login:password@host:port forms sellers give', () => {
    const india = { proxyOn: true, proxyType: 'socks5', host: '103.171.76.219', port: '50101', username: 'buyer1', password: 'Pa55word', secret: '' }
    expect(parseProxy('socks5://buyer1:Pa55word@103.171.76.219:50101')).toEqual(india)
    expect(parseProxy('socks5h://buyer1:Pa55word@103.171.76.219:50101/')).toEqual(india)
    expect(parseProxy('buyer1:Pa55word@103.171.76.219:50101')).toEqual(india)
    expect(parseProxy('103.171.76.219:50101@buyer1:Pa55word')).toEqual(india)
    expect(parseProxy('103.171.76.219:50101@buyer1:12345')).toMatchObject({ host: '103.171.76.219', port: '50101', password: '12345' })
    expect(parseProxy('http://u%40x:p%3Aw@proxy.example.com:8080')).toMatchObject({ proxyType: 'http', username: 'u@x', password: 'p:w', host: 'proxy.example.com' })
    expect(parseProxy('socks5://203.0.113.9:1080')).toMatchObject({ host: '203.0.113.9', port: '1080', username: '' })
    for (const not of ['socks5://host', 'ftp://u:p@203.0.113.9:21', 'user@host']) expect(parseProxy(not)).toBeNull()
  })
})

function Harness({ accountId }: { accountId?: number }) {
  const [value, setValue] = useState<ConnectionValue>({ ...emptyConnection, proxyOn: true })
  return <ConnectionFields value={value} onChange={setValue} accountId={accountId} />
}

describe('the proxy part of the connection form', () => {
  it('fills the fields from a pasted proxy link', async () => {
    renderApp(<Harness />)
    await userEvent.click(screen.getByLabelText('Paste a proxy link or line'))
    await userEvent.paste(`tg://proxy?server=203.0.113.4&port=443&secret=${SECRET}`)
    expect((screen.getByLabelText('Host') as HTMLInputElement).value).toBe('203.0.113.4')
    expect((screen.getByLabelText('Port') as HTMLInputElement).value).toBe('443')
    expect((screen.getByLabelText('Proxy type') as HTMLSelectElement).value).toBe('mtproto')
    expect((screen.getByLabelText('Secret (MTProto)') as HTMLInputElement).value).toBe(SECRET)
  })

  it('checks the proxy and says what is wrong with it', async () => {
    const calls = mockApi({
      'POST /api/v1/accounts/proxy-check': () =>
        json(200, {
          ok: false, type: 'socks5', exit_ip: '203.0.113.9', country: 'Colombia', city: 'Bogotá', org: 'Some Host', hosting: true,
          mobile: false, known_proxy: false, rotates: false, telegram_ok: true, telegram_ms: 2137, notes: ['DATACENTER', 'SLOW'],
        }),
    })
    renderApp(<Harness accountId={7} />)
    expect((screen.getByRole('button', { name: 'Check the proxy' }) as HTMLButtonElement).disabled).toBe(true) // nothing to check yet
    await userEvent.click(screen.getByLabelText('Paste a proxy link or line'))
    await userEvent.paste('203.0.113.9:1080:someuser:somepass')
    await userEvent.click(screen.getByRole('button', { name: 'Check the proxy' }))
    expect(await screen.findByText('Problems found')).toBeTruthy()
    expect(screen.getByText(/This is a datacenter IP/)).toBeTruthy()
    expect(screen.getByText(/Slow: connecting to Telegram/)).toBeTruthy()
    expect(screen.getByText('Telegram answers through it in 2137 ms.')).toBeTruthy()
    expect(screen.getByText(/203.0.113.9 · Bogotá, Colombia/)).toBeTruthy()
    await waitFor(() => expect(calls).toHaveLength(1))
    expect(await calls[0].json()).toEqual({
      proxy: { type: 'socks5', host: '203.0.113.9', port: 1080, username: 'someuser', password: 'somepass', secret: null },
      account_id: 7,
    })
  })
})
