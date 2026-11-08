// Apply the saved theme before the first paint (no light flash in dark mode). A file, not an inline script, so the
// production Content-Security-Policy can forbid inline scripts.
try {
  var t = localStorage.getItem('theme')
  if (t === 'dark' || ((!t || t === 'system') && matchMedia('(prefers-color-scheme: dark)').matches)) {
    document.documentElement.classList.add('dark')
  }
} catch (e) {}
