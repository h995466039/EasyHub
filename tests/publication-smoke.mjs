// Run after npm run build. Set CHROME_PATH when Chrome is not on its usual Windows path.
import { spawn } from 'node:child_process'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import assert from 'node:assert/strict'

const profile=mkdtempSync(join(tmpdir(),'easyhub-publish-'))
const guided=process.argv.includes('--demo')
const folder=guided?'demo':'dist'
const chrome=spawn(process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe',[
  '--headless=new','--no-first-run','--disable-sync','--disable-background-networking',
  '--remote-debugging-port=0','--user-data-dir='+profile,'about:blank',
],{stdio:['ignore','ignore','pipe']})
const url=await new Promise((resolve,reject)=>{
  chrome.on('error',reject)
  chrome.stderr.on('data',chunk=>{
    const match=String(chunk).match(/DevTools listening on (ws:\/\/\S+)/)
    if(match) resolve(match[1])
  })
  chrome.once('exit',()=>reject(Error('Chrome exited before opening CDP')))
})
const browser=new WebSocket(url)
await new Promise((resolve,reject)=>{browser.onopen=resolve;browser.onerror=reject})
const requests=new Map(),exceptions=[]
let id=0
browser.onmessage=event=>{
  const msg=JSON.parse(event.data)
  if(msg.id){requests.get(msg.id)?.(msg);requests.delete(msg.id)}
  if(msg.method==='Runtime.exceptionThrown') exceptions.push(msg.params.exceptionDetails.text)
}
function run(method,params={},sessionId){
  return new Promise((resolve,reject)=>{
    requests.set(++id,msg=>msg.error?reject(Error(msg.error.message)):resolve(msg.result))
    browser.send(JSON.stringify({method,params,sessionId,id}))
  })
}
try {
  const {targetId}=await run('Target.createTarget',{url:'about:blank'})
  const {sessionId}=await run('Target.attachToTarget',{targetId,flatten:true})
  const tab=(method,params)=>run(method,params,sessionId)
  async function js(expression){
    const r=await tab('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true})
    if(r.exceptionDetails) throw Error(`${r.exceptionDetails.exception.description}: ${expression}`)
    return r.result.value
  }
  const click=sel=>js(`document.querySelector('${sel}').click()`)
  const type=(sel,text)=>js(`(()=>{const input=document.querySelector('${sel}');input.value=${JSON.stringify(text)};input.dispatchEvent(new Event('input',{bubbles:true}))})()`)
  const settle=()=>js('document.fonts.ready.then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))))')
  const login=async index=>{
    await click('.user');await click('.usermenu button:last-child');await click(`.account:nth-of-type(${index})`)
  }
  async function capture(name){
    for (const width of [1440,1024,390,320]){
      await tab('Emulation.setDeviceMetricsOverride',{width,height:width>500?940:844,deviceScaleFactor:1,mobile:false})
      await settle()
      const excess=await js(`Math.max(...[document.documentElement,...document.querySelectorAll('dialog[open], .publication')].map(el=>el.scrollWidth-el.clientWidth))`)
      assert.equal(excess,0,`${name} horizontal overflow at ${width}px: ${excess}`)
      if(process.argv.includes('--screenshots') && (width===1440 || width===390)) {
        const shot=await tab('Page.captureScreenshot',{format:'png'})
        writeFileSync(new URL(`../${folder}/${name}-${width}.png`,import.meta.url),Buffer.from(shot.data,'base64'))
      }
    }
    console.log(`${name}: four widths passed`)
  }
  await tab('Runtime.enable');await tab('Page.enable')
  await tab('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]})
  const load=async()=>{
    const loaded=new Promise(resolve=>{
      function listen(e){if(JSON.parse(e.data).method==='Page.loadEventFired'){browser.removeEventListener('message',listen);resolve()}}
      browser.addEventListener('message',listen)
    })
    await tab('Page.navigate',{url:new URL(`../${folder}/index.html`,import.meta.url).href});await loaded;await settle()
  }
  await load()
  assert.ok(await js(`(async()=>{const mark=document.querySelector('.brand-mark'),tab=new Image();tab.src=document.querySelector('link[rel=icon]').href;await Promise.all([mark.decode(),tab.decode()]);return mark.naturalWidth===160 && tab.naturalWidth===64 && tab.src.startsWith('data:image/png')})()`))
  if(guided){
    async function choose(sel,value){
      await js(`(()=>{const el=document.querySelector('${sel}');el.value=${JSON.stringify(value)};el.dispatchEvent(new Event('change',{bubbles:true}))})()`)
    }
    const next=()=>click('.tour .next')
    const stage=()=>js(`document.querySelector('.tour [aria-current]').innerText`)
    assert.equal(await js(`document.documentElement.classList.contains('night')`),false)
    await capture('start')
    const iconsReady=selector=>js(`(async()=>{const icons=Array.from(document.querySelectorAll('${selector}'));await Promise.all(icons.map(icon=>icon.decode()));return icons.filter(i=>i.naturalWidth>0 && i.getBoundingClientRect().width>0).length})()`)
    assert.equal(await iconsReady('.kpi img.illustrated'),4)
    await click('nav button:nth-child(2)');await capture('new-icons')
    assert.equal(await iconsReady('.resource img.illustrated'),await js(`document.querySelectorAll('.resource').length`))
    await click('nav button:first-child')
    await click('.chart-switch');await settle()
    assert.equal(await js(`document.querySelectorAll('.barset div').length`),7)
    await click('.chart-switch')
    await js(`window.dispatchEvent(new KeyboardEvent('keydown',{key:'k',ctrlKey:true}))`)
    await type('.deck-search input','智能周报助手');await settle()
    assert.equal(await js(`document.querySelectorAll('.deck-list button').length`),1)
    await js(`document.querySelector('.deck-search input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}))`)
    await settle();assert.equal(await js(`document.getElementById('dialog-name').textContent`),'智能周报助手')
    await click('dialog[open] .close')
    await click('.theme-switch');await load();assert.equal(await js(`document.documentElement.classList.contains('night')`),true)
    await capture('night')
    await tab('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'no-preference'}]})
    await js(`document.querySelector('.kpi').dispatchEvent(new PointerEvent('pointermove',{clientX:74,clientY:340,bubbles:true,pointerType:'mouse'}))`)
    assert.ok(await js(`document.querySelector('.kpi').style.getPropertyValue('--spot-x')`))
    await tab('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]})
    await click('.theme-switch');await load();assert.equal(await js(`document.documentElement.classList.contains('night')`),false)
    console.log('PASS: white default, chart switch, keyboard command, theme persistence and pointer reaction')
    assert.equal(await js(`document.querySelector('.dashboard h1').textContent`),'开发者驾驶舱')
    await click('.ops-mode');await capture('operations')
    assert.equal(await js(`document.querySelector('.dashboard h1').textContent`),'运营驾驶舱')
    await click('.breakdown-bars button');await settle()
    assert.ok(await js(`!!document.querySelector('.active-filter')`))
    await click('.directions button:nth-child(2)');assert.ok(await js(`!document.querySelector('.active-filter')`))
    await click('.task-head button:nth-child(2)');assert.ok(await js(`!!document.querySelector('.task-list')`))
    await click('.dev-mode');await click('nav button:nth-child(2)');await click('.domain');await capture('areas')
    await click('.configure');await type('.area-anchor form input','增长研究');await click('.glyphs button:nth-child(7)');await click('.area-anchor form .primary');await settle()
    await capture('area-settings')
    await click('.catalog-row:last-child button:first-of-type');await click('.area-anchor .close');await click('.domain');await click('.options button:nth-child(6)')
    assert.equal(await js(`document.querySelector('.domain span').innerText`),'增长研究')
    await click('.launch');assert.equal(await js(`document.querySelector('.publication select').selectedOptions[0].textContent`),'增长研究');await click('dialog[open] .close')
    await click('.domain');await click('.options button:nth-child(2)');await click('.domain');await click('.configure')
    await click('.catalog-row .rename-area');await type('.area-anchor form input','文档协同');await click('.area-anchor form .primary');await click('.area-anchor .close')
    assert.equal(await js(`document.querySelector('.resource .area').textContent`),'文档协同')
    await load();await click('nav button:nth-child(2)');await click('.domain');await click('.configure')
    assert.match(await js(`document.querySelector('.catalog-list').textContent`),/文档协同/)
    await click('.catalog-row .remove-area');await choose('.area-anchor form select','网络运维');await click('.area-anchor form .primary');await click('.area-anchor .close')
    await type('.search input','智能周报助手');assert.equal(await js(`document.querySelector('.resource .area').textContent`),'网络运维')
    await click('nav button:first-child')
    await next();await click('.commands .primary');await settle()
    assert.match(await stage(),/审核发布/)
    await next();await click('.detail .form-actions .primary');await settle()
    assert.match(await stage(),/合并月报/)
    await next();await click('.actions-sample button');await click('.actions-sample button');await settle()
    assert.match(await js(`document.querySelector('.outcome').innerText`),/4,140/)
    assert.match(await js(`document.querySelector('.outcome').innerText`),/2 次/)
    await capture('merge')
    await click('.actions-sample button:last-child');await click('.rate button:last-child')
    await type('.detail textarea','月报去重准确');await click('.detail form .primary');await click('dialog[open] .close')
    assert.match(await stage(),/核对成果/)
    await next();await settle()
    assert.equal(await js(`document.querySelector('.result b').innerText`),'24')
    await capture('result')
    await click('.report .close');await click('.manage-demo');await click('[data-action=add]')
    await type('.org-editor input','样例运营组');await type('.org-editor label:nth-of-type(2) input','SAMPLE')
    await click('.org-editor .primary');await click('.org-editor .primary');await settle()
    assert.match(await js(`document.querySelector('.path').innerText`),/样例运营组/)
    await click('[data-action=move]');await choose('.org-editor .target','路由器维护部');await click('.org-editor .primary');await click('.org-editor .primary')
    await click('[data-action=transfer]');await choose('.member-source','7');await choose('.org-editor .target','样例运营组');await click('.org-editor .primary')
    await capture('transfer');await click('.retain input');await click('.org-editor .primary');await settle()
    assert.match(await js(`document.querySelector('.directory tbody').innerText`),/夏柠/)
    await load();await click('.manage-demo');await click('.admin-tabs button:last-child')
    assert.equal(await js(`document.querySelectorAll('.event').length`),3)
    await click('.reset-demo');await click('.demo-strip dialog[open] .secondary')
    assert.match(await stage(),/核对成果/)
    const reload=new Promise(r=>{const listen=e=>{if(JSON.parse(e.data).method==='Page.loadEventFired'){browser.removeEventListener('message',listen);r()}};browser.addEventListener('message',listen)})
    await click('.reset-demo');await click('.demo-strip dialog[open] .primary');await reload;await settle()
    assert.match(await stage(),/发起投稿/)
    assert.equal(await js('localStorage.length'),0)
    assert.deepEqual(exceptions,[])
    console.log('PASS: complete demo, two runs, one adoption, 24 points, create/move/transfer, reload, reset')
  }
  assert.equal(await js(`document.querySelectorAll('.admin-link,.admin-menu').length`),0)
  await login(3);await click('.user');await click('.admin-menu')
  await capture('organization')
  await type('.search-team input','维护系统部')
  assert.equal(await js(`document.querySelectorAll('.tree button').length`),1)
  await click('.tree button');await click('.segments button:nth-child(2)')
  await click('.admin-tabs button:nth-child(2)')
  await click('[data-role=lead] .edit-role');await type('.rename-form input','员工')
  assert.equal(await js(`document.querySelector('.rename-form .primary').disabled`),true)
  await type('.rename-form input','业务线负责人');await click('.rename-form summary')
  assert.equal(await js(`document.querySelectorAll('.affected').length`),5)
  await capture('rename')
  await click('.rename-form .primary');await settle()
  assert.equal(await js(`document.querySelector('[data-role=lead] strong').textContent`),'业务线负责人')
  await click('.admin-tabs button:last-child')
  assert.match(await js(`document.querySelector('.event').textContent`),/团队负责人.*业务线负责人/)
  await load();await click('.view-picker')
  assert.match(await js(`document.querySelector('.view-options').textContent`),/业务线负责人/)
  await click('.view-picker');await login(1)
  assert.equal(await js(`document.querySelectorAll('.admin-menu,.admin-link').length`),0)
  await click('.view-picker')
  assert.equal(await js(`document.querySelectorAll('.view-options button').length`),4)
  await click('.view-options button:last-child');await click('.view-picker');await click('.view-options button:first-of-type')
  await click('.launch')
  await type('.pair input','表格合并助手')
  await type('.publication textarea','批量合并同一目录中的月度报表，自动去除重复表头。')
  await capture('publish')
  await click('.commands .primary')
  await type('.source input','https://example.org/reports')
  await type('.two input','Windows 11')
  await type('.two label:nth-child(2) input','仅读取选中的本地表格')
  await type('.specifics input','办公助手')
  await type('.specifics label:nth-child(2) input','一组月度报表')
  await type('.specifics label:nth-child(3) input','年度汇总表')
  await type('.publication textarea','选择文件并核对表头，确认预览后导出新表格。')
  await capture('manifest')
  await click('.draft-btn');await load();await click('nav button:nth-child(4)');await click('.space-tabs button:nth-child(2)')
  await click('.draft button:first-child')
  assert.equal(await js(`document.querySelector('.source input').value`),'https://example.org/reports')
  await click('.commands .primary');await click('.scopes button:nth-child(3)');await click('.commands .primary')
  assert.ok(await js('!!document.querySelector(".publication .error")'))
  await click('.teams label:first-child input');await capture('audience');await click('.commands .primary')
  await login(2);await click('.user');await click('.usermenu button:nth-of-type(4)')
  assert.equal(await js(`document.querySelectorAll('.record').length`),0)
  await login(3);await click('.user');await click('.usermenu button:nth-of-type(4)');await click('.record')
  await capture('approval');await click('.detail .form-actions .primary')
  await login(4);await click('nav button:nth-child(2)');await type('.search input','表格合并助手')
  assert.equal(await js(`document.querySelectorAll('.resource').length`),1)
  await click('.card-name');await capture('detail')
  const hash=await js('location.hash');await click('dialog[open] .close')
  await login(6);await click('nav button:nth-child(2)');await type('.search input','表格合并助手')
  assert.equal(await js(`document.querySelectorAll('.resource').length`),0)
  await js(`location.hash='${hash}'`);await settle()
  assert.ok(await js(`!document.querySelector('dialog[open]') && location.hash===''`))
  assert.deepEqual(exceptions,[])
  console.log('PASS: draft reload, scoped approval, permitted discovery, denied descendant search and deep link')
} finally {
  await run('Browser.close');browser.close()
}
