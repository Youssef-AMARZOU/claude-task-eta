import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { Lasting, View } from '../types'

const CLI = 'claude-task-eta'
const PANE = 'task-eta-strip'
const POLL_MS = 2000
const LINGER_MS = 60_000
const MAX_FAILURES = 3
const LASTS_MS = 5000

const view = atom({ plugin: 'task-eta-strip', key: 'view' } as const, null, { shape: 'view-1' })
const isHidden = atom({ plugin: 'task-eta-strip', key: 'isHidden' } as const, false)
const lasting = atom({ plugin: 'task-eta-strip', key: 'lasting' } as const, [] as Lasting[], { shape: 'lasting-1' })
const history = atom({ plugin: 'task-eta-strip', key: 'history' } as const, '')

const COLORS = { idle: 'inactive', run: undefined, dip: 'warning', warn: 'warning', done: 'success', fail: 'error', stopped: 'inactive' } as const
const MARKS = { pending: '○', running: '●', done: '✓', failed: '✕' } as const

const UNAVAILABLE: View = {
  busy: false, visible: true, tone: 'idle', title: CLI, step: '', pct: null, badge: '',
  headline: 'progress is unavailable',
  note: 'Python 3.9 or later was not found. See Install in the README.',
  steps: [], rows: [], others: [], words: { details: 'Details', hide: 'Hide', also: '' },
}

// These guard this copy's own loop. A reload ends the loop and resets them.
let isFollowing = false
let isAskedAgain = false
let hasWarned = false
let lastId = 0
let ticker: { cancel(): void } | undefined
const commands = new Map<string, { title: string; startedAt: number; isBackground: boolean; isSeen: boolean; installer: string }>()
let found: readonly string[] | undefined

/** The copy that a packaged plugin holds in cli/, else the installed command. */
async function command($: EngineInterface): Promise<readonly string[]> {
  if (found) return found
  const main = `${$.plugin.root}/cli/main.py`
  for (const argv of [['python3', '-B', main], ['python', '-B', main], ['py', '-B', main], [CLI]]) {
    const ran = await $.process.run([...argv, '--help'], { timeoutMs: 10_000 }).catch(() => undefined)
    if (ran?.exitCode === 0) return (found = argv)
  }
  return [CLI] // missing: the strip says so
}

/** Lists the commands that last, for those that report no progress. */
async function tick($: EngineInterface) {
  const now = await $.clock.now()
  const list = [...commands].map(([id, c]) => ({ id, title: c.title, seconds: Math.floor((now - c.startedAt) / 1000) }))
  await update($, lasting, () => list)
  if (list.length === 0) {
    ticker?.cancel()
    ticker = undefined
  } else ticker ??= $.clock.every(1000, () => void tick($).catch(() => undefined))
}

/** Never the command itself, which may hold a password: only its program. */
function nameOf(e: object): string {
  const { description, command: line } = e as { description?: unknown; command?: unknown }
  if (typeof description === 'string' && description.trim()) return description.trim().slice(0, 80)
  const program = typeof line === 'string' ? line.trim().split(/\s/)[0] ?? '' : ''
  return /^[\w.\/\\-]+$/.test(program) ? (program.split(/[\\/]/).pop() ?? '').slice(0, 40) || 'Command' : 'Command'
}

// After the name: .exe or .cmd, the end of a quoted path, then options such as "--no-cache" or "--prefix web".
const REST = String.raw`(?:\.exe|\.cmd)?["']?\s+(?:-\S+\s+(?:[^-\s]\S*\s+)?)*?`
const INSTALLERS = [
  ['uv', new RegExp(String.raw`\buv${REST}(?:pip\s+install|sync|add)\b`)],
  ['pip', new RegExp(String.raw`\bpip(?:\d[\d.]*)?${REST}(?:install|download)\b`)],
  ['npm', new RegExp(String.raw`\bnpm${REST}(?:install|i|ci|add|update|create)\b`)],
] as const

/** Only the installer's name leaves this function, never the command. */
function installerOf(e: object): string {
  const line = (e as { command?: unknown }).command
  return typeof line === 'string' ? INSTALLERS.find(([, form]) => form.test(line))?.[0] ?? '' : ''
}

/** What to tell the CLI: useful when the command hides its own output. */
function expected(): string[] {
  const tool = [...commands.values()].find(c => c.installer)?.installer
  return tool ? ['--expect', tool] : []
}

