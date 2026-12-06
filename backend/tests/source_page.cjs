// Optional DOM integration check. The parent test supplies a loopback-only HTTP server.
const { JSDOM } = require('jsdom')
const assert = require('node:assert/strict')

async function run(base) {
  const html = await (await fetch(base)).text()
  const moduleText = await (await fetch(new URL('/backend/client.mjs', base))).text()
  const { events } = await import('data:text/javascript;base64,' + Buffer.from(moduleText).toString('base64'))
  const { window } = new JSDOM(html, { url: base + '/?api=' + encodeURIComponent(base), runScripts: 'outside-only' })
  try {
    const doc = window.document
    const element = id => doc.getElementById(id)
    // Canvas rendering is outside this test. Execute the original DOM event handlers.
    window.HTMLCanvasElement.prototype.getContext = () => new Proxy({}, {
      get: () => () => ({ addColorStop() {} }),
    })
    window.requestAnimationFrame = () => 0
    window.AbortController = globalThis.AbortController
    window.matchMedia = () => ({ matches: false })
    window.events = events
    window.eval(doc.querySelector('script[type=module]').textContent.replace(/import \{ events \} from "[^"]+";/, ''))
    doc.querySelector('[data-mode=live]').click()
    doc.querySelectorAll('.preset-btn')[1].click()
    for (let i = 0; i < 100 && element('btn-open-evidence').disabled; i++) {
      await new Promise(resolve => setTimeout(resolve, 30))
    }
    assert.match(element('stream-stage-text').textContent, /仅知乎搜索：生成未完成/)
    element('btn-open-evidence').click()
    assert.equal(doc.querySelector('.drawer-tab.is-active').dataset.tab, 'sources')
    assert.equal(doc.querySelector('#sources-list a').href, 'https://www.zhihu.com/question/123')
    assert.equal(doc.querySelectorAll('.viewpoint-item:not(.is-empty)').length, 0)
    assert.equal(element('btn-open-roundtable').disabled, true)
    assert.equal(element('roundtable-submit').disabled, true)
    assert.equal(doc.querySelector('.drawer-tab[data-tab=roundtable]').disabled, true)
  } finally {
    window.close()
  }
}

run(process.argv[2]).catch(error => { console.error(error); process.exitCode = 1 })
