// 回测任务跨页同步：策略管理里的「运行回测」和回测工作台共用同一个任务。
// 后端任务池本来就是一份（/api/backtest/jobs），这里负责前端把「当前任务」这件事对齐：
// 谁提交任务就往 localStorage 写一条记录，同时用 BroadcastChannel 广播给已经打开的页面。

export type JobRef = {
  id: string
  strategy?: string
  scope?: string
  created: number
  params?: Record<string, unknown>
  origin?: string
}

const ID_KEY = 'qlab_last_job'
const META_KEY = 'qlab_last_job_meta'
const PARAMS_KEY = 'qlab_bt_params'
const CHANNEL = 'qlab-job-sync'

type Msg = { type: 'job'; ref: JobRef } | { type: 'done'; ref: JobRef }

let channel: BroadcastChannel | null = null
function ch(): BroadcastChannel | null {
  if (typeof BroadcastChannel === 'undefined') return null
  if (!channel) channel = new BroadcastChannel(CHANNEL)
  return channel
}

export function readJobRef(): JobRef | null {
  try {
    const raw = localStorage.getItem(META_KEY)
    if (!raw) return null
    const ref = JSON.parse(raw) as JobRef
    return ref && ref.id ? ref : null
  } catch {
    return null
  }
}

export function publishJob(ref: JobRef): void {
  try {
    localStorage.setItem(ID_KEY, ref.id)
    localStorage.setItem(META_KEY, JSON.stringify(ref))
    if (ref.params) localStorage.setItem(PARAMS_KEY, JSON.stringify(ref.params))
  } catch { /* 隐私模式下写不进去也不影响后端任务 */ }
  const msg: Msg = { type: 'job', ref }
  ch()?.postMessage(msg)
  // 同页面的组件（顶栏、工作台）也要立刻知道，BroadcastChannel 不会回给自己
  window.dispatchEvent(new CustomEvent('qlab-job', { detail: msg }))
}

export function publishDone(ref: JobRef): void {
  ch()?.postMessage({ type: 'done', ref } as Msg)
}

/** 订阅别的页面提交/结束回测，返回取消订阅函数。 */
export function subscribeJob(cb: (msg: Msg) => void): () => void {
  const c = ch()
  const onMsg = (ev: MessageEvent<Msg>) => { if (ev.data && ev.data.type) cb(ev.data) }
  const onLocal = (ev: Event) => {
    const detail = (ev as CustomEvent<Msg>).detail
    if (detail && detail.type) cb(detail)
  }
  const onStorage = (ev: StorageEvent) => {
    if (ev.key !== ID_KEY || !ev.newValue) return
    const ref = readJobRef()
    if (ref && ref.id === ev.newValue) cb({ type: 'job', ref })
  }
  c?.addEventListener('message', onMsg)
  window.addEventListener('storage', onStorage)
  window.addEventListener('qlab-job', onLocal)
  return () => {
    c?.removeEventListener('message', onMsg)
    window.removeEventListener('storage', onStorage)
    window.removeEventListener('qlab-job', onLocal)
  }
}

export function lastJobId(): string | null {
  try { return localStorage.getItem(ID_KEY) } catch { return null }
}
