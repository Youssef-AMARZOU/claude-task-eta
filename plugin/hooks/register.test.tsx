import { expect, mock, test } from 'claude-code/testing'

import type { View } from '../types'

const VIEW: View = {
  busy: true, visible: true, tone: 'run', title: 'Render reel', step: 'Step 1 of 2: Download', pct: 76,
  headline: '7 min left', badge: '', note: 'Ends around 18:30',
  steps: [{ label: 'Download', status: 'running' }, { label: 'Transcribe', status: 'pending' }],
  rows: [['Average speed', '1.4 MiB/s'], ['Elapsed', '3 min']],
  others: [], words: { details: 'Details', hide: 'Hide', also: 'Also running' },
}
// The last line a stream prints, with a view that is easy to check. The kit
// waits in real time while a stream stays open, so drawing tests let it end.
const LAST: View = { ...VIEW, busy: false }
const ENDED: View = { ...VIEW, busy: false, tone: 'done', pct: 100, headline: 'Finished', step: '' }
const LOG = '/tmp/claude-1/p/s1/tasks/b1.output'
const BAND = {
  plugin: 'task-eta-strip', component: 'AbovePrompt',
  props: { hasSurvey: false, isCollapsed: false, isWorking: false, maxRows: 10, bodyColumns: 80, scroll: { offset: 0, bodyRows: 9 }, view: {} },
} as const
const PANE = {
  plugin: 'task-eta-strip', component: 'Pane', requestId: 'task-eta-strip',
  props: { title: 'Task', isFocused: false, bodyColumns: 40, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const

type Run = { argv: readonly string[]; stdin?: string }

/** Stands for the engine and the CLI. `lines` is what --watch prints. */
function world(on: any, { lines = [VIEW, ENDED] as unknown[], background = true, spawnFails = false, installed = 'claude-task-eta', held = false, once = [] as (object | null)[] } = {}) {
  const clock = mock.clock(on)
  const seen = { spawns: [] as (readonly string[])[], runs: [] as Run[], opened: 0, beat: 0 }
  let wake = () => {}
  let release = () => {}
  const end = () => release() // a held command runs until end()
  /** Lets the CLI print its next line. */
  const tick = async () => { seen.beat += 1; wake(); await clock.settle() }
  on('session.start', (_: any, e: any) => ({ cwd: e.cwd }))
  on('ui.open', () => { seen.opened += 1; return { value: { isPlaced: true } } })
  on('process.hookEnv', () => ({ value: { CLAUDE_CODE_SESSION_ID: 's1' } }))
  on('tool.call', async () => { if (held) await new Promise<void>(go => { release = go }); return ({ result: { stdout: 'ok', stderr: '', interrupted: false, ...(background ? { backgroundTaskId: 'b1', backgroundOutputPath: LOG } : {}) } }) })
  on('process.spawn', async function* (_: any, e: any) {
    seen.spawns.push(e.argv)
    if (spawnFails) throw new Error('ENOENT')
    for (const [i, line] of lines.entries()) {
      while (seen.beat < i) await new Promise<void>(go => { wake = go })
      const text = typeof line === 'string' ? line : JSON.stringify(line) + '\n'
      yield { stream: 'stdout', text: text.slice(0, 9) } // a line may come in two pieces
      yield { stream: 'stdout', text: text.slice(9) }
    }
    return { value: { code: 0, signal: null } }
  })
  on('process.run', (_: any, e: any) => {
    if (e.argv.at(-1) === '--help') return { value: { exitCode: e.argv[0] === installed ? 0 : 1, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
    seen.runs.push({ argv: e.argv, stdin: e.stdin ?? e.init?.stdin })
    if (e.argv.includes('attach')) return { value: { exitCode: 4, stdout: '', stderr: 'no pipeline', isStdoutTruncated: false, isStderrTruncated: false } }
    const next = once.shift()
    if (!next) throw new Error('ENOENT')
    return { value: { exitCode: 0, stdout: JSON.stringify(next), stderr: '', isStdoutTruncated: false, isStderrTruncated: false } }
  })
  return { clock, seen, tick, end }
}

const launch = ($: any, tool = 'Bash', command = 'aria2c x') => $.tool.call({ tool, command, run_in_background: true })
const bar = async (ui: any) => (await ui.find({ type: 'Box' }))?.text ?? ''

test('hidden and idle until a background task starts', async ($, on) => {
  const { clock, seen } = world(on, { background: false })
  on('ui.render', ($: any, e: any) => { const { Text } = $.ui.resolve(e); return <Text>engine</Text> })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ran: any = await launch($)
  await clock.settle()
  expect(ran.result.stdout).toBe('ok')
  expect(seen.spawns.length + seen.runs.length).toBe(0)
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text' }))?.text).toBe('engine')
  await ui.unmount()
})

for (const tool of ['Bash', 'PowerShell']) {
  test(`${tool}: attaches the log and draws the strip on each surface`, async ($, on) => {
    const { clock, seen } = world(on, { lines: [LAST] })
    await launch($, tool)
    await clock.settle()
    expect(seen.runs[0]?.argv).toEqual(['claude-task-eta', 'attach', '--session', 's1', '--file', LOG])
    expect(seen.spawns).toEqual([['claude-task-eta', '--json', '--watch', '--session', 's1']])
    for (const surface of ['terminal', 'desktop', 'vscode', 'mobile'] as const) {
      const ui = await $.ui.mount({ ...BAND, surface })
      const text = await bar(ui)
      expect(text).toContain('Render reel, Step 1 of 2: Download')
      expect(text).toContain('76%, 7 min left')
      await ui.press({ key: 'details' })
      await ui.unmount()
    }
    expect(seen.opened).toBe(4)
  })
}

test('without the installed command, it uses the copy in the plugin', async ($, on) => {
  const { clock, seen } = world(on, { lines: [LAST], installed: 'python3' })
  await launch($)
  await clock.settle()
  const argv = seen.spawns[0] ?? []
  expect(argv.slice(0, 2)).toEqual(['python3', '-B'])
  expect(argv[2]).toMatch(/\/cli\/main\.py$/)
  expect(argv.slice(3)).toEqual(['--json', '--watch', '--session', 's1'])
})

const NOTHING: View = { ...VIEW, visible: false, tone: 'idle', title: 'claude-task-eta', step: '', pct: null, steps: [], rows: [] }
const text = async (ui: any) => (await ui.find({ type: 'Box' }))?.text ?? ''

test('an ordinary install shows its name and time, then goes', async ($, on) => {
  const { clock, end } = world(on, { background: false, held: true, lines: [{ ...NOTHING, busy: false, live: [] }] })
  const ran = $.tool.call({ tool: 'Bash', command: 'npm ci --token=SECRET', description: 'Install dependencies' } as any)
  await clock.advance(4000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ key: 'hide' })).toBeUndefined()
  await clock.advance(58_000)
  expect(await text(ui)).toContain('Install dependencies')
  expect(await text(ui)).toMatch(/1:0[12]/)
  end()
  await ran
  await clock.settle()
  expect(await ui.find({ key: 'hide' })).toBeUndefined()
  await ui.unmount()
})

test('an install shows the file, its figures and the list', async ($, on) => {
  const install = { phase: 'Downloading torch 2.16.0', facts: ['297.8 MB / 547.2 MB', '118.0 MB/s', '2 s left'],
    files: [{ name: 'numpy 2.6.0', size: '16.4 MB', over: true }, { name: 'torch 2.16.0', size: '547.2 MB', over: false }] }
  const { clock, seen, tick, end } = world(on, { background: false, held: true, lines: [
    { ...NOTHING, visible: true, pct: 54, install, live: ['f1'] }, { ...NOTHING, busy: false, live: [] }] })
  const ran = $.tool.call({ tool: 'Bash', command: 'pip install torch | tail -3', description: 'Install torch' } as any)
  await clock.advance(6000)
  expect(seen.spawns[0]?.slice(-2)).toEqual(['--expect', 'pip'])
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  for (const part of ['Downloading torch 2.16.0', '54%', '297.8 MB / 547.2 MB', '2 s left']) expect(await text(ui)).toContain(part)
  await ui.unmount()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  for (const part of [/54%/, /numpy 2\.6\.0: 16\.4 MB/, /Install torch/]) expect(await pane.find({ type: 'Text', text: part })).toBeDefined()
  await pane.unmount()
  end()
  await ran
  await tick()
  await clock.settle()
})

test('an installer called by its full path on Windows is recognized', async ($, on) => {
  const { clock, end } = world(on, { background: false, held: true, lines: [{ ...NOTHING, busy: false }] })
  const command = '& "C:\\Tools\\uv.exe" --no-cache pip install torch'
  const ran = $.tool.call({ tool: 'PowerShell', command, description: 'Install torch' } as any)
  await clock.advance(8000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await text(ui)).toContain('Install torch')
  end()
  await ran
  await ui.unmount()
})

test('a command without a description never shows its arguments', async ($, on) => {
  const { clock, end } = world(on, { background: false, held: true, lines: [{ ...NOTHING, busy: false }] })
  const ran = $.tool.call({ tool: 'Bash', command: '/usr/bin/npm ci --token=SECRET' } as any)
  await clock.advance(8000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await text(ui)).toContain('npm')
  expect(await text(ui)).not.toContain('SECRET')
  end()
  await ran
  await ui.unmount()
})

test('a command that is no install and reports nothing shows nothing', async ($, on) => {
  const { clock, end } = world(on, { background: false, held: true, lines: [{ ...NOTHING, busy: false }] })
  const ran = $.tool.call({ tool: 'Bash', command: 'python --version; df -h', description: 'Check versions' } as any)
  await clock.advance(9000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await ui.find({ key: 'hide' })).toBeUndefined()
  end()
  await ran
  await ui.unmount()
})

test('a silent background install shows until its log ends', async ($, on) => {
  const { clock, tick } = world(on, { lines: [{ ...NOTHING, live: ['b1'] }, { ...NOTHING, live: [] }, { ...NOTHING, busy: false, live: [] }] })
  await launch($, 'Bash', 'npm ci')
  await clock.settle()
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await text(ui)).toContain('npm')
  await tick()
  expect(await ui.find({ key: 'hide' })).toBeUndefined()
  await tick()
  await ui.unmount()
})

test('the pane lists steps, speed and elapsed time', async ($, on) => {
  const { clock } = world(on, { lines: [{ ...LAST, others: [{ label: 'big.zip', pct: 12 }] }] })
  await launch($)
  await clock.settle()
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  for (const text of [/1\. Download/, /2\. Transcribe/, /1\.4 MiB\/s/, /3 min/, /big\.zip: 12%/]) {
    expect(await ui.find({ type: 'Text', text })).toBeDefined()
  }
  await ui.unmount()
})

test('slow, stopped and unknown states read plainly', async ($, on) => {
  const { clock, tick } = world(on, { lines: [
    { ...VIEW, tone: 'dip', headline: '76% done', badge: 'Slower than usual' },
    { ...VIEW, pct: null, headline: 'Estimating time left' },
    { ...VIEW, busy: false, tone: 'stopped', headline: 'Stopped' },
  ] })
  await launch($)
  await clock.settle()
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await bar(ui)).toContain('76%, slower than usual')
  await tick()
  expect(await bar(ui)).toContain('Estimating time left')
  await tick()
  expect(await bar(ui)).toContain('76%, stopped')
  await ui.unmount()
})

