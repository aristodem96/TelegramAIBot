import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import App from './App'
import { bootstrapAuth } from './auth/store'
import { languageReady } from './i18n'
import './index.css'
import { applyTheme, getTheme } from './lib/theme'

applyTheme(getTheme())
// Follow the system theme while the choice is "system".
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(getTheme()))

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
})

void bootstrapAuth()

// The texts of the visitor's language first (Ukrainian is in the bundle, the others come in separate files).
void languageReady.then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <App />
        </BrowserRouter>
      </QueryClientProvider>
    </StrictMode>,
  ),
)
