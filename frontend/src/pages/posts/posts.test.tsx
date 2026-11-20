import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import i18n from '@/i18n'
import { account, failure, json, mockApi, renderApp } from '@/test-utils'

import { MediaPage } from './MediaPage'
import { PostEditorPage } from './PostEditorPage'
import { PostsPage } from './PostsPage'
import { SavedImportDialog } from './SavedImportDialog'
import { emojiTag, formatBytes, insertAt, isEmojiId, linkTags, toSegments, wrapSelection } from './state'

const page = (items: unknown[]) => json(200, { items, total: items.length, limit: 30, offset: 0 })

const post = (over: Record<string, unknown> = {}) => ({
  id: 5,
  title: 'Promo',
  text_preview: 'Hello world',
  text_length: 11,
  media: [],
  has_premium_content: false,
  premium_fallback: false,
  source: 'editor',
  is_blocked: false,
  created_at: '2026-11-07T10:00:00Z',
  updated_at: '2026-11-07T10:00:00Z',
  ...over,
})

const detail = (over: Record<string, unknown> = {}) => ({
  ...post(),
  html: '<b>Hello</b> world',
  text: 'Hello world',
  entities: [{ type: 'bold', offset: 0, length: 5 }],
  ...over,
})

const ok = { ok: true, issues: [] }
const report = (over: Record<string, unknown> = {}) => ({
  format_errors: [],
  text: 'Hello world',
  entities: [{ type: 'bold', offset: 0, length: 5 }],
  length: 11,
  has_premium_content: false,
  regular: ok,
  premium: ok,
  ...over,
})

const media = (over: Record<string, unknown> = {}) => ({
  id: 3,
  kind: 'document',
  filename: 'price.pdf',
  mime_type: 'application/pdf',
  size: 2048,
  created_at: '2026-11-07T10:00:00Z',
  used_in_posts: 0,
  ...over,
})

beforeEach(async () => {
  await act(() => i18n.changeLanguage('en'))
})
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

function renderEditor(path: string) {
  return renderApp(
    <Routes>
      <Route path="/posts/new" element={<PostEditorPage />} />
      <Route path="/posts/:id" element={<PostEditorPage />} />
      <Route path="/posts" element={<div>posts list</div>} />
    </Routes>,
    path,
  )
}