test('the result stays a minute, then the strip goes', async ($, on) => {
  const { clock, seen, tick } = world(on)
  await launch($)
  await clock.settle()
  await tick()
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect(await bar(ui)).toContain('100%, finished')
  await clock.advance(61_000)
  expect(await ui.find({ key: 'details' })).toBeUndefined()
  expect(seen.spawns.length).toBe(1)
  await ui.unmount()
})

test('Hide lasts until the next background task', async ($, on) => {
  const { clock } = world(on, { lines: [LAST] })
  await launch($)
  await clock.settle()
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  await ui.press({ key: 'hide' })
  expect(await ui.find({ key: 'details' })).toBeUndefined()
  await launch($)
  await clock.settle()
  expect(await ui.find({ key: 'details' })).toBeDefined()
  await ui.unmount()
})

test('two tasks share one process at a time', async ($, on) => {
  const { clock, seen, tick } = world(on, { lines: [VIEW, ENDED] })
  await launch($)
  await launch($)
  await clock.settle()
  expect(seen.spawns.length).toBe(1)
  await tick()
  expect(seen.spawns.length).toBe(2) // one more look for the second task
})

test('without streaming it polls, handing samples back on stdin', async ($, on) => {
  const { clock, seen } = world(on, { spawnFails: true, once: [
    { ...VIEW, history: { b1: { samples: [[1, 2]] } } }, { ...VIEW, pct: 80, history: {} }, { ...ENDED, history: {} }, { ...ENDED, history: {} },
  ] })
  await launch($)
  await clock.advance(2000)
  const polls = () => seen.runs.filter(r => r.argv.includes('--history'))
  expect(polls().map(r => r.stdin)).toEqual(['', '{"b1":{"samples":[[1,2]]}}'])
  expect(JSON.stringify(polls().map(r => r.argv))).not.toContain('samples')
  await clock.advance(20_000)
  expect(polls().length).toBe(4) // it stops once nothing is running
})

