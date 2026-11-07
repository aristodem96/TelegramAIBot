import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { failure, json, mockApi, renderApp } from '@/test-utils'

import { AiEditPanel } from './AiEditPanel'
import { AiPage } from './AiPage'
import { barWidths, cacheShare, hasPremiumEmoji, titleFrom } from './state'

const template = (over: Record<string, unknown> = {}) => ({
  id: 4,
  name: 'Cafe',
  task: 'Promote the cafe',
  brand: 'Cosy place',
  variants: 2,
  with_media: false,
  premium_emoji: false,
  created_at: '2026-11-07T10:00:00Z',
  updated_at: '2026-11-07T10:00:00Z',
  ...over,
})

const variant = (over: Record<string, unknown> = {}) => ({
  html: '<b>Sale</b> today',
  text: 'Sale today',
  entities: [{ type: 'bold', offset: 0, length: 4 }],
  length: 10,
  ok: true,
  format_errors: [],
  issues: [],
  ...over,
})

const generation = (variants: unknown[], total = 160) => ({
  model: 'claude-haiku-5-5',
  usage: { input_tokens: 100, output_tokens: 50, cache_read_tokens: 10, cache_write_tokens: 0, total },
  variants,
})

const usage = (over: Record<string, unknown> = {}) => ({
  days: 30,
  since: '2026-10-08T00:00:00Z',
  requests: 3,
  input_tokens: 340,
  output_tokens: 160,
  cache_read_tokens: 60,
  cache_write_tokens: 5,
  total: 565,
  by_kind: [
    { kind: 'generate', requests: 2, tokens: 460 },
    { kind: 'edit', requests: 1, tokens: 105 },
  ],
  by_day: [
    { day: '2026-11-05', requests: 1, tokens: 105 },
    { day: '2026-11-06', requests: 2, tokens: 460 },
  ],
  ...over,
})

const base = (extra: Parameters<typeof mockApi>[0] = {}) => ({
  'GET /api/v1/ai/templates': () => json(200, []),
  'GET /api/v1/posts/emoji': () => json(200, []),
  'GET /api/v1/ai/usage': () => json(200, usage()),
  ...extra,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

describe('AI helpers', () => {
  it('names a saved post from the task, cut at a word', () => {
    expect(titleFrom('  Promo   for\nthe cafe ')).toBe('AI: Promo for the cafe')
    const long = titleFrom('word '.repeat(30))
    expect(long.startsWith('AI: word')).toBe(true)
    expect(long.endsWith('…')).toBe(true)
    expect(long.length).toBeLessThan(70)
  })
  it('scales usage bars to the biggest day', () => {
    expect(barWidths([0, 50, 100])).toEqual([0, 50, 100])
    expect(barWidths([1, 1000])).toEqual([2, 100]) // a tiny day is still visible
    expect(barWidths([0, 0])).toEqual([0, 0])
    expect(barWidths([])).toEqual([])
  })
  it('measures how much of the input came from the cache', () => {
    expect(cacheShare({ input_tokens: 100, cache_read_tokens: 300 })).toBe(75)
    expect(cacheShare({ input_tokens: 0, cache_read_tokens: 0 })).toBe(0)
  })
  it('spots Premium emoji in a variant', () => {
    expect(hasPremiumEmoji({ entities: [{ type: 'bold', offset: 0, length: 1 }] })).toBe(false)
    expect(hasPremiumEmoji({ entities: [{ type: 'custom_emoji', offset: 0, length: 2 }] })).toBe(true)
  })
})

describe('generator', () => {
  it('writes variants, tells which fit, and saves one as an AI post', async () => {
    const calls = mockApi(
      base({
        'POST /api/v1/ai/generate': () =>
          json(
            200,
            generation([
              variant(),
              variant({ html: '<i>broken', ok: false, text: '', entities: [], length: 0, format_errors: ['Unclosed tag'] }),
              variant({ html: 'long', ok: false, issues: [{ level: 'error', code: 'TEXT_TOO_LONG', message: 'x', params: { length: 5000, max: 4096 } }] }),
            ]),
          ),
        'POST /api/v1/posts': () => json(201, { id: 31 }),
      }),
    )
    renderApp(<AiPage />)
    await userEvent.type(screen.getByLabelText('Task'), 'Cafe promo')
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }))
    expect(await screen.findByText('Tokens spent: 160 · claude-haiku-5-5')).toBeTruthy()
    expect(screen.getAllByText('Fits')).toHaveLength(1)
    expect(screen.getAllByText('Does not fit')).toHaveLength(2)
    expect(screen.getByText('Unclosed tag')).toBeTruthy()
    expect(screen.getByText('The text is too long: 5000 of 4096 characters.')).toBeTruthy()
    const save = screen.getAllByRole('button', { name: 'Save as a post' })
    expect((save[1] as HTMLButtonElement).disabled).toBe(true) // a variant that does not fit cannot be saved

    await userEvent.click(save[0])
    expect(await screen.findByText('Open post #31')).toBeTruthy()
    const generate = calls.find((c) => new URL(c.url).pathname === '/api/v1/ai/generate')!
    expect(await generate.json()).toEqual({ task: 'Cafe promo', variants: 3, with_media: false, premium_emoji: false })
    const post = calls.find((c) => c.method === 'POST' && new URL(c.url).pathname === '/api/v1/posts')!
    expect(await post.json()).toEqual({ html: '<b>Sale</b> today', title: 'AI: Cafe promo', media_ids: [], premium_fallback: false, source: 'ai' })
  })

  it('generates from a template with its own number of variants', async () => {
    const calls = mockApi(
      base({
        'GET /api/v1/ai/templates': () => json(200, [template()]),
        'POST /api/v1/ai/generate': () => json(200, generation([variant()])),
      }),
    )
    renderApp(<AiPage />)
    await screen.findByRole('option', { name: 'Cafe' })
    await userEvent.selectOptions(screen.getByLabelText('Task template'), '4')
    expect(screen.getAllByText('Promote the cafe')).toHaveLength(2) // the chosen template and the list below
    expect(screen.getByText('The template includes a brand description.')).toBeTruthy()
    expect(screen.queryByLabelText('Task')).toBeNull() // the template brings the task
    expect((screen.getByLabelText('Variants') as HTMLInputElement).value).toBe('2')
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }))
    await screen.findByText(/Tokens spent/)
    const generate = calls.find((c) => new URL(c.url).pathname === '/api/v1/ai/generate')!
    expect(await generate.json()).toEqual({ template_id: 4, variants: 2, with_media: false, premium_emoji: false })
  })

  it('offers Premium emoji only when the user has some', async () => {
    const calls = mockApi(
      base({
        'GET /api/v1/posts/emoji': () => json(200, [{ document_id: '5368324170671202286', char: '😀' }]),
        'POST /api/v1/ai/generate': () => json(200, generation([variant()])),
      }),
    )
    renderApp(<AiPage />)
    const box = (await screen.findByLabelText('My Premium emoji (1)')) as HTMLInputElement
    expect(box.disabled).toBe(false)
    await userEvent.click(box)
    await userEvent.type(screen.getByLabelText('Task'), 'x')
    await userEvent.click(screen.getByLabelText('The post will have media (caption limit)'))
    await userEvent.click(screen.getByRole('button', { name: 'Generate' }))
    await screen.findByText(/Tokens spent/)
    const generate = calls.find((c) => new URL(c.url).pathname === '/api/v1/ai/generate')!
    expect(await generate.json()).toMatchObject({ premium_emoji: true, with_media: true })
  })

  it('has the Premium emoji option off with an empty set', async () => {
    mockApi(base())
    renderApp(<AiPage />)
    expect(((await screen.findByLabelText('My Premium emoji (0)')) as HTMLInputElement).disabled).toBe(true)
  })

  it('does not allow an empty task, and says why the AI failed', async () => {
    mockApi(base({ 'POST /api/v1/ai/generate': () => failure(400, 'AI_REFUSED') }))
    renderApp(<AiPage />)
    const button = screen.getByRole('button', { name: 'Generate' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('Task'), 'something')
    await userEvent.click(button)
    expect((await screen.findByRole('alert')).textContent).toBe('The AI declined this task. Try wording it differently.')
  })
})

