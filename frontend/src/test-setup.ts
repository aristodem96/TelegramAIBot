import { afterEach } from 'vitest'
import { cleanup } from '@testing-library/react'
import './test-request'
import { loadLanguage } from './i18n'

// Tests switch between all languages: load them up front (the app loads a language when it is chosen).
await Promise.all([loadLanguage('en'), loadLanguage('ru')])

// jsdom has no layout: scrolling is a no-op instead of a "not implemented" error in the output.
window.scrollTo = () => {}

afterEach(() => cleanup())
