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
    (name) => name.endsWith('/client') ? { getToken: () => null } : name.startsWith('.') ? load(path.join(path.dirname(filename), `${name}.ts`)) : require(name),
    exports,
  )
  return exports
}

const root = process.env.FORGEFLOW_FRONTEND_ROOT || path.join(__dirname, '..')
const { detailToStages, deriveMissingInputs, deliveryState } = load(path.join(root, 'src/views/runs/realRun.ts'))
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

test('polling never invents a completion while running or awaiting approval', () => {
  const { synthEvents } = load(path.join(root, 'src/hooks/useRunEvents.ts'))
  for (const status of ['running', 'queued', 'awaiting_approval']) {
    assert.deepEqual(synthEvents({ run_id: 'r', status }).map(e => e.type), ['run.started'])
  }
  assert.equal(synthEvents({ run_id: 'r', status: 'completed' }).at(-1).type, 'run.completed')
})

test('SSE overflow and early EOF trigger recovery, only a terminal event finishes', async (t) => {
  const { subscribeRunEvents } = load(path.join(root, 'src/api/sse.ts'))
  const fetch = global.fetch
  t.after(() => { global.fetch = fetch })
  for (const [body, expected] of [
    ['data: {"event":"error","reason":"subscriber_overflow"}\n\ndata: [DONE]\n\n', 'error'],
    ['data: {"type":"run.started"}\n\n', 'error'],
    ['data: [DONE]\n\n', 'error'],
    ['data: {"type":"run.completed"}\n\ndata: [DONE]\n\n', 'done'],
  ]) {
    global.fetch = async () => new Response(body)
    const result = await new Promise(resolve => subscribeRunEvents('r', {
      onDone: () => resolve('done'), onError: () => resolve('error'),
    }))
    assert.equal(result, expected)
  }
})

test('approval and active statuses take precedence over a stale completion timestamp', () => {
  for (const completed_at of [null, '2026-10-07T08:00:05Z']) {
    for (const status of ['awaiting_approval', 'pending_approval', 'paused']) {
      assert.equal(deliveryState({ status, completed_at }).state, 'need_approval')
    }
    assert.equal(deliveryState({ status: 'running', completed_at }).state, 'waiting')
    assert.equal(deliveryState({ status: 'failed', completed_at }).state, 'failed')
  }
})
