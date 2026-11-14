// Apply the saved theme before the first paint (no light flash in dark mode). A file, not an inline script, so the
// production Content-Security-Policy can forbid inline scripts.
try {
  var t = localStorage.getItem('theme')
  if (t === 'dark' || ((!t || t === 'system') && matchMedia('(prefers-color-scheme: dark)').matches)) {
    document.documentElement.classList.add('dark')
  }
} catch (e) {}

// The one place where a visitor's OWN choice moves them to another language: the home page "/" of a browser that is
// known not to be logged in ("session-hint" = "0") and whose visitor once chose Russian or English themselves (the
// language links or the settings). Never the browser's language, the country or Accept-Language: a search engine has no
// saved choice, so it always sees the page of the address it asked for. Pages with a language prefix are never moved.
try {
  var chosen = localStorage.getItem('language')
  if (location.pathname === '/' && (chosen === 'ru' || chosen === 'en') && localStorage.getItem('session-hint') === '0') {
    location.replace('/' + chosen + '/' + location.search + location.hash)
  }
} catch (e) {}
