import {expect, test} from 'vitest'
import {count, label, query} from './api'

test('serializes sheet coordinates without losing spaces or delimiters', () => {
  const params = new URLSearchParams(query({name:'Cut & fill', cell:'C4', page:0, omit:undefined}))
  expect(params.get('name')).toBe('Cut & fill')
  expect(params.get('cell')).toBe('C4')
  expect(params.get('page')).toBe('0')
  expect(params.has('omit')).toBe(false)
})

test('formats reviewer statuses and Indian number grouping', () => {
  expect(label('NEEDS_MORE_EVIDENCE')).toBe('NEEDS MORE EVIDENCE')
  expect(count(100000)).toBe('1,00,000')
})