function clock(seconds: number): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  const [h, m, s] = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`
}

/** Drops the background commands that the CLI no longer sees running. */
async function settle($: EngineInterface, live: readonly string[] | undefined) {
  let hasChanged = false
  for (const [id, c] of commands) {
    if (!c.isBackground) continue
    if (live?.includes(id)) c.isSeen = true
    else if (!live || c.isSeen) hasChanged = commands.delete(id)
  }
  if (hasChanged) await tick($)
}

async function show($: EngineInterface, next: View) {
  if (next.live) await settle($, next.live)
  const now = await read($, view)
  // The CLI writes every second; redraw only when something changed.
  if (JSON.stringify(now) !== JSON.stringify(next)) await update($, view, () => next)
}

/** Streams the CLI. False when it did not reach a proper end. */
async function stream($: EngineInterface, session: string): Promise<boolean> {
  let rest = ''
  let hasEnded = false
  try {
    const argv = [...(await command($)), '--json', '--watch', '--session', session, ...expected()]
    for await (const chunk of $.process.spawn({ argv })) {
      if (chunk.stream !== 'stdout') continue
      const lines = (rest + chunk.text).split('\n')
      rest = lines.pop() ?? ''
      const last = lines.pop()
      if (last === undefined) continue
      const next = JSON.parse(last) as View
      await show($, next)
      hasEnded = !next.busy
    }
  } catch {
    return false
  }
  return hasEnded
}

/** One read-only call. Speed history goes through stdin, never arguments. */
async function pollOnce($: EngineInterface, session: string): Promise<boolean> {
  const { exitCode, stdout } = await $.process.run([...(await command($)), '--json', '--history', '--session', session, ...expected()], {
    stdin: await read($, history),
    timeoutMs: 10_000,
  })
  if (exitCode !== 0) throw new Error(`exit ${exitCode}`)
  const { history: samples, ...next } = JSON.parse(stdout) as View & { history: unknown }
  await update($, history, () => JSON.stringify(samples))
  await show($, next)
  return next.busy
}

function poll($: EngineInterface, session: string): Promise<void> {
  return new Promise(resolve => {
    let isCalling = false
    let quiet = 0
    let failures = 0
    const tick = async () => {
      if (isCalling) return
      isCalling = true
      try {
        quiet = (await pollOnce($, session)) ? 0 : quiet + 1
        failures = 0
      } catch {
        failures += 1
        await update($, history, () => '') // a refused history must not block the next call
      }
      isCalling = false
      if (failures >= MAX_FAILURES && !hasWarned) {
        hasWarned = true
        await show($, UNAVAILABLE)
      }
      if (failures >= MAX_FAILURES || quiet >= 2) {
        timer.cancel()
        resolve()
      }
    }
    const timer = $.clock.every(POLL_MS, () => void tick())
    void tick()
  })
}

/** Runs only while something is in progress, one loop at a time. */
async function follow($: EngineInterface, session: string) {
  isAskedAgain = true
  if (isFollowing) return
  isFollowing = true
  try {
    while (isAskedAgain) {
      isAskedAgain = false
      if (!(await stream($, session))) await poll($, session)
    }
  } finally {
    isFollowing = false
  }
  await settle($, undefined)
  await update($, history, () => '')
  $.clock.after(LINGER_MS, () => {
    if (!isFollowing) void update($, view, () => null)
  })
}

async function begin($: EngineInterface, log?: string) {
  const session = (await $.process.hookEnv()).CLAUDE_CODE_SESSION_ID
  if (!session) return
  if (log) {
    // Refused when Claude announced no steps: the CLI then finds the log alone.
    await $.process.run([...(await command($)), 'attach', '--session', session, '--file', log]).catch(() => undefined)
  }
  await follow($, session)
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await tick($) // forgets what a previous copy listed
    // After a hot reload, go on with the task that was in progress.
    if ((await read($, view))?.busy) void begin($).catch(() => undefined)
    return started
  })

  on('tool.call', { tool: /^(Bash|PowerShell)$/ }, async ($, e, next) => {
    const startedAt = await $.clock.now()
    const id = `#${(lastId += 1)}`
    const title = nameOf(e)
    const installer = installerOf(e)
    const timer = $.clock.after(LASTS_MS, () => {
      // A bare timer helps nobody: only an install is worth one until its figures come.
      if (installer) commands.set(id, { title, startedAt, isBackground: false, isSeen: false, installer })
      void update($, isHidden, () => false).then(() => tick($)).then(() => begin($)).catch(() => undefined)
    })
    let ran
    try {
      ran = await next(e)
    } finally {
      timer.cancel()
      if (commands.delete(id)) void tick($).catch(() => undefined)
    }
    const result = ran.result as { backgroundTaskId?: unknown; backgroundOutputPath?: unknown } | undefined
    if (result?.backgroundTaskId) {
      const log = result.backgroundOutputPath
      if (installer) commands.set(String(result.backgroundTaskId), { title, startedAt, isBackground: true, isSeen: false, installer })
      await update($, isHidden, () => false)
      await tick($)
      void begin($, typeof log === 'string' ? log : undefined).catch(() => undefined)
    }
    return ran
  }).catch(($, e, next) => next(e)) // never in the way of the command

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey || (await read($, isHidden))) return next(e)
    const { Box, Button, Progress, Text } = $.ui.resolve(e)
    const now = await read($, view)
    const list = await read($, lasting)
    const oldest = list[0]
    if (now?.install && now.busy) {
      const { phase, facts } = now.install
      const name = oldest?.title ?? now.title
      return (
        <Box flexDirection="column" gap="xs">
          <Box gap="sm">
            {/* Without a value the label takes only its own width: the box keeps the buttons at the edge. */}
            <Box flexGrow={1}>
              <Progress
                label={phase}
                valueText={now.pct === null ? (oldest ? clock(oldest.seconds) : '') : `${now.pct}%`}
                {...(now.pct === null ? {} : { value: now.pct / 100 })}
                {...(COLORS[now.tone] ? { color: COLORS[now.tone] } : {})}
              />
            </Box>
            <Button key="details" label={now.words.details} onPress={() => $.ui.open({ id: PANE, title: name })} />
            <Button key="hide" label={now.words.hide} onPress={() => update($, isHidden, () => true)} />
          </Box>
          <Text dimColor>{[...facts, ...(now.pct !== null && oldest ? [clock(oldest.seconds)] : [])].join('   ')}</Text>
        </Box>
      )
    }
    if (oldest && !(now?.visible && now.busy)) {
      // Nothing reports progress: say what runs and since when, and guess nothing.
      const words = now?.words ?? UNAVAILABLE.words
      const label = oldest.title + (list.length > 1 ? ` (+${list.length - 1})` : '')
      return (
        <Box gap="sm">
          <Progress label={label} valueText={clock(oldest.seconds)} />
          {list.length > 1 && (
            <Button key="details" label={words.details} onPress={() => $.ui.open({ id: PANE, title: oldest.title })} />
          )}
          <Button key="hide" label={words.hide} onPress={() => update($, isHidden, () => true)} />
        </Box>
      )
    }
    if (!now?.visible) return next(e)

    const label = [now.title, now.step].filter(Boolean).join(', ')
    const state = now.badge || now.headline
    const text = now.pct === null ? state : `${now.pct}%, ${state.charAt(0).toLowerCase()}${state.slice(1)}`
    const isMoving = now.tone === 'run' || now.tone === 'dip' || now.tone === 'warn'

    return (
      <Box gap="sm">
        {now.pct !== null || isMoving ? (
          <Progress
            label={label}
            valueText={text}
            {...(now.pct === null ? {} : { value: now.pct / 100 })}
            {...(COLORS[now.tone] ? { color: COLORS[now.tone] } : {})}
          />
        ) : (
          <Text dimColor>
            {label}: {text}
          </Text>
        )}
        <Button key="details" label={now.words.details} onPress={() => $.ui.open({ id: PANE, title: now.title })} />
        <Button key="hide" label={now.words.hide} onPress={() => update($, isHidden, () => true)} />
      </Box>
    )
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text } = $.ui.resolve(e)
    const now = await read($, view)
    const list = await read($, lasting)
    const running = list.map(c => (
      <Text>
        {MARKS.running} {c.title}: {clock(c.seconds)}
      </Text>
    ))
    if (now?.install && now.busy) {
      const { phase, facts, files } = now.install
      return (
        <Box flexDirection="column" gap="sm">
          <Text bold>{now.pct === null ? phase : `${phase}: ${now.pct}%`}</Text>
          {facts.length > 0 && <Text>{facts.join('   ')}</Text>}
          <Box flexDirection="column">
            {files.map(file => (
              <Text dimColor={file.over}>
                {file.over ? MARKS.done : MARKS.running} {file.name}: {file.size}
              </Text>
            ))}
          </Box>
          <Box flexDirection="column">{running}</Box>
        </Box>
      )
    }
    if (list.length > 0 && !(now?.visible && now.busy)) return <Box flexDirection="column">{running}</Box>
    if (!now) return <Text dimColor>No background task.</Text>

    return (
      <Box flexDirection="column" gap="sm">
        <Text bold>{now.pct === null ? now.headline : `${now.pct}%  ${now.headline}`}</Text>
        {now.badge !== '' && <Text color="warning">{now.badge}</Text>}
        {now.note !== '' && <Text dimColor>{now.note}</Text>}
        {now.steps.length > 0 && (
          <Box flexDirection="column">
            {now.steps.map((step, i) => (
              <Text bold={step.status === 'running'} dimColor={step.status === 'pending'}>
                {MARKS[step.status]} {i + 1}. {step.label}
              </Text>
            ))}
          </Box>
        )}
        {now.rows.map(([name, value]) => (
          <Text>
            <Text dimColor>{name}: </Text>
            {value}
          </Text>
        ))}
        {now.others.length > 0 && <Text dimColor>{now.words.also}</Text>}
        {now.others.map(other => (
          <Text>
            {other.label}
            {other.pct === null ? '' : `: ${other.pct}%`}
          </Text>
        ))}
      </Box>
    )
  })
}