describe('editor helpers', () => {
  it('splits text by entities using UTF-16 offsets', () => {
    const segments = toSegments('Hi 😀 there', [
      { type: 'bold', offset: 0, length: 2 },
      { type: 'custom_emoji', offset: 3, length: 2 }, // the emoji is two UTF-16 units
    ])
    expect(segments.map((s) => [s.text, s.styles])).toEqual([
      ['Hi', ['bold']],
      [' ', []],
      ['😀', ['custom_emoji']],
      [' there', []],
    ])
  })
  it('keeps nested formatting on the overlapping part and the link address', () => {
    const segments = toSegments('abcd', [
      { type: 'bold', offset: 0, length: 3 },
      { type: 'text_url', offset: 1, length: 3, url: 'https://x.io' },
    ])
    expect(segments.map((s) => [s.text, s.styles, s.url])).toEqual([
      ['a', ['bold'], undefined],
      ['bc', ['bold', 'text_url'], 'https://x.io'],
      ['d', ['text_url'], 'https://x.io'],
    ])
  })
  it('ignores entities outside the text', () => {
    expect(toSegments('abc', [{ type: 'bold', offset: 2, length: 5 }])).toEqual([{ text: 'abc', styles: [], url: undefined }])
  })
  it('wraps a selection and puts the cursor between empty tags', () => {
    expect(wrapSelection('say hi', 4, 6, '<b>', '</b>')).toEqual({ value: 'say <b>hi</b>', start: 7, end: 9 })
    expect(wrapSelection('ab', 1, 1, '<i>', '</i>')).toEqual({ value: 'a<i></i>b', start: 4, end: 4 })
    expect(insertAt('ab', 1, 1, 'XY')).toEqual({ value: 'aXYb', start: 3, end: 3 })
  })
  it('builds safe markup', () => {
    expect(linkTags('https://x.io/?a="1"&b=<2>')).toEqual(['<a href="https://x.io/?a=&quot;1&quot;&amp;b=&lt;2>">', '</a>'])
    expect(emojiTag('5368324170671202286', '😀')).toBe('<tg-emoji emoji-id="5368324170671202286">😀</tg-emoji>')
    expect(emojiTag('1234567', '')).toContain('🙂')
    expect(isEmojiId('5368324170671202286')).toBe(true)
    expect(isEmojiId('12ab')).toBe(false)
  })
  it('formats sizes', () => {
    expect(formatBytes(900)).toBe('900 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(5 * 1024 * 1024)).toBe('5.0 MB')
  })
})

describe('posts list', () => {
  it('shows posts and sends the filters to the API', async () => {
    const calls = mockApi({
      'GET /api/v1/posts': () => page([post(), post({ id: 6, title: null, text_preview: 'Second', has_premium_content: true })]),
    })
    renderApp(<PostsPage />)
    expect(await screen.findByText('Promo')).toBeTruthy()
    expect(screen.getByText('Premium')).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Media'), 'yes')
    await userEvent.type(screen.getByLabelText('Search title and text'), 'hel')
    await waitFor(() => {
      const last = new URL(calls[calls.length - 1].url).searchParams
      expect(last.get('has_media')).toBe('true')
      expect(last.get('q')).toBe('hel')
    })
  })
  it('explains an empty list', async () => {
    mockApi({ 'GET /api/v1/posts': () => page([]) })
    renderApp(<PostsPage />)
    expect(await screen.findByText('No posts yet')).toBeTruthy()
  })
})

describe('post editor', () => {
  it('checks the text while typing, for both kinds of account, and previews it', async () => {
    const drafts: unknown[] = []
    mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': async (request) => {
        drafts.push(await request.json())
        return json(
          200,
          report({
            has_premium_content: true,
            regular: { ok: false, issues: [{ level: 'error', code: 'PREMIUM_REQUIRED', message: 'x', params: {} }] },
          }),
        )
      },
    })
    renderEditor('/posts/new')
    await userEvent.type(screen.getByLabelText('Post text (Telegram HTML)'), 'Hi')
    expect(await screen.findByText('Premium emoji can be sent from a Premium account only.')).toBeTruthy()
    expect(screen.getByText('Does not fit')).toBeTruthy()
    expect(screen.getByText('Fits')).toBeTruthy()
    expect(screen.getByText('Length: 11')).toBeTruthy()
    expect(drafts.at(-1)).toMatchObject({ html: 'Hi', media_ids: [], premium_fallback: false })
    // the preview draws the parsed text with its bold part
    expect(within(screen.getByLabelText('Preview', { selector: 'div' })).getByText('Hello').className).toContain('font-bold')
  })

  it('shows markup errors instead of limits', async () => {
    mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () =>
        json(200, report({ format_errors: ['Unclosed tag <b>'], text: '', entities: [], length: 0, regular: null, premium: null })),
    })
    renderEditor('/posts/new')
    await userEvent.type(screen.getByLabelText('Post text (Telegram HTML)'), '<b>x')
    expect(await screen.findByText('Unclosed tag <b>')).toBeTruthy()
    expect(screen.getByText('Fix the markup to check the limits.')).toBeTruthy()
  })

  it('wraps the selected text with a toolbar button', async () => {
    mockApi({ 'GET /api/v1/posts/emoji': () => json(200, []), 'POST /api/v1/posts/validate': () => json(200, report()) })
    renderEditor('/posts/new')
    const box = screen.getByLabelText('Post text (Telegram HTML)') as HTMLTextAreaElement
    await userEvent.type(box, 'say hi')
    box.setSelectionRange(4, 6)
    await userEvent.click(screen.getByRole('button', { name: 'Bold' }))
    expect(box.value).toBe('say <b>hi</b>')
  })

  it('inserts a Premium emoji from the palette', async () => {
    mockApi({
      'GET /api/v1/posts/emoji': () => json(200, [{ document_id: '5368324170671202286', char: '😀' }]),
      'POST /api/v1/posts/validate': () => json(200, report()),
    })
    renderEditor('/posts/new')
    await userEvent.click(await screen.findByRole('button', { name: 'Premium emoji' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Premium emoji 😀' }))
    expect((screen.getByLabelText('Post text (Telegram HTML)') as HTMLTextAreaElement).value).toBe(
      '<tg-emoji emoji-id="5368324170671202286">😀</tg-emoji>',
    )
  })

  it('creates a post and moves to its page', async () => {
    const calls = mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'POST /api/v1/posts': () => json(201, detail({ id: 9 })),
      'GET /api/v1/posts/9': () => json(200, detail({ id: 9 })),
    })
    renderEditor('/posts/new')
    await userEvent.type(screen.getByLabelText('Title (for you)'), '  Spring ')
    await userEvent.type(screen.getByLabelText('Post text (Telegram HTML)'), 'Hello')
    await userEvent.click(screen.getByLabelText(/Replace Premium emoji with regular ones/))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Post #9')).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST' && new URL(c.url).pathname === '/api/v1/posts')!
    expect(await post.json()).toEqual({ html: 'Hello', title: 'Spring', media_ids: [], premium_fallback: true, source: 'editor' })
  })

  it('shows why saving was refused', async () => {
    mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'POST /api/v1/posts': () => failure(422, 'INVALID_POST_FORMAT', {}),
    })
    renderEditor('/posts/new')
    await userEvent.type(screen.getByLabelText('Post text (Telegram HTML)'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findByRole('alert')).textContent).toContain('Markup error in the post')
  })

  it('edits a saved post: only changes are sent, saving stays off until something changes', async () => {
    const calls = mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'GET /api/v1/posts/5': () => json(200, detail()),
      'PATCH /api/v1/posts/5': () => json(200, detail({ html: '<b>Hello</b> there', title: 'Promo' })),
      'GET /api/v1/accounts': () => page([]),
    })
    renderEditor('/posts/5')
    const box = (await screen.findByLabelText('Post text (Telegram HTML)')) as HTMLTextAreaElement
    expect(box.value).toBe('<b>Hello</b> world')
    const save = screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement
    expect(save.disabled).toBe(true)
    await userEvent.clear(box)
    await userEvent.type(box, '<b>Hello</b> there')
    expect(save.disabled).toBe(false)
    expect(screen.getByText('Unsaved changes')).toBeTruthy()
    await userEvent.click(save)
    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true))
    const patch = calls.find((c) => c.method === 'PATCH')!
    expect(await patch.json()).toMatchObject({ html: '<b>Hello</b> there', media_ids: [] })
  })

  it('adds media from the library and keeps the order', async () => {
    const calls = mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'GET /api/v1/media': () => page([media(), media({ id: 4, filename: 'terms.pdf' })]),
      'POST /api/v1/posts': () => json(201, detail({ id: 9 })),
      'GET /api/v1/posts/9': () => json(200, detail({ id: 9 })),
    })
    renderEditor('/posts/new')
    await userEvent.click(screen.getByRole('button', { name: 'Add media' }))
    await userEvent.click(await screen.findByRole('button', { name: 'terms.pdf' }))
    await userEvent.click(screen.getByRole('button', { name: 'price.pdf' }))
    await userEvent.click(screen.getByRole('button', { name: 'Add: 2' }))
    expect((await screen.findAllByText('terms.pdf')).length).toBeGreaterThan(0)
    await userEvent.click(screen.getAllByRole('button', { name: 'Move up' })[1])
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && new URL(c.url).pathname === '/api/v1/posts')).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && new URL(c.url).pathname === '/api/v1/posts')!
    expect((await post.json()).media_ids).toEqual([3, 4]) // picked 4 then 3, then moved 3 up
  })

  it('checks a saved post for an account and a group, and sends only after confirmation', async () => {
    let publicationPolls = 0
    const calls = mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'GET /api/v1/posts/5': () => json(200, detail()),
      'GET /api/v1/accounts': () => page([account({ id: 1, first_name: 'Alice' })]),
      'GET /api/v1/chats': () => page([{ chat_id: 10, title: 'Crypto Chat', can_write: true }]),
      'POST /api/v1/posts/5/check': () =>
        json(200, {
          ok: false,
          retryable: false,
          content: ok,
          preflight: { ok: false, issues: [{ level: 'error', code: 'LINKS_FORBIDDEN', message: 'x', params: {} }] },
        }),
      'POST /api/v1/posts/5/send': () =>
        json(202, { id: 77, account_id: 1, chat_id: 10, post_id: 5, campaign_id: null, status: 'pending', scheduled_at: '2026-11-07T10:00:00Z', sent_at: null, attempts: 0, tg_message_id: null, error_code: null, error_text: null }),
      'GET /api/v1/publications/77': () => {
        publicationPolls += 1
        return json(200, { id: 77, account_id: 1, chat_id: 10, post_id: 5, campaign_id: null, status: 'failed', scheduled_at: '2026-11-07T10:00:00Z', sent_at: null, attempts: 1, tg_message_id: null, error_code: 'TEXT_FORBIDDEN', error_text: 'no' })
      },
    })
    renderEditor('/posts/5')
    await screen.findByLabelText('Post text (Telegram HTML)')
    await userEvent.selectOptions(await screen.findByLabelText('Account'), '1')
    await userEvent.selectOptions(await screen.findByLabelText('Group'), '10')
    await userEvent.click(screen.getByRole('button', { name: 'Check' }))
    expect(await screen.findByText('The group does not allow links.')).toBeTruthy()
    expect(screen.getByText('It cannot be sent:')).toBeTruthy()

    await userEvent.click(screen.getByRole('button', { name: 'Send now' }))
    expect(calls.some((c) => new URL(c.url).pathname.endsWith('/send'))).toBe(false) // asks first
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/Crypto Chat/)).toBeTruthy()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Send now' }))
    expect(await screen.findByText(/Not sent — The account cannot write to this group\./)).toBeTruthy()
    expect(publicationPolls).toBeGreaterThan(0)
    const send = calls.find((c) => new URL(c.url).pathname.endsWith('/send'))!
    expect(await send.json()).toEqual({ account_id: 1, chat_id: 10 })
  })

  it('deleting a published post needs a second confirmation for its history', async () => {
    let attempt = 0
    const calls = mockApi({
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
      'GET /api/v1/posts/5': () => json(200, detail()),
      'GET /api/v1/accounts': () => page([]),
      'DELETE /api/v1/posts/5': () => {
        attempt += 1
        return attempt === 1 ? failure(409, 'POST_HAS_HISTORY', { count: 3 }) : new Response(null, { status: 204 })
      },
    })
    renderEditor('/posts/5')
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }))
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/has been published \(3\)/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Delete with history' }))
    expect(await screen.findByText('posts list')).toBeTruthy()
    const deletes = calls.filter((c) => c.method === 'DELETE').map((c) => new URL(c.url).searchParams.get('with_history'))
    expect(deletes).toEqual(['false', 'true'])
  })
})

