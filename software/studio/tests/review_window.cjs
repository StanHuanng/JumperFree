// Developer-only Edge test. The view uses the offline controller's actual presentation payload.
const {chromium}=require('playwright')
const {pathToFileURL}=require('url')
const path=require('path'), fs=require('fs'), assert=require('assert').strict
;(async()=>{
 const [dir,stage,folder]=process.argv.slice(2)
 const root=path.resolve(folder||path.join(__dirname,'..'))
 const {review,guide}=JSON.parse(fs.readFileSync(path.join(dir,'test-window.json'),'utf8'))
 const browser=await chromium.launch({channel:'msedge',headless:true})
 try{
  for(const [kind,width,height,scale] of [['main',1100,740,1],['compact',684,527,1],['125',624,467,1.25]]){
   const p=await browser.newPage({viewport:{width,height},deviceScaleFactor:scale})
   p.setDefaultTimeout(2500)
   const errors=[]
   p.on('pageerror',e=>errors.push(e.message))
   await p.addInitScript(viewer=>{
    window.studioFramed=true;window.studioViewer=viewer
    window.messages=[];window.listeners=[]
    Object.defineProperty(window.chrome,'webview',{value:{
     postMessage:s=>messages.push(s),addEventListener:(_,f)=>listeners.push(f)
    }})
   },kind!=='main')
   await p.goto(pathToFileURL(path.join(root,'ui/index.html')).href)
   const send=line=>p.evaluate(line=>listeners.forEach(f=>f({data:line})),line)
   const calls=()=>p.evaluate(()=>messages)
   let seq=0
   const show=async data=>{
    const msg={op:'show',owner:'a'.repeat(32),view_id:(++seq).toString(16).padStart(32,'0'),seq,data}
    await send('display:'+seq+':'+JSON.stringify(msg))
    await p.waitForFunction(k=>messages.includes('@display:'+k+':show'),seq)
   }
   const snap=async suffix=>{
    await p.evaluate(()=>document.fonts.ready)
    await p.screenshot({animations:'disabled',path:path.join(dir,stage+'-'+suffix+'-'+kind+'.png')})
   }
   await show(guide)
   await snap('guide')
   if(stage!=='before'){
    assert.equal(await p.locator('.part-boundary').count(),2)
    assert.match(await p.locator('.shared-nodes').innerText(),/B19.*B20/)
    assert.equal(await p.locator('.place-span:visible').count(),2)
    assert.equal(await p.locator('.part-column:visible').count(),0)
    await p.locator('.placement summary').click()
    assert.equal(await p.locator('.part-column:visible').count(),20)
    await p.locator('.guide-nav button').last().click()
    await snap('screen')
    const lastPin=await p.locator('.part-column:visible').last().boundingBox()
    assert(lastPin.y+lastPin.height<=height)
    assert.equal(await p.locator('.part-boundary.chosen').getAttribute('aria-label'),'屏幕')
    assert.match(await p.locator('.part-group').last().innerText(),/B19\s*GND[\s\S]*B20\s*VCC[\s\S]*B21\s*SCL[\s\S]*B22\s*SDA/)
   }
   await show(review)
   const key=review.review.ticket
   const code=(value,k=key)=>send('review:'+k+':'+value)
   await code('READY')
   await snap('review')
   if(stage!=='before'){
    assert.equal(await p.locator('#reviewForm input').count(),0)
    assert.equal(await p.locator('#haltReview').innerText(),'取消')
    assert.equal(await p.locator('.wire-row:not(.wire-head)').count(),2)
    const formText=await p.locator('#reviewForm').innerText()
    assert.doesNotMatch(formText,/PB6|PB7|SCL|SDA|kSa|I²C|高阻/)
    assert.match(formText,/B14[\s\S]*红灯[\s\S]*B21[\s\S]*B15[\s\S]*绿灯[\s\S]*B22/)
    await p.locator('.wire-row').first().hover()
    assert.equal(await p.locator('.wires .wire-muted').count(),1)
    const submit=p.locator('#submitReview')
    const box=await submit.boundingBox()
    assert(box.y+box.height<=height)
    await submit.dblclick()
    assert.equal(await p.locator('#haltReview').innerText(),'停止')
    assert.equal((await calls()).filter(s=>s.startsWith('@decision:')).length,1)
    await code('ACCEPTED','e'.repeat(32))
    assert(await p.locator('#presentation').isVisible())
    await code('ACCEPTED')
    assert(!await p.locator('#presentation').isVisible())
    assert(!(await calls()).includes('@leave'))
    assert((await calls()).includes('@accepted:'+key))
    assert(await p.locator('#experimentStop').isVisible())
    if(kind==='main'){
     assert.equal(await p.evaluate(()=>document.activeElement.id),'experimentStatus')
     await p.keyboard.press('Tab')
     assert.equal(await p.evaluate(()=>document.activeElement.id),'experimentStop')
    }
    const restoreSize=async(w,h)=>{
     await p.setViewportSize({width:w,height:h})
     const stop=p.locator('#experimentStop')
     await stop.waitFor()
     assert(await stop.evaluate(b=>{
      const r=b.getBoundingClientRect()
      return r.left>=0&&r.top>=0&&r.right<=innerWidth&&r.bottom<=innerHeight&&
       b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
     }))
    }
    await restoreSize(740,520)
    if(kind!=='main')await restoreSize(624,147)
    await restoreSize(width,height)
    if(kind==='main'){
     const emulation=await p.context().newCDPSession(p)
     for(const [w,h,dpr] of [[880,592,1.25],[740,520,1.5],[1100,740,1]]){
      await emulation.send('Emulation.setDeviceMetricsOverride',
       {width:w,height:h,deviceScaleFactor:dpr,mobile:false})
      await p.waitForFunction(([w,dpr])=>innerWidth===w&&devicePixelRatio===dpr,[w,dpr])
      assert.equal(await p.evaluate(()=>document.activeElement.id),'experimentStop')
      assert(await p.locator('#experimentStop').evaluate(b=>{
       const r=b.getBoundingClientRect()
       return b.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
      }))
     }
     await emulation.detach()
    }
    await snap('accepted')
    const update=async source=>{
     const msg={op:'update',owner:'a'.repeat(32),view_id:'2'.padStart(32,'0'),seq:++seq,
      data:{kind:'board',source,groups:[],focus:[]}}
     await send('display:'+seq+':'+JSON.stringify(msg))
    }
    await update('confirmed')
    assert(!await p.locator('#presentation').isVisible())
    assert.match(await p.locator('#experimentStatus').textContent(),/等待采集/)
    await snap('running')
    if(kind==='125'){
     await update('unknown')
     assert.match(await p.locator('#presentation').innerText(),/请勿移动/)
     assert(await p.locator('#experimentStop').isVisible())
    }
    await p.locator('#experimentStop').click()
    await update('confirmed')
    assert(await p.locator('#experimentStop').isDisabled())
    assert.match(await p.locator('#experimentStatus').textContent(),/等待关断/)
    await code('STOPPED')
    if(kind!=='main'&&kind!=='125')assert((await calls()).includes('@finished'))
    assert((await calls()).some(s=>s.endsWith('{"stop":true}')))
    const next='d'.repeat(32)
    await show({...review,review:{...review.review,ticket:next}})
    await code('READY',next)
    await submit.click()
    await p.locator('#haltReview').click()
    await code('ACCEPTED',next)
    assert(await p.locator('#presentation').isVisible())
    await code('UNKNOWN',next)
    await code('CLOSED',next)
    assert.match(await p.locator('#reviewForm output').innerText(),/核实/)
    await send('window:dismiss')
    const partial=structuredClone(review)
    partial.review.ticket='9'.repeat(32)
    partial.review.fixture.readings=null
    const rails=partial.review.fixture.rails
    rails.missing=Object.keys(rails.expected)
    rails.observed_mv={}
    partial.review.fixture.missing=['quiet_target','pullups_3v3']
    await show(partial)
    await code('READY',partial.review.ticket)
    assert.equal(await p.locator('#reviewForm input:checked').count(),0)
    assert(!await p.locator('[name=missing]').isVisible())
    assert.match(await p.locator('.unverified').innerText(),/不确定/)
    await snap('missing')
    const halt=await p.locator('#haltReview').boundingBox()
    assert(halt.y>=0&&halt.y+halt.height<=height)
    const replies=(await calls()).length
    await submit.click()
    assert(!(await calls()).slice(replies).some(m=>m.startsWith('@decision:')))
    assert(await p.locator('[name=missing]').isVisible())
    assert(await submit.isDisabled())
    assert.match(await p.locator('.verify-list').innerText(),/独立 3.3 V 上拉/)
    assert(await p.locator('.pair-meta').isVisible())
    for(const selector of ['.pair-meta','#haltReview','[name=missing]']){
     const box=await p.locator(selector).boundingBox()
     assert(box.y>=0&&box.y+box.height<=height)
    }
    await code('READY',partial.review.ticket)
    assert(await submit.isDisabled())
    await snap('verify')
    await p.locator('.verify-help summary').click()
    await snap('help')
    assert(await p.locator('.verify-help p').last().evaluate(el=>
      el.getBoundingClientRect().bottom<=document.querySelector('.review-foot').getBoundingClientRect().top))
    assert(await submit.isDisabled())
    await p.locator('.verify-help summary').click()
    await p.locator('[name=missing]').check()
    await p.locator('#returnReview').click()
    assert(await p.locator('.wire-overview').isVisible())
    await submit.click()
    assert(!(await p.locator('[name=missing]').isChecked()))
    assert(await submit.isDisabled())
    assert(!(await calls()).slice(replies).some(m=>m.startsWith('@decision:')))
    await p.locator('[name=missing]').check()
    await submit.click()
    assert((await calls()).some(m=>m.includes('"verified_missing":true')))
    await code('REVIEW_STALE',partial.review.ticket)
    await code('ACCEPTED',partial.review.ticket)
    assert(await p.locator('#presentation').isVisible())
    assert(await submit.isDisabled())
    await send('window:dismiss')
    assert((await calls()).includes('@leave'))
    assert(!(await p.locator('#presentation').isVisible()))
    const cancelKey='c'.repeat(32)
    await show({...review,review:{...review.review,ticket:cancelKey}})
    await code('READY',cancelKey)
    await p.locator('#haltReview').click()
    await code('ACCEPTED',cancelKey)
    await code('STOPPED',cancelKey)
    assert(await p.locator('#presentation').isHidden())
    assert.equal(await p.locator('#toast').textContent(),'已取消')
    assert.deepEqual((await calls()).filter(s=>s.startsWith('@decision:'+cancelKey+':')),
       ['@decision:'+cancelKey+':{"stop":true}'])
    const exp='8'.repeat(32)
    await show({...review,review:{...review.review,ticket:exp,expires_in:.18}})
    await code('READY',exp)
    await p.locator('.review-expired').waitFor()
    await code('ACCEPTED',exp)
    await snap('expired')
    assert.match(await p.locator('.review-expired').innerText(),/已过期，未接线/)
    assert(!(await calls()).some(s=>s.startsWith('@decision:'+exp+':')))
    await send('window:dismiss')
   }
   assert(!(await calls()).some(s=>s.startsWith('@audit:')))
   assert.deepEqual(errors,[])
   console.log(kind,stage,'passed')
   await p.close()
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
