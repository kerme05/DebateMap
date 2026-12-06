import test from 'node:test'
import assert from 'node:assert/strict'
import { events } from '../client.mjs'

function streamFromChunks(chunks) {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(chunk)
      }
      controller.close()
    },
  })
}

async function withMockFetch(fn, run) {
  const original = globalThis.fetch
  globalThis.fetch = fn
  try {
    return await run()
  } finally {
    globalThis.fetch = original
  }
}

test('events decodes UTF-8 split across chunks and validates sequence', async () => {
  const reqId = '00000000-0000-4000-8000-000000000001'
  const raw = new TextEncoder().encode(
    `event: status\ndata: {"request_id":"${reqId}","seq":1,"stage":"retrieving","mode":"test"}\n\n` +
    `event: analysis\ndata: {"request_id":"${reqId}","seq":2,"question":"去香港读一年硕士值不值得？"}\n\n` +
    `event: done\ndata: {"request_id":"${reqId}","seq":3,"ok":true}\n\n`
  )
  // Slice into 5-byte chunks so multi-byte Chinese characters split across boundaries.
  const chunks = []
  for (let i = 0; i < raw.length; i += 5) {
    chunks.push(raw.slice(i, i + 5))
  }

  await withMockFetch(
    async () => new Response(streamFromChunks(chunks), {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
    }),
    async () => {
      const received = []
      for await (const frame of events('http://127.0.0.1:8000', '/api/analyze', { question: 'test', mode: 'test' })) {
        received.push(frame)
      }
      assert.equal(received.length, 3)
      assert.deepEqual(received.map((f) => f.event), ['status', 'analysis', 'done'])
      assert.equal(received[1].data.question, '去香港读一年硕士值不值得？')
      assert.equal(received[2].data.ok, true)
    }
  )
})

test('events propagates JSON HTTP error code and retryable flag', async () => {
  await withMockFetch(
    async () => new Response(
      JSON.stringify({ code: 'RATE_LIMITED', message: '请稍后重试。', retryable: true }),
      { status: 429, headers: { 'Content-Type': 'application/json' } }
    ),
    async () => {
      await assert.rejects(
        async () => {
          for await (const _ of events('http://127.0.0.1:8000', '/api/analyze', {})) {
            // noop
          }
        },
        (err) => err.message === '请稍后重试。' && err.code === 'RATE_LIMITED' && err.retryable === true && err.status === 429
      )
    }
  )
})

test('events degrades cleanly on non-JSON HTTP error response', async () => {
  await withMockFetch(
    async () => new Response('<html>502 Bad Gateway</html>', {
      status: 502,
      headers: { 'Content-Type': 'text/html' },
    }),
    async () => {
      await assert.rejects(
        async () => {
          for await (const _ of events('http://127.0.0.1:8000', '/api/analyze', {})) {
            // noop
          }
        },
        (err) => err.message === '请求失败（HTTP 502）' && err.code === '' && err.retryable === true && err.status === 502
      )
    }
  )
})

test('events rejects missing done frame, sequence gap, and request_id change', async () => {
  const reqId = '00000000-0000-4000-8000-000000000002'
  const cases = [
    {
      name: 'missing done',
      body: `event: status\ndata: {"request_id":"${reqId}","seq":1,"stage":"retrieving","mode":"test"}\n\n`,
      match: /连接已中断/,
    },
    {
      name: 'seq jump',
      body:
        `event: status\ndata: {"request_id":"${reqId}","seq":1,"stage":"retrieving","mode":"test"}\n\n` +
        `event: done\ndata: {"request_id":"${reqId}","seq":3,"ok":true}\n\n`,
      match: /事件序列中断/,
    },
    {
      name: 'request_id mismatch',
      body:
        `event: status\ndata: {"request_id":"${reqId}","seq":1,"stage":"retrieving","mode":"test"}\n\n` +
        `event: done\ndata: {"request_id":"00000000-0000-4000-8000-000000000099","seq":2,"ok":true}\n\n`,
      match: /事件序列中断/,
    },
    {
      name: 'frame after done',
      body:
        `event: done\ndata: {"request_id":"${reqId}","seq":1,"ok":true}\n\n` +
        `event: status\ndata: {"request_id":"${reqId}","seq":2,"stage":"retrieving","mode":"test"}\n\n`,
      match: /SSE 帧格式错误/,
    },
  ]

  for (const tc of cases) {
    await withMockFetch(
      async () => new Response(streamFromChunks([new TextEncoder().encode(tc.body)]), {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      }),
      async () => {
        await assert.rejects(async () => {
          for await (const _ of events('http://127.0.0.1:8000', '/api/analyze', {})) {
            // drain
          }
        }, tc.match, tc.name)
      }
    )
  }
})
