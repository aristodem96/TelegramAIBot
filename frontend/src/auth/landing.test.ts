import { expect, it } from 'vitest'

import { landingPath } from './landing'

it('goes back to the page the user was sent away from', () => {
  expect(landingPath('/campaigns/3', 'user')).toBe('/campaigns/3')
  expect(landingPath('/admin/overview', 'owner')).toBe('/admin/overview')
  expect(landingPath('/admin/users/5', 'admin')).toBe('/admin/users/5')
})

it('does not send an ordinary user to an admin page left by someone else', () => {
  expect(landingPath('/admin/overview', 'user')).toBe('/')
  expect(landingPath('/admin', undefined)).toBe('/')
})

it('goes home without a remembered page or from the login screens', () => {
  expect(landingPath(undefined, 'user')).toBe('/')
  expect(landingPath('/login', 'user')).toBe('/')
  expect(landingPath('/register', 'owner')).toBe('/')
})
