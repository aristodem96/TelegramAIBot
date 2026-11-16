import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot, hydrateRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'

import App from './App'
import { bootstrapAuth, hasSessionHint } from './auth/store'
import { languageReady } from './i18n'
import './index.css'
import { captureTouch } from './lib/attribution'
import { applyTheme, getTheme } from './lib/theme'
import { PLANS_KEY } from './pages/billing/queries'

applyTheme(getTheme())
// Follow the system theme while the choice is "system".
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(getTheme()))

const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } },
})

/** The tariffs the build wrote into the prerendered page: the landing page then starts with its prices, as the HTML
 * already shows them. They are fetched again straight away (`staleTime` 0), so a price changed since is corrected. */
function seedPrerenderedData() {
  const node = document.getElementById('prerendered-plans')
  if (!node?.textContent) return
  try {
    queryClient.setQueryData(PLANS_KEY, JSON.parse(node.textContent))
  } catch {
    /* a broken block is just ignored: the prices are fetched */
  }
}

// Where the visitor came from (utm_*, a tracked link, the referring site): kept in the browser until registration.
try {
  captureTouch()
} catch {
  /* never in the way of the page */
}
void bootstrapAuth()

const tree = (
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>
)

// The texts of the page's language first (Ukrainian is in the bundle, the others come in separate files).
void languageReady.then(() => {
  const root = document.getElementById('root')!
  // A prerendered page is hydrated: the markup stays and only gets alive. Exceptions: the panel's `/` for a browser that
  // has a session (the HTML holds the landing page, not the panel: it is replaced, not matched), and the app shell
  // (empty root).
  const prerendered = root.hasChildNodes() && !(location.pathname === '/' && hasSessionHint())
  if (prerendered) {
    seedPrerenderedData()
    hydrateRoot(root, tree)
  } else {
    createRoot(root).render(tree)
  }
})
