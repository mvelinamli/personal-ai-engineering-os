// Run against a production preview. Requires playwright-core and installed Chrome.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
const {chromium} = createRequire(import.meta.url)('playwright-core')
const base = process.argv[2] || 'http://localhost:4173/'
const browser = await chromium.launch({channel:'chrome', args:['--enable-unsafe-swiftshader']})
const errors = []
try {
  for(const [width,height,lang,decision] of [[1366,800,'tr','merge'],[360,740,'en','reject']]) {
    const page = await browser.newPage({viewport:{width,height},reducedMotion:'reduce'})
    page.setDefaultTimeout(6000)
    page.on('pageerror', e=>errors.push(e.message))
    page.on('console', m=>{if(m.type()==='error')errors.push(m.text())})
    await page.goto(base+'?lang='+lang+'#providers')
    await page.waitForSelector('#providers:not([inert])')
    assert.equal(await page.getAttribute('html','lang'),lang)
    console.log(width,'first paint ms',await page.evaluate(()=>performance.getEntriesByType('paint').map(x=>[x.name,x.startTime])))
    const cdp = await page.context().newCDPSession(page)
    const {nodes} = await cdp.send('Accessibility.getFullAXTree')
    const buttons = nodes.filter(n=>n.role.value==='button')
    assert.ok(buttons.length && buttons.every(b=>b.name.value))
    await page.keyboard.press('PageDown')
    await page.waitForSelector('#modes:not([inert])')
    await page.goBack()
    await page.waitForSelector('#providers:not([inert])')
    const act = async sequence=>{
      for(const op of sequence.split(' ')){
        const [key,value] = op.split(':')
        const selector = 'section:not([inert]) [data-key="'+key+'"]'+(value?'[data-val="'+value+'"]':'')
        await page.locator(selector).first().click()
      }
    }
    await act('agent:1 go:3 mode:1 mode:2 go:4 task:1 approve go:6')
    for(const failure of ['retry','provider']){
      await act('test failure:'+failure)
      assert.equal(await page.getAttribute('body','data-failure'),failure)
      await act('recover')
    }
    await act('test test go:7 reviewed go:8 metric:2 policy policy go:9 decision:'+decision)
    assert.equal(await page.getAttribute('body','data-decision'),decision)
    await page.click('#merge .shot-preview')
    await page.click('dialog[open] .shot-zoom')
    await page.keyboard.press('Escape')
    await act('reset')
    await page.click('#menu')
    await page.click('#chapters a[href="#kurulum"]')
    await page.click('footer a')
    await page.click('#faq summary')
    assert.equal(await page.locator('details[open]').count(),1)
    await page.close()
    console.log('Passed',lang,decision)
  }
  // Exercise the timer deterministically, with WebGL unavailable.
  const tour = await browser.newPage({viewport:{width:390,height:844}, reducedMotion:'reduce'})
  await tour.clock.install()
  await tour.addInitScript(()=>{
    const original = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function(type,...options){
      return type.startsWith('webgl') ? null : original.call(this,type,...options)
    }
  })
  await tour.goto(base)
  await tour.click('#tour')
  await tour.click('#pause')
  const remaining = await tour.textContent('#tourbar time')
  await tour.clock.runFor(3000)
  assert.equal(await tour.textContent('#tourbar time'),remaining)
  await tour.click('#pause')
  const visited = new Set()
  for (let i=0;i<12;i++) {
    await tour.clock.runFor(4400)
    visited.add(await tour.getAttribute('section:not([inert])','id'))
  }
  await tour.clock.runFor(5000)
  assert.equal(visited.size,12)
  assert.ok(await tour.isHidden('#tourbar'))
  assert.ok(await tour.isVisible('.fallback'))
  console.log('Passed tour and static fallback')
  assert.deepEqual(errors,[])
} finally {
  await browser.close()
}
