import { afterEach } from 'vitest'
import { cleanup } from '@testing-library/react'
import './test-request'

// jsdom has no layout: scrolling is a no-op instead of a "not implemented" error in the output.
window.scrollTo = () => {}

afterEach(() => cleanup())
