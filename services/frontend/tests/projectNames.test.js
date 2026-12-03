import test from 'node:test'
import assert from 'node:assert/strict'
import { nameTaken, store } from '../src/lib/store.js'

test('project names match exactly and editing excludes the current project', () => {
  store.proposals = [
    { id: '1', name: 'Plan A' },
    { id: '2', name: 'Second' },
  ]

  assert.equal(nameTaken('Plan A'), true)
  assert.equal(nameTaken('Plan A', '1'), false)
  assert.equal(nameTaken('Second', '1'), true)
  for (const name of ['plan A', 'PlanA', 'Plan  A', ' Plan A', 'Plan A ']) {
    assert.equal(nameTaken(name), false, name)
  }
})