test('a stream cut in the middle goes on by polling', async ($, on) => {
  const { clock, tick } = world(on, { lines: [VIEW, '{"busy": tru\n'], once: [{ ...ENDED, history: {} }, { ...ENDED, history: {} }] })
  await launch($)
  await clock.settle()
  await tick()
  await clock.advance(4000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await bar(ui)).toContain('100%, finished')
  await ui.unmount()
})

test('a missing command says so and never disturbs the task', async ($, on) => {
  const { clock } = world(on, { spawnFails: true })
  const ran: any = await launch($)
  expect(ran.result.backgroundTaskId).toBe('b1')
  await clock.advance(8000)
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await bar(ui)).toContain('claude-task-eta: progress is unavailable')
  await ui.unmount()
})

test('a view stored by another version is declined', async ($, on) => {
  on('state.get', (_: any, e: any, next: any) => e.key === 'view' ? { value: { value: { shape: 'view-0', value: { pct: 'old' } }, version: 1 } } : next(e))
  const ui = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await ui.find({ type: 'Text' }))?.text).toBe('No background task.')
  await ui.unmount()
})

test('two installs in a row both show, whichever comes first', async ($, on) => {
  const idle = { ...NOTHING, busy: false, live: [] }
  const { clock, end } = world(on, { background: false, held: true, lines: [idle] })
  const ui = await $.ui.mount({ ...BAND, surface: 'desktop' })
  for (const [tool, command] of [
    ['PowerShell', 'pip install --help; Start-Sleep -Seconds 20'], ['PowerShell', 'uv pip install --help; Start-Sleep -Seconds 20'],
    ['Bash', 'uv pip install --help; sleep 20'], ['Bash', 'pip install --help; sleep 20'],
  ]) {
    const ran = $.tool.call({ tool, command, description: `Run ${command}` } as any)
    await clock.advance(8000)
    expect(await text(ui)).toContain(`Run ${command}`)
    end()
    await ran
    await clock.settle()
    expect(await ui.find({ key: 'hide' })).toBeUndefined()
  }
  await ui.unmount()
})