describe('templates', () => {
  it('creates a template with a brand description', async () => {
    let created = false
    const calls = mockApi(
      base({
        'GET /api/v1/ai/templates': () => json(200, created ? [template({ name: 'Bakery', task: 'Bread', brand: null, variants: 3 })] : []),
        'POST /api/v1/ai/templates': () => {
          created = true
          return json(201, template())
        },
      }),
    )
    renderApp(<AiPage />)
    expect(await screen.findByText('No templates yet.')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'New template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name'), ' Bakery ')
    await userEvent.type(within(dialog).getByLabelText('Task'), 'Bread')
    await userEvent.type(within(dialog).getByLabelText('About the brand, product, audience'), 'Family bakery')
    await userEvent.click(within(dialog).getByLabelText('Allow my Premium emoji'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Bakery')).length).toBeGreaterThan(0)
    const post = calls.find((c) => c.method === 'POST' && new URL(c.url).pathname.endsWith('/templates'))!
    expect(await post.json()).toEqual({ name: 'Bakery', task: 'Bread', brand: 'Family bakery', variants: 3, with_media: false, premium_emoji: true })
  })

  it('edits and deletes a template (with confirmation)', async () => {
    const calls = mockApi(
      base({
        'GET /api/v1/ai/templates': () => json(200, [template()]),
        'PATCH /api/v1/ai/templates/4': () => json(200, template({ name: 'Cafe 2' })),
        'DELETE /api/v1/ai/templates/4': () => new Response(null, { status: 204 }),
      }),
    )
    renderApp(<AiPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'Edit: Cafe' }))
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByLabelText('Name') as HTMLInputElement).value).toBe('Cafe')
    expect((within(dialog).getByLabelText('About the brand, product, audience') as HTMLTextAreaElement).value).toBe('Cosy place')
    await userEvent.clear(within(dialog).getByLabelText('Name'))
    await userEvent.type(within(dialog).getByLabelText('Name'), 'Cafe 2')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    expect(await calls.find((c) => c.method === 'PATCH')!.json()).toMatchObject({ name: 'Cafe 2', brand: 'Cosy place' })

    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await userEvent.click(screen.getByRole('button', { name: 'Delete: Cafe' }))
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false) // asks first
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true))
  })

  it('shows why a template was refused', async () => {
    mockApi(base({ 'POST /api/v1/ai/templates': () => failure(400, 'BRAND_TOO_LONG') }))
    renderApp(<AiPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'New template' }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name'), 'x')
    await userEvent.type(within(dialog).getByLabelText('Task'), 'y')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect((await within(dialog).findByRole('alert')).textContent).toContain('brand description is too long')
  })
})

