import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { it } from 'node:test'
import { accessPath } from '../src/catalog.ts'
import { renderPythonDeclarations } from '../src/python-declarations.ts'

it('produces working Python declarations with exact JSON keys and nested input and output types', () => {
  const schema = {
    name: 'read', description: 'Read a fictional entry.',
    parameters: { type: 'object', properties: {
      'display-name': { type: 'string' }, class: { type: 'boolean' }, __secret: { type: 'integer' },
      choice: { oneOf: [{ type: 'string', enum: ['ready', 'closed'] }, { type: 'null' }] },
      rows: { type: 'array', items: { type: 'object', properties: { count: { type: 'integer' } }, required: ['count'] } },
    }, required: ['display-name', 'rows'], additionalProperties: false },
    output: { oneOf: [{ type: 'integer' }, { type: 'object', properties: { value: { type: 'string' } }, required: ['value'] }] },
  }
  const special = ['list', 'describe', '_private', 'class', 'with-space', 'K']
  const declaration = renderPythonDeclarations([schema, ...special.map(name => ({ ...schema, name }))])
  for (const name of special) {
    assert.equal(accessPath(name), `tools[${JSON.stringify(name)}](...)`)
    assert.ok(declaration.includes(`# tools[${JSON.stringify(name)}](args:`))
  }
  const check = `
from typing import get_args, get_origin, get_type_hints, is_typeddict, Literal
hints = get_type_hints(Tools.read, include_extras=True)
args = hints['args']
assert args.__required_keys__ == {'display-name', 'rows'}, args.__required_keys__
assert args.__optional_keys__ == {'class', '__secret', 'choice'}, args.__optional_keys__
assert args.__annotations__['display-name'] is str
assert get_args(args.__annotations__['__secret']) == (int,)
rows = get_args(args.__annotations__['rows'])[0]
assert rows.__required_keys__ == {'count'} and rows.__annotations__['count'] is int
choice = get_args(args.__annotations__['choice'])[0]
assert type(None) in get_args(choice) and any(get_origin(x) is Literal and get_args(x) == ('ready', 'closed') for x in get_args(choice))
integer, record = get_args(hints['return'])
assert integer is int and is_typeddict(record) and record.__annotations__['value'] is str
`
  const result = spawnSync(process.env.DSH_PY ?? 'python3', ['-I', '-'], { input: declaration + check, encoding: 'utf8' })
  assert.ifError(result.error)
  assert.equal(result.status, 0, result.stderr)
})
