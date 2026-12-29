export type Tone = 'idle' | 'run' | 'dip' | 'warn' | 'done' | 'fail' | 'stopped'

export type Install = { phase: string; facts: string[]; files: { name: string; size: string; over: boolean }[] }

/** One line of `claude-task-eta --json --watch` (or `--history`). */
export type View = {
  busy: boolean
  visible: boolean
  tone: Tone
  title: string
  step: string
  pct: number | null
  headline: string
  badge: string
  note: string
  steps: { label: string; status: 'pending' | 'running' | 'done' | 'failed' }[]
  rows: [string, string][]
  others: { label: string; pct: number | null }[]
  /** Ids of the logs whose command still runs. Older versions do not say. */
  live?: string[]
  /** What pip, npm or uv is doing, already in words. */
  install?: Install | null
  words: { details: string; hide: string; also: string }
}

/** A command that has lasted: all it needs is a name and the time since its start. */
export type Lasting = { id: string; title: string; seconds: number }

declare module 'claude-code' {
  interface PluginState {
    'task-eta-strip': {
      view: Shaped<View | null>
      isHidden: boolean
      lasting: Shaped<Lasting[]>
      /** Recent speed samples, handed back to the next poll. Opaque here. */
      history: string
    }
  }
}