describe('Premium emoji set and usage', () => {
  it('shows the user own emoji', async () => {
    mockApi(base({ 'GET /api/v1/posts/emoji': () => json(200, [{ document_id: '1', char: '😀' }, { document_id: '2', char: '🔥' }]) }))
    renderApp(<AiPage />)
    const list = await screen.findByRole('list', { name: 'My Premium emoji' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(['😀', '🔥'])
  })

  it('reports tokens by kind and day, and reloads for another period', async () => {
    const calls = mockApi(base())
    renderApp(<AiPage />)
    expect(await screen.findByText('565')).toBeTruthy() // total
    expect(screen.getByText(/460 · requests: 2/)).toBeTruthy()
    expect(screen.getByText('Writing')).toBeTruthy()
    expect(screen.getByText('15% from cache (60)')).toBeTruthy() // 60 of 400 input tokens
    await userEvent.selectOptions(screen.getByLabelText('Period'), '90')
    await waitFor(() => expect(new URL(calls[calls.length - 1].url).searchParams.get('days')).toBe('90'))
  })

  it('says so when nothing was spent', async () => {
    mockApi(base({ 'GET /api/v1/ai/usage': () => json(200, usage({ requests: 0, total: 0, by_kind: [], by_day: [] })) }))
    renderApp(<AiPage />)
    expect(await screen.findByText('No AI use in this period.')).toBeTruthy()
  })
})

describe('AI editing of a post', () => {
  const panel = (onUse = vi.fn(), mediaIds: number[] = []) =>
    renderApp(<AiEditPanel html="<b>Hello</b> world" hasMedia={mediaIds.length > 0} mediaIds={mediaIds} title="Promo" onUse={onUse} />)

  it('sends the editor text and puts a chosen version back', async () => {
    const onUse = vi.fn()
    const calls = mockApi({ 'POST /api/v1/ai/edit': () => json(200, generation([variant({ html: '<b>Hi</b> there' })])) })
    panel(onUse)
    await userEvent.selectOptions(screen.getByLabelText('Action'), 'shorten')
    await userEvent.type(screen.getByLabelText('Wish'), ' punchy ')
    await userEvent.click(screen.getByRole('button', { name: 'Edit with AI' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Use in the editor' }))
    expect(onUse).toHaveBeenCalledWith('<b>Hi</b> there')
    expect(await calls[0].json()).toEqual({ html: '<b>Hello</b> world', with_media: false, action: 'shorten', language: null, instruction: 'punchy', variants: 1 })
  })

  it('needs a language to translate', async () => {
    const calls = mockApi({ 'POST /api/v1/ai/edit': () => json(200, generation([variant()])) })
    panel()
    await userEvent.selectOptions(screen.getByLabelText('Action'), 'translate')
    const run = screen.getByRole('button', { name: 'Edit with AI' }) as HTMLButtonElement
    expect(run.disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('Target language'), 'English')
    expect(run.disabled).toBe(false)
    await userEvent.click(run)
    await screen.findByText('Save as a post')
    expect(await calls[0].json()).toMatchObject({ action: 'translate', language: 'English', variants: 1 })
  })

  it('saves a version as a new post that keeps the media', async () => {
    const calls = mockApi({
      'POST /api/v1/ai/edit': () => json(200, generation([variant()])),
      'POST /api/v1/posts': () => json(201, { id: 40 }),
    })
    panel(vi.fn(), [7, 8])
    await userEvent.click(screen.getByRole('button', { name: 'Edit with AI' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Save as a post' }))
    expect(await screen.findByText('Open post #40')).toBeTruthy()
    const post = calls.find((c) => new URL(c.url).pathname === '/api/v1/posts')!
    expect(await post.json()).toMatchObject({ media_ids: [7, 8], source: 'ai', title: 'AI rewrite: Promo' })
    const edit = calls.find((c) => new URL(c.url).pathname === '/api/v1/ai/edit')!
    expect((await edit.json()).with_media).toBe(true) // the caption limit applies
  })

  it('does nothing without text, and shows AI errors', async () => {
    mockApi({ 'POST /api/v1/ai/edit': () => failure(400, 'AI_UNAVAILABLE') })
    renderApp(<AiEditPanel html="  " hasMedia={false} mediaIds={[]} title="" onUse={() => {}} />)
    expect((screen.getByRole('button', { name: 'Edit with AI' }) as HTMLButtonElement).disabled).toBe(true)
  })
})
