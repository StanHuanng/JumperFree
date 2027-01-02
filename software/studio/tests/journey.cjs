// Isolated HTML only. No desktop process, device, saved settings or registration.
const {chromium}=require('playwright')
const {pathToFileURL}=require('node:url')
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path')
const [input,output,tag,payload]=process.argv.slice(2)
const pageUrl=pathToFileURL(path.resolve(input,'ui/index.html')).href
const fallback=tag==='before'
const pause=ms=>new Promise(r=>setTimeout(r,ms))
;(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true})
 const errors=[]
 try{
 const p=await browser.newPage({viewport:{width:1100,height:740}})
 p.setDefaultTimeout(4200)
 p.on('pageerror',e=>errors.push(String(e)))
 await p.addInitScript(()=>{
  window.studioFramed=true
  window.studioAudit=true
  window.log=[];window.bus=[]
  const device={port:'test',serial:'test',location:'test'}
  const cards=['temp','gate','flash','sun','oled','led','mic','sound'].map((kind,i)=>
    ({source:'example',kind,count:[4,3,8,5,4,4,3,2][i],card_id:'item'+i,name:'item'+i}))
  const replies={environment:{setup:null,clients:{Codex:true}},ports:[device],
   identify:{...device,clients:[],ready:true,canSave:true},preview:{mode:'new'},install:true,
   complete:{...device,client:'Codex'},library:cards,lights:{effect:'wave',brightness:55,speed:45,color:'#ed713f'}}
  Object.defineProperty(window.chrome,'webview',{value:{
   postMessage(s){
    log.push(s)
    if(!s.startsWith('{'))return
    const {method,id}=JSON.parse(s)
    if(!Object.hasOwn(replies,method))throw Error('unexpected method '+method)
    queueMicrotask(()=>bus.forEach(f=>f({data:{id,value:structuredClone(replies[method])}})))
   },addEventListener:(_,handler)=>bus.push(handler)
  }})
 })
 const click=k=>p.locator('[data-a="'+k+'"]:visible').first().click()
 const shot=async name=>{
  await p.mouse.move(4,4)
  await p.evaluate(()=>document.fonts.ready)
  await pause(300)
  if(!fallback)assert.equal(await p.locator('svg path[d="undefined"]').count(),0,name)
  await p.screenshot({path:path.join(output,tag+'-'+name+'.png')})
  assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1),false,name)
 }
 await p.goto(pageUrl)
 await p.locator('[data-stage="2"]').waitFor()
 await shot('connect')
 await click('connect')
 await p.locator('[data-stage="3"]').waitFor()
 await shot('agent')
 await click('client-0')
 await click('install')
 await p.locator('.first-light').waitFor()
 await shot('first')
 await click('close')
 await shot('home')
 if(!fallback){
  assert.equal(await p.locator('nav svg,.home .dock [data-ku]').count(),0)
  assert.deepEqual(await p.locator('nav button').allTextContents(),['我的 Mini','灯光','器件库'])
  const nav=p.locator('#menu [data-a="settings"]')
  const art=nav.locator('svg')
  const changes=async()=>art.evaluate(e=>e.innerHTML)
  const start=await changes()
  await nav.hover();await pause(185)
  assert.notEqual(await changes(),start,'motion')
  await p.mouse.move(2,2);await pause(440)
  await p.emulateMedia({reducedMotion:'reduce'})
  const still=await changes()
  await nav.hover();await pause(185)
  assert.equal(await changes(),still,'reduced motion')
  await p.emulateMedia({reducedMotion:'no-preference'})
 }
 await click('go-lights')
 await p.locator('#lightState').waitFor()
 await shot('lights')
 await click('go-library')
 await p.locator('.card').first().waitFor()
 await shot('library')
 await p.locator('#filter').fill('显示')
 assert.equal(await p.locator('.card').count(),1)
 await click('go-device')
 await p.setViewportSize({width:684,height:527})
 let seq=0
 const send=data=>p.evaluate(s=>bus.forEach(f=>f({data:s})),data)
 const show=async data=>{
  const msg={op:'show',owner:'a'.repeat(32),view_id:(++seq).toString(16).padStart(32,'0'),seq,data}
  await send('display:'+seq+':'+JSON.stringify(msg))
  await p.waitForFunction(k=>log.includes('@display:'+k+':show'),seq)
 }
 const channel='a'.repeat(32)
 await show({kind:'parts',focus:[],channel,ttl:800,occupied:[],cards:{},request_id:'in_'+'a'.repeat(32),
  items:[{item_id:'display',name:'四针显示屏',model:{rows:1,cols:4,kind:'oled'},need:['variant','pins']}]})
 await send('parts:'+channel+':READY')
 await shot('entry')
 await send('window:dismiss')
 const {review,guide}=JSON.parse(fs.readFileSync(payload,'utf8'))
 const trace=phase=>Array.from({length:160},(_,i)=>Math.round(1680+1250*Math.sin(i*.116-phase)))
 const wave={kind:'wave',source:'provided',origin:'example',focus:[],mode:'analog',nodes:['A3','B5'],samples:160,hz:40000,
  channels:[trace(0),trace(.98)],annotations:[{start_sample:14,end_sample:22,label:'A3 先到达高点，随后是 B5'}]}
 await show(wave)
 await p.locator('#plotBox canvas').waitFor()
 await shot('wave')
 await send('window:dismiss')
 if(!fallback&&process.argv[6]){
  const saved=JSON.parse(fs.readFileSync(process.argv[6],'utf8'))
  await p.setViewportSize({width:455,height:354})
  await show({kind:'wave',source:'saved',time:saved.time,focus:[],mode:saved.mode,nodes:saved.nodes,
    hz:saved.hz,samples:saved.channels[0].length,channels:saved.channels,annotations:[]})
  await shot('recording')
  assert.match(await p.locator('.present-meta').innerText(),/本地存档/)
  assert.match(await p.locator('.wave-range').innerText(),/mV.*不能判定是否通信/)
  assert.match(await p.locator('.scope-axis').innerText(),/未校准/)
  assert(await p.locator('#presentation').evaluate(e=>e.scrollHeight<=e.clientHeight+1&&e.scrollWidth<=e.clientWidth+1))
  await send('window:dismiss')
  await p.setViewportSize({width:684,height:527})
 }
 await show(guide)
 await shot('insert')
 await show(review)
 await send('review:'+review.review.ticket+':READY')
 await shot('confirm')
 if(!fallback){
  await p.locator('[data-wire]').first().focus()
  assert.equal(await p.locator('.wire-muted').count(),1)
  assert.deepEqual((await p.locator('.lit-tag text').allTextContents()).sort(),['B14','B21'])
  await shot('focused')
  await p.locator('#reviewForm summary').first().click()
  await shot('detail')
  await p.locator('#reviewForm summary').first().click()
  await p.locator('#submitReview').click()
  await send('review:'+review.review.ticket+':ACCEPTED')
  await p.setViewportSize({width:1100,height:740})
  await shot('accepted')
  assert.equal(await p.locator('.home .status').innerText(),'助手正在使用 Mini')
  assert(await p.locator('#experimentStop').isVisible())
  const message=async(op,key,data)=>{
   const msg={op,owner:'a'.repeat(32),view_id:key,seq:++seq,data}
   await send('display:'+seq+':'+JSON.stringify(msg))
  }
  await click('settings')
  assert(await p.locator('dialog[open] #experimentStop').isVisible())
  await click('close')
  await message('progress',review.review.ticket,{state:'connected'})
  assert.match(await p.locator('#experimentStatus').innerText(),/等待采集/)
  const phase=code=>send('review:'+review.review.ticket+':'+code)
  await phase('CAPTURING')
  await shot('running')
  await message('progress','e'.repeat(32),{state:'released'})
  assert.match(await p.locator('#experimentStatus').innerText(),/正在采集/)
  await p.waitForFunction(()=>document.querySelector('#experimentStatus').innerText.includes('请勿拔下器件'),null,{timeout:6000})
  assert(await p.locator('#experimentStop').isEnabled())
  await phase('CAPTURED')
  await p.setViewportSize({width:455,height:354})
  await show(wave)
  await shot('small-wave')
  assert.match(await p.locator('#experimentStatus').innerText(),/波形已显示/)
  assert(await p.locator('#presentation').evaluate(e=>e.scrollHeight<=e.clientHeight+1&&e.scrollWidth<=e.clientWidth+1))
  for(const selector of ['#plotBox canvas','.scope-axis','#experimentStop','.notes']){
   const box=await p.locator(selector).first().boundingBox()
   assert(box&&box.y>=0&&box.y+box.height<=354&&box.x>=0&&box.x+box.width<=455,selector)
  }
  await p.locator('#experimentStop').click({trial:true})
  const dpi=await p.context().newCDPSession(p)
  for(const [w,h,dpr] of [[624,467,1.25],[688,534,1.5]]){
   await dpi.send('Emulation.setDeviceMetricsOverride',{width:w,height:h,deviceScaleFactor:dpr,mobile:false})
   await p.waitForFunction(d=>devicePixelRatio===d,dpr)
   await p.locator('#experimentStop').focus()
   assert.equal(await p.evaluate(()=>document.activeElement.id),'experimentStop')
   await p.locator('#experimentStop').click({trial:true})
  }
  await dpi.send('Emulation.clearDeviceMetricsOverride')
  await dpi.detach()
  assert(await p.locator('#presentation #experimentStop').isVisible())
  await message('close',seq.toString(16).padStart(32,'0'),{view_only:true})
  await p.setViewportSize({width:1100,height:740})
  assert.match(await p.locator('#experimentStatus').innerText(),/波形已关闭，接线仍保留/)
  await shot('retained')
  assert(await p.locator('body>#experimentStatus #experimentStop').isEnabled())
  await message('progress',review.review.ticket,{state:'released'})
  assert.equal(await p.locator('#experimentStop').count(),0)
  assert.match(await p.locator('.home .status').innerText(),/已结束.*已断线/)
  await shot('released')
  await p.waitForFunction(()=>!document.querySelector('#toast').textContent)
  assert.equal((await p.evaluate(()=>log.filter(s=>s.startsWith('@decision:')))).length,1)
  for(const [method,k] of [['escape','c'],['close','d'],['native-close','e']]){
   const ticket=k.repeat(32)
   await show({...review,review:{...review.review,ticket}})
   await send('review:'+ticket+':READY')
   if(method==='escape')await p.keyboard.press('Escape')
   if(method==='close')await p.locator('[data-window=close]').click()
   if(method==='native-close')await send('window:dismiss')
   await p.locator('#presentation').waitFor({state:'hidden'})
   assert(await p.evaluate(method=>log.includes('@audit:'+method),
    method==='escape'?'keyboard.escape':method==='close'?'mouse.close':method))
   assert(!await p.evaluate(k=>log.some(s=>s.startsWith('@decision:'+k)),ticket))
  }
  const key='b'.repeat(32)
  await show({...review,review:{...review.review,ticket:key}})
  await send('review:'+key+':READY')
  await p.locator('#submitReview').click()
  await send('review:'+key+':ACCEPTED')
  await send('window:restored')
  await p.keyboard.press('Tab')
  assert.equal(await p.evaluate(()=>document.activeElement.id),'experimentStop')
  await p.keyboard.press('Enter')
  for(const code of ['LOCKED_OFF','CLOSED','CAPTURED','STOPPED'])await send('review:'+key+':'+code)
  await message('progress',key,{state:'connected'})
  assert.match(await p.locator('.status.warn').innerText(),/设备锁定/)
  assert.match(await p.locator('#experimentStatus').innerText(),/输出已关/)
  assert(await p.locator('#experimentStop').isDisabled())
  await shot('locked')
  const audit=await p.evaluate(()=>log.filter(s=>s.startsWith('@audit:')))
  assert.equal(audit.filter(s=>s==='@audit:mouse.approve').length,2)
  assert(audit.includes('@audit:focus-stop')&&audit.includes('@audit:keyboard.stop'))
  assert(audit.every(s=>/^@audit:[a-z.-]+$/.test(s)))
 }
 assert.deepEqual(errors,[])
 console.log(tag,'journey passed')
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
