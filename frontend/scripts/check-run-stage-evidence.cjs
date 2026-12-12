const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const test = require('node:test')
const ts = require('typescript')

function load(filename) {
  const source = fs.readFileSync(filename, 'utf-8')
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText
  const exports = {}
  new Function('require', 'exports', code)(
    (name) => name.startsWith('.') ? load(path.join(path.dirname(filename), `${name}.ts`)) : require(name),
    exports,
  )
  return exports
}

const root = process.env.FORGEFLOW_FRONTEND_ROOT || path.join(__dirname, '..')
const { detailToStages, deriveMissingInputs } = load(path.join(root, 'src/views/runs/realRun.ts'))
const invocations = [
  { step_id: 'run:0:0', tool: 'docs.parse', summary: '旧尝试', latency_ms: 8, executed: true },
  { step_id: 'run:1:0', tool: 'docs.parse', summary: '实际结果', latency_ms: 31, executed: true },
]

test('blocked reasons never come from another replan attempt', () => {
  const records = invocations.map((v) => ({ ...v, payload: { reason: v.summary } }))
  function reason(step_id, calls = records) {
    return deriveMissingInputs({
      run_id: 'run',
      steps: [{ step_id, index: 0, status: 'blocked', tool: 'docs.parse' }],
      tool_invocations: calls,
    })[0].reason
  }
  assert.equal(reason('run:1:0'), '实际结果')
  assert.equal(reason('run:2:0'), '')
  assert.equal(reason(undefined), '')
  assert.equal(reason(undefined, [records[0]]), '旧尝试')
})

test('a blocked step cannot take a reason or label from a different plan attempt', () => {
  const plans = invocations.map((v) => ({
    step_id: v.step_id, index: 0, tool: v.tool, note: v.summary, blocked_reason: v.summary,
  }))
  function missing(step_id) {
    return deriveMissingInputs({
      run_id: 'run',
      steps: [{ step_id, index: 0, status: 'blocked', tool: 'docs.parse' }],
      plan: { steps: plans },
    })[0]
  }
  assert.equal(missing('run:1:0').reason, '实际结果')
  assert.equal(missing('run:1:0').label, '实际结果')
  assert.equal(missing('run:2:0').reason, '')
  assert.equal(missing(undefined).reason, '')
})

test('an indexed step uses evidence from its own replan attempt', () => {
  const [stage] = detailToStages({
    run_id: 'run',
    steps: [{ step_id: 'run:1:0', index: 0, status: 'ok', tool: 'docs.parse' }],
    tool_invocations: invocations,
  })
  assert.equal(stage.summary, '实际结果')
  assert.equal(stage.durationMs, 31)
})

test('a legacy step without an ID never guesses between attempts', () => {
  const details = {
    run_id: 'run',
    steps: [{ index: 0, note: '仅显示记录的步骤描述', status: 'ok', tool: 'docs.parse' }],
  }
  const [ambiguous] = detailToStages({ ...details, tool_invocations: invocations })
  const [unique] = detailToStages({ ...details, tool_invocations: [invocations[1]] })
  assert.equal(ambiguous.summary, '仅显示记录的步骤描述')
  assert.equal(ambiguous.durationMs, null)
  assert.equal(unique.summary, '实际结果')
})