describe('media library', () => {
  it('lists files, tells which are in use and shows why one cannot be deleted', async () => {
    mockApi({
      'GET /api/v1/media': () => page([media({ used_in_posts: 2 })]),
      'DELETE /api/v1/media/3': () => failure(409, 'MEDIA_IN_USE', { posts: 2, avatars: 0 }),
    })
    renderApp(<MediaPage />)
    expect(await screen.findByText('price.pdf')).toBeTruthy()
    expect(screen.getByText('In posts: 2')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Delete: price.pdf' }))
    expect((await screen.findByRole('alert')).textContent).toContain('used in 2 post(s)')
  })

  it('uploads as multipart with the document flag and reports files that were refused', async () => {
    const calls = mockApi({
      'GET /api/v1/media': () => page([]),
      'POST /api/v1/media': () =>
        json(201, { items: [media()], failed: [{ filename: 'huge.mp4', code: 'UPLOAD_TOO_BIG', params: { max_mb: 200 } }] }),
    })
    renderApp(<MediaPage />)
    await screen.findByText('The library is empty. Upload some files.')
    await userEvent.click(screen.getByLabelText('Send as a document (no compression)'))
    await userEvent.upload(screen.getByTestId('media-input'), [new File(['x'], 'price.pdf'), new File(['y'], 'huge.mp4')])
    expect(await screen.findByText(/huge\.mp4: The file is too large \(max 200 MB\)\./)).toBeTruthy()
    const post = calls.find((c) => c.method === 'POST')!
    expect(post.headers.get('content-type')).toContain('multipart/form-data')
    const form = await post.formData()
    expect(form.getAll('files').map((f) => (f as File).name)).toEqual(['price.pdf', 'huge.mp4'])
    expect(form.get('as_document')).toBe('true')
  })
})

describe('import from Saved Messages', () => {
  it('lists the entries, imports one and opens the new post', async () => {
    const calls = mockApi({
      'GET /api/v1/accounts': () => page([account({ id: 1, first_name: 'Alice' })]),
      'POST /api/v1/saved/lists': () => json(202, { id: 'L1', status: 'pending', items: [], error_code: null, error_text: null }),
      'GET /api/v1/saved/lists/L1': () =>
        json(200, { id: 'L1', status: 'done', error_code: null, error_text: null, items: [{ message_id: 7, date: '2026-11-07T09:00:00Z', preview: 'Spring sale', media: ['photo', 'photo'] }] }),
      'POST /api/v1/saved/imports': () => json(202, { id: 'I1', status: 'pending', post_id: null, error_code: null, error_text: null }),
      'GET /api/v1/saved/imports/I1': () => json(200, { id: 'I1', status: 'done', post_id: 12, error_code: null, error_text: null }),
      'GET /api/v1/posts/12': () => json(200, detail({ id: 12 })),
      'GET /api/v1/posts/emoji': () => json(200, []),
      'POST /api/v1/posts/validate': () => json(200, report()),
    })
    renderApp(
      <Routes>
        <Route path="/" element={<SavedImportDialog open onOpenChange={() => {}} />} />
        <Route path="/posts/:id" element={<div>opened post</div>} />
      </Routes>,
    )
    await screen.findByRole('option', { name: '@alice · Alice' })
    await userEvent.selectOptions(screen.getByLabelText('Account'), '1')
    await userEvent.click(screen.getByRole('button', { name: 'Show posts' }))
    await userEvent.click(await screen.findByRole('button', { name: /Spring sale/ }))
    expect(await screen.findByText('opened post')).toBeTruthy()
    const imp = calls.find((c) => new URL(c.url).pathname === '/api/v1/saved/imports' && c.method === 'POST')!
    expect(await imp.json()).toEqual({ account_id: 1, message_id: 7 })
  })

  it('shows why the entries could not be loaded', async () => {
    mockApi({
      'GET /api/v1/accounts': () => page([account({ id: 1, first_name: 'Alice' })]),
      'POST /api/v1/saved/lists': () => json(202, { id: 'L1', status: 'pending', items: [], error_code: null, error_text: null }),
      'GET /api/v1/saved/lists/L1': () => json(200, { id: 'L1', status: 'failed', items: [], error_code: 'SESSION_DEAD', error_text: 'x' }),
    })
    renderApp(<SavedImportDialog open onOpenChange={() => {}} />)
    await screen.findByRole('option', { name: '@alice · Alice' })
    await userEvent.selectOptions(screen.getByLabelText('Account'), '1')
    await userEvent.click(screen.getByRole('button', { name: 'Show posts' }))
    expect((await screen.findByRole('alert')).textContent).toContain('no longer valid')
  })
})
