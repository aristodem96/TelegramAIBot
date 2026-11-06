import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { authStore } from '@/auth/store'
import i18n from '@/i18n'

import { LoginPage } from './LoginPage'

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } })

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => authStore.reset())
afterEach(async () => {
  vi.unstubAllGlobals()
  await act(() => i18n.changeLanguage('uk'))
})

it('shows the error of the API in the interface language', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json(401, { code: 'INVALID_CREDENTIALS', message: 'Wrong e-mail or password', params: {} })),
  )
  await act(() => i18n.changeLanguage('en'))
  renderPage()
  await userEvent.type(screen.getByLabelText('Email'), 'a@x.io')
  await userEvent.type(screen.getByLabelText('Password'), 'wrong pass')
  await userEvent.click(screen.getByRole('button', { name: 'Log in' }))
  expect((await screen.findByRole('alert')).textContent).toBe('Wrong email or password.')
})

it('speaks Ukrainian by default and switches to Russian', async () => {
  renderPage()
  expect(screen.getByRole('button', { name: 'Увійти' })).toBeTruthy()
  await act(() => i18n.changeLanguage('ru'))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Войти' })).toBeTruthy())
})

it('an unknown error code falls back to a generic text', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json(500, { code: 'SOMETHING_NEW', message: 'x', params: {} })))
  renderPage()
  await userEvent.type(screen.getByLabelText('Електронна пошта'), 'a@x.io')
  await userEvent.type(screen.getByLabelText('Пароль'), 'whatever pass')
  await userEvent.click(screen.getByRole('button', { name: 'Увійти' }))
  expect((await screen.findByRole('alert')).textContent).toBe('Щось пішло не так.')
})
