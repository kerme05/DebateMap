// Browser SSE client for DebateMap (/api/analyze and /api/roundtable).
export async function* events(base, endpoint, body, signal) {
  const response = await fetch(new URL(endpoint, base), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  if (!response.ok) {
    let problem = null
    try {
      problem = await response.json()
    } catch {
      problem = null
    }
    const message = typeof problem?.message === 'string' && problem.message
      ? problem.message
      : `请求失败（HTTP ${response.status}）`
    const retryable = typeof problem?.retryable === 'boolean'
      ? problem.retryable
      : response.status === 429 || response.status >= 500
    throw Object.assign(new Error(message), {
      code: typeof problem?.code === 'string' ? problem.code : '',
      retryable,
      status: response.status,
    })
  }
  if (!response.headers.get('content-type')?.startsWith('text/event-stream')) {
    throw new Error('接口返回了未知格式')
  }
  if (!response.body) {
    throw new Error('接口返回了空响应流')
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8', { fatal: true })
  let pending = '', id = null, seq = 0, finished = false
  try {
    while (true) {
      const { value, done } = await reader.read()
      pending += decoder.decode(value, { stream: !done })
      let boundary
      while ((boundary = pending.indexOf('\n\n')) >= 0) {
        const frame = pending.slice(0, boundary)
        pending = pending.slice(boundary + 2)
        const match = /^event: (\w+)\ndata: ([^\n]+)$/u.exec(frame)
        if (!match || finished) throw new Error('SSE 帧格式错误')
        const event = match[1], data = JSON.parse(match[2])
        id ??= data.request_id
        if (!id || data.request_id !== id || data.seq !== ++seq) throw new Error('事件序列中断')
        finished = event === 'done'
        yield { event, data }
      }
      if (done) break
    }
    if (!finished || pending) throw new Error('连接已中断，请重试')
  } finally {
    try { await reader.cancel() } finally { reader.releaseLock() }
  }
}
