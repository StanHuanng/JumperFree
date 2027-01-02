// Developer-only Edge checks. No hardware bridge, USB or user files. Run with Playwright installed.
const {chromium}=require('playwright'),{pathToFileURL}=require('url'),path=require('path')
const assert=require('assert').strict
;(async()=>{
 const b=await chromium.launch({channel:'msedge',headless:true})
 let peer
 try{
 const p=await b.newPage({deviceScaleFactor:1.25,viewport:{width:684,height:527}})
 p.setDefaultTimeout(2500)
 const errors=[]
 p.on('pageerror',e=>{errors.push(e.message);console.log(e.message)})
 await p.addInitScript(()=>{
  window.studioViewer=true;window.studioFramed=true;window.events=[];window.replies=[]
  Object.defineProperty(window.chrome,"webview",{value:{postMessage:line=>replies.push(line),addEventListener:(n,f)=>events.push(f)}})
 })
 const root=process.argv[2]||path.resolve(__dirname,'..')
 await p.goto(pathToFileURL(path.resolve(root,'ui/index.html')).href)
 const send=line=>p.evaluate(line=>window.events.forEach(f=>f({data:line})),line)
 let channel='d'.repeat(32)
 const post=code=>send('parts:'+channel+':'+code)
 const replies=()=>p.evaluate(()=>window.replies)
 let seq=0
 const show=async(data,code='show')=>{
  seq++
  await send('display:'+seq+':'+JSON.stringify({op:'show',owner:'a'.repeat(32),seq,view_id:seq.toString(16).padStart(32,'0'),data}))
  const prefix='@display:'+seq+':'
  await p.waitForFunction(key=>window.replies.some(line=>line.startsWith(key)),prefix)
  assert.equal((await replies()).find(line=>line.startsWith(prefix)),prefix+code)
 }
 const model={kind:'oled',rows:1,cols:4},item={item_id:'display',name:'四针显示屏',model,need:['variant','pins']}
 const form={kind:'parts',channel,request_id:'in_'+'b'.repeat(32),items:[item],cards:{},focus:[],ttl:900,occupied:[]}
 const open=async(d=form)=>{await show(d);await post('READY')}
 const btn=k=>p.locator('[data-part="'+k+'"]').first().click()
 const field=i=>p.locator('[data-index="'+i+'"]')
 const paste=async(i,str)=>{
  await field(i).click()
  if(await field(i).evaluate(el=>el.tagName==='BUTTON'))await btn('other')
  return field(i).evaluate((el,s)=>{el.focus();let data=new DataTransfer();data.setData('text/plain',s)
  el.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}))},str)}
 const values=()=>p.locator('.pin-label').evaluateAll(fields=>fields.map(f=>f.value))
 const answer=async()=>JSON.parse((await replies()).filter(x=>x.startsWith('@answer:')).at(-1).slice(41))
 await open()
 assert.deepEqual(await values(),['','','',''])
 assert.equal(await p.locator('input:focus').count(),0)
 // The active dialog owns one set of real window controls. It has no duplicate exit.
 assert.equal(await p.locator('.window-controls').count(),1)
 assert.equal(await p.locator('#presentation .window-controls button:visible').count(),2)
 assert.equal(await p.locator('[data-window=minimize]').isVisible(),false)
 assert.equal(await p.locator('[data-window=close]').getAttribute('aria-label'),'取消填写')
 assert.equal(await p.locator('#dismissView').isVisible(),false)
 const frame=action=>p.locator('[data-window="'+action+'"]')
 await frame('close').evaluate(el=>el.click())
 assert.deepEqual((await replies()).filter(line=>line.startsWith('@window:')),['@window:ready'])
 await frame('maximize').click()
 assert.equal((await replies()).at(-1),'@window:maximize')
 await send('window:maximized')
 await frame('restore').click()
 assert.equal((await replies()).at(-1),'@window:restore')
 await send('window:normal')
 assert.equal(await frame('maximize').getAttribute('aria-label'),'最大化')
 await field(0).focus()
 assert.equal(await p.locator('#cols').isVisible(),false)
 await p.locator('.pin-spec summary').click()
 await p.keyboard.press('Escape')
 assert.equal(await p.locator('#cols').isVisible(),false)
 assert.equal(await p.locator('#presentation').isVisible(),true)
 await p.locator('[data-leg=r1c1]').click()
 await btn('key-0')
 assert.equal(await p.getAttribute('.pin-label.target','data-slot'),'r1c2')
 assert.equal(await p.locator('input:focus').count(),0)
 await btn('other')
 await p.keyboard.type('VCC');await p.keyboard.press('Tab')
 assert(await field(2).evaluate(el=>el===document.activeElement))
 await paste(0,'SCL，SDA GND VCC')
 assert.match(await p.innerText('#partsNote'),/冲突/)
 await paste(2,'SDA SCL GND')
 assert.match(await p.innerText('#partsNote'),/原值/)
 await paste(0,'GND，VCC\tSCL, SDA')
 assert.equal(await p.locator('.pin-label.preview').count(),4)
 await p.keyboard.press('Escape')
 assert.deepEqual(await values(),['GND','VCC','',''])
 await paste(0,'GND，VCC\tSCL, SDA');await btn('apply')
 await show(form,'busy')
 assert.deepEqual(await values(),['GND','VCC','SCL','SDA'])
 await field(2).click()
 for(let i=0;i<4;i++){
  await btn('rotate')
  assert.equal(await p.getAttribute('.pin-label.target','data-slot'),'r1c3')
  if(i===1)assert.deepEqual(await values(),['SDA','SCL','VCC','GND'])
 }
 await btn('save')
 assert.deepEqual((await answer()).items[0].pin_slots.map(p=>p.label),['GND','VCC','SCL','SDA'])
 await post('RETRY')
 assert.equal(await field(0).evaluate(el=>el.value),'GND')
 await btn('save');await post('SAVED')
 const card={...item,card_id:'part_11',source:'personal',kind:'oled',pin_slots:(await answer()).items[0].pin_slots}
 const candidate={item_id:'inserted',name:'已插显示屏',candidate_ids:['part_11','part_12'],need:['variant','placement']}
 await open({...form,cards:{part_11:card,part_12:{...card,card_id:'part_12',pin_slots:card.pin_slots.slice().reverse()}},items:[candidate,{...item,model:{kind:'custom',rows:2,cols:4}},{...item,item_id:'last'}]})
 const tabStrip=await p.locator('.batch-nav').boundingBox(),controlBox=await p.locator('.window-controls').boundingBox()
 assert.ok(tabStrip.x+tabStrip.width<=controlBox.x)
 await btn('pick-0')
 await p.selectOption('#pitch_mm','2.54');await p.check('#clearance')
 await p.locator('[data-hole=A3-4] rect').first().click({force:true})
 assert.match(await p.innerText('#placeStatus'),/A6/)
 await btn('rotate')
 assert.match(await p.innerText('#placeStatus'),/超出|共用/)
 await btn('next')
 await paste(0,'+ GND GND NC A B C D')
 assert.match(await p.innerText('#partsNote'),/原值/)
 await paste(0,'+ GND GND NC');await btn('apply')
 assert.deepEqual(await values(),['+','GND','GND','NC','','','',''])
 await p.locator('.pin-spec summary').click()
 await btn('size-1-8')
 assert.deepEqual(await values(),Array(8).fill(''))
 assert.equal(await p.locator('.old button').count(),4)
 await p.locator('.pin-spec summary').click()
 await p.fill('#cols','10');await btn('set')
 assert.equal(await p.locator('[data-leg]').count(),10)
 await btn('old-0')
 await btn('next');await btn('missing')
 await btn('goto-0');await btn('save')
 const result=(await answer()).items
 assert.equal(result[0].placement.clip,'A3')
 assert.equal(result[1].pin_slots.length,10)
 assert.equal(result[1].pin_slots[0].label,'+')
 assert.equal(result[2].choice,'unavailable')
 await post('SAVED')
 await p.setViewportSize({width:624,height:467})
 await p.emulateMedia({reducedMotion:'reduce'})
 await open({...form,items:[{...item,model:{...model,rows:2},need:['pins','placement']}]})
 await btn('key-0')
 await btn('rotate')
 assert.equal(await p.locator('.pin-model').evaluate(el=>el.getAnimations().length),0)
 await btn('rotate')
 assert(await p.locator('.part-scroll').evaluate(el=>el.scrollHeight===el.clientHeight&&el.scrollWidth===el.clientWidth))
 await btn('locate')
 assert.equal(await p.locator('.position-panel').isVisible(),true)
 await btn('locate')
 assert.equal(await field(0).evaluate(el=>el.value),'GND')
 await btn('missing');await btn('restore')
 assert.equal(await field(0).evaluate(el=>el.value),'GND')
 await frame('close').click()
 assert.ok((await replies()).includes('@dismiss'))
 assert.equal(await p.locator('#presentation').isVisible(),false)
 assert.equal(await p.locator('.window-controls button:visible').count(),3)
 assert.ok((await replies()).includes('@leaveParts'))
 assert.ok(!(await replies()).some(l=>l.startsWith('@decision:')))
 const part=(id,name,start,count,dual=false)=>({id,name,first:start,orientation:dual?'USB →':'首脚朝左',
  rows:(dual?['A','B']:[start[0]]).map(row=>Array.from({length:count},(_,j)=>({
   node:row+(Number(start.slice(1))+j),label:'P'+(j+1),owners:[id]})))})
 const devices=[part('cpu','S3','A10',9,true),part('air','AHT','A1',4),
  part('rom','Flash','A19',6),part('lx','BH1750','B20',5)]
 const groups='B18 A1 A19 B20 A10 B10 A18 B16 B17 A4 A22 A24 B21 B24'.split(' ')
  .map(node=>({nodes:[node],color:'#32ad64',label:node}))
 const board={kind:'board',source:'pins',focus:[],groups,devices}
 await show(board)
 assert.equal(await p.locator('.part-boundary').count(),4)
 assert.equal(await p.locator('.part-group').count(),4)
 assert.equal(await p.locator('.part-group .keydot:not(.unlit)').count(),14)
 assert.equal(await p.locator('.part-group').first().locator('.part-column').count(),9)
 assert.ok((await p.locator('.part-boundary').first().textContent()).includes('USB →'))
 await p.locator('.part-group').last().click()
 assert.equal(await p.locator('.part-boundary.chosen').getAttribute('aria-label'),'BH1750')
 await p.locator('.part-boundary text').nth(1).click()
 assert.ok((await p.locator('.part-group[aria-pressed=true]').textContent()).includes('AHT'))
 await p.setViewportSize({width:554,height:488})
 const overlap=part('second','AHT','A1',4)
 overlap.rows[0].reverse();overlap.rows[0][1].label=null
 overlap.first='A4';overlap.rows[0][0].owners=['air','second']
 await show({...board,devices:[...devices,overlap]})
 const duplicate=p.locator('.part-group').last()
 await duplicate.click()
 assert.ok((await duplicate.textContent()).includes('共用'))
 assert.equal(await duplicate.locator('.spare').count(),1)
 assert.equal(await p.locator('.part-boundary.chosen').getAttribute('aria-label'),'AHT · second')
 assert.ok(await p.locator('.present-board aside').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
 await p.setViewportSize({width:684,height:527})
 const target=part('t','C532','A1',20,true)
 target.ends=['J3','Type-C'];target.orientation='J3 ← · Type-C →'
 const display=part('d','OLED','B19',4)
 await show({...board,devices:[target,display],groups:[]})
 const ends=p.locator('.connector-end')
 assert.deepEqual(await ends.allTextContents(),['← J3','Type-C →'])
 assert.ok((await ends.first().boundingBox()).x<(await ends.last().boundingBox()).x)
 assert.ok((await p.locator('.part-group').first().textContent()).includes('Type-C →'))
 await show({kind:'board',source:'unknown',groups:[],focus:[],railConflict:true})
 assert.ok((await p.locator('.rail-stop').textContent()).includes('先断开所有外部电源'))
 assert.equal(await p.locator('.part-boundary').count(),0)
 // Names stay plain text and do not enable any hardware fields.
 const review={nodes:['A3'],mode:null,known:{},hints:{A3:'VCC"><script>'},changes:[],ticket:'f'.repeat(32)}
 const pair={...review,nodes:['B14','B15','B21','B22'],changes:[{after:['B14','B21']},{after:['B15','B22']}],
  expires_in:180,fixture:{address:60,pins:{B14:{name:'PB6'},B15:{name:'PB7'},B21:{name:'SCL'},B22:{name:'SDA'}},
   readings:{gpio:{B14:{name:'PB6'},B15:{name:'PB7'},A12:{name:'PA4'},A15:{name:'PA1'}}}}}
 await show({kind:'board',source:'plan',groups:[],focus:[],review:pair})
 assert.equal((await replies()).filter(line=>line==='@review:'+pair.ticket).length,1)
 assert.equal(await p.locator('#submitReview').isDisabled(),true)
 await send('review:'+pair.ticket+':READY')
 assert.equal(await p.locator('#submitReview').isEnabled(),true)
 assert.equal(await p.locator('#reviewForm input:not([type=checkbox]),#reviewForm select').count(),0)
 assert.equal(await p.locator('#reviewForm :checked').count(),0)
 assert.ok((await p.locator('#reviewForm').textContent()).includes('0x3C'))
 assert.ok((await p.locator('#reviewForm').textContent()).includes('独立 3.3 V 上拉'))
 assert.ok(!(await replies()).some(l=>l.startsWith('@decision:')))
 await send('window:dismiss')
 const located={model,pin_slots:card.pin_slots,rotation_deg:0,mapping:card.pin_slots.map((s,i)=>({id:s.id,clip:'A'+(3+i),hole:4}))}
 await show({kind:'board',source:'layout',groups:[],focus:[],placements:[located],review})
 await send('review:'+review.ticket+':READY')
 assert.equal(await p.locator('#reviewForm [name=pin]').inputValue(),review.hints.A3)
 assert.equal(await p.locator('g.fitted').count(),4)
 assert.equal(await p.locator('#reviewForm script').count(),0)
 assert.equal(await p.locator('#reviewForm :checked:not(option)').count(),0)
 for(const name of ['role','mv','basis'])assert.equal(await p.locator('#reviewForm [name='+name+']').inputValue(),'')
 await show(form,'busy')
 await send('window:dismiss')
 assert.equal(await p.locator('#presentation').isVisible(),false)
 assert.ok((await replies()).includes('@leave'))
 assert.ok(!(await replies()).some(l=>l.startsWith('@decision:')))
 // Unknown model. Same orientation, only two different pin labels on each card.
 const shot=async name=>{
  if(process.env.JF_SHOTS)await p.screenshot({path:path.join(process.env.JF_SHOTS,name+'.png')})
 }
 const spec={kind:'custom',rows:1,cols:4}
 const sample={...item,item_id:'sensor',name:'四针传感器',model:spec,candidate_ids:['option_0_0','option_0_1']}
 const cards=Object.fromEntries(sample.candidate_ids.map((id,i)=>[id,{
  card_id:id,source:'candidate',name:sample.name,model:spec,kind:spec.kind,
  reference_source:'排针 '+(i?'B':'A'),
  pin_slots:(i?['VCC','GND','SCL','SDA']:['GND','VCC','SCL','SDA']).map((label,j)=>({label,id:'r1c'+(j+1)}))
 }]))
 await p.evaluate(()=>{
  window.counts={focus:0,typing:0,clicks:0}
  document.addEventListener('focusin',e=>{if(e.target.matches('input[type=text],input:not([type]),textarea'))counts.focus++})
  document.addEventListener('input',e=>{if(e.target.matches('input.pin-label'))counts.typing++})
  document.addEventListener('click',e=>{if(e.isTrusted)counts.clicks++})
 })
 const count=async()=>p.evaluate(()=>{const c=counts;window.counts={focus:0,typing:0,clicks:0};return c})
 // Optional live round trip over an isolated Python stdio test peer.
 let read
 if(process.env.JF_TEST_PYTHON){
  peer=require('child_process').spawn(process.env.JF_TEST_PYTHON,['-X','utf8',path.join(__dirname,'parts_roundtrip.py')],
    {stdio:['pipe','pipe','inherit']})
  const lines=require('readline').createInterface({input:peer.stdout})[Symbol.asyncIterator]()
  read=async()=>JSON.parse((await lines.next()).value)
 }
 const sheet=async fallback=>{
  const data=peer?await read():fallback
  channel=data.channel
  await open(data)
 }
 const submitLocal=async()=>{
  if(peer)peer.stdin.write(JSON.stringify({channel,answer:await answer()})+'\n')
  await post('SAVED')
 }
 await sheet({...form,items:[sample],cards})
 assert.equal(await p.locator('.pick.chosen').count(),0)
 assert.equal(await p.locator('.pick .diff').count(),4)
 await btn('pick-1')
 assert.equal(await p.locator('[data-part=save]').innerText(),'保存并继续')
 await shot('01-variants')
 await btn('save')
 assert.deepEqual((await answer()).items,[{item_id:'sensor',choice:'selected',card_id:'option_0_1'}])
 assert.deepEqual(await count(),{typing:0,focus:0,clicks:2})
 await submitLocal()
 const partial={...item,model:spec,known_labels:{r1c1:'GND',r1c2:'VCC'},
    missing_slot_ids:['r1c3','r1c4'],suggestions:{r1c3:['SCL','SCK'],r1c4:['SDA','SDI']}}
 await p.setViewportSize({width:760,height:562})
 await sheet({...form,items:[partial,{...item,item_id:'last',name:'传感器'}]})
 assert.equal(await p.getAttribute('.pin-label.target','data-slot'),'r1c3')
 await shot('02-missing')
 await btn('key-0')
 assert.equal(await p.innerText('[data-part=key-0]'),'SDA')
 await btn('key-0');await btn('next');await btn('unsure');await btn('save')
 assert.deepEqual((await answer()).items[0].pin_slots.map(s=>s.label),['GND','VCC','SCL','SDA'])
 assert.equal((await answer()).items[1].choice,'unsure')
 assert.deepEqual(await count(),{typing:0,focus:0,clicks:5})
 await submitLocal()
 if(peer){
  const report=await read()
  assert.deepEqual(report,{displays:2,opens:0,unknowns:['pin:A3','pin:B3','current_state'],moves:0})
  console.log('MCP + Edge round trip passed',report)
 }
 channel=form.channel
 await p.setViewportSize({width:1100,height:740})

 await open({...form,items:[sample],cards})
 await btn('pick-0');await btn('own')
 assert.deepEqual(await values(),['GND','VCC','SCL','SDA'])
 await p.setViewportSize({width:880,height:592})
 await btn('slot-1')
 assert.equal(await p.getAttribute('.pin-label.target','data-slot'),'r1c2')
 await shot('04-zoom')
 await btn('key-0');await btn('undo')
 assert.deepEqual(await values(),['GND','VCC','SCL','SDA'])
 await p.locator('.keys.current').getByText('GND',{exact:true}).click();await btn('slot-2');await p.getByRole('button',{name:'NC',exact:true}).click()
 await btn('slot-3');await btn('empty')
 await btn('rotate');await btn('save')
 assert.deepEqual((await answer()).items[0].pin_slots.map(s=>s.empty?'empty':s.label),['GND','GND','NC','empty'])
 assert.deepEqual(await count(),{clicks:12,typing:0,focus:0})
 await post('SAVED')
 await open({...form,items:[{...partial,need:['pins','signal_mv']}]})
 assert.equal(await p.locator('.signal-level .chosen').count(),0)
 await btn('other');await p.fill('input.pin-label','DATA_READY_LONG_LABEL_30')
 await p.keyboard.press('Enter')
 await btn('key-0')
 await btn('mv-0');await btn('save')
 const custom=(await answer()).items[0]
 assert.equal(custom.pin_slots[2].label,'DATA_READY_LONG_LABEL_30')
 assert.equal(custom.signal_mv,null)
 assert.deepEqual(await count(),{clicks:4,typing:1,focus:1})
 await post('SAVED')
 // Main-window completion closes the sheet instead of showing the compact viewer receipt.
 await p.setViewportSize({width:1100,height:740})
 await p.evaluate(()=>{window.studioViewer=false})
 await open({...form,items:[sample],cards})
 await p.locator('[data-part=pick-0]').focus()
 await p.keyboard.press('Enter')
 assert.equal(await p.locator('.pick.chosen').count(),1)
 await p.locator('[data-part=save]').focus()
 await p.keyboard.press('Space')
 assert.equal((await answer()).items[0].card_id,'option_0_0')
 await post('SAVED')
 assert.equal(await p.locator('#presentation').isVisible(),false)
 await p.evaluate(()=>{window.studioViewer=true})
 await show({kind:'board',source:'layout',groups:[],focus:[],review:{...review,hints:{}}})
 await send('review:'+review.ticket+':READY')
 assert.equal(await p.locator('[name=pin]').inputValue(),'')
 await p.selectOption('[name=pin]','SCL')
 assert.equal(await p.locator('#reviewForm :checked:not(option)').count(),0)
 await shot('03-review')
 await send('window:dismiss')
 assert.deepEqual(errors,[])

 // The one-shot interruption requires a fresh meter value on the local channel.
 const trial={...review,ticket:'c'.repeat(32),terminal:'A3',nodes:['A3','B5'],
  known:{A3:{name:'SCL',role:'open_drain',mv:3300},B5:{name:'SDA',role:'open_drain',mv:3300}},
  task:{action:'repair',name:'clock',nodes:['A3','B5'],address:60}}
 await show({kind:'board',source:'layout',groups:[],focus:trial.nodes,review:trial})
 await send('review:'+trial.ticket+':READY')
 const meter=p.locator('#reviewForm [name=meter]')
 assert.equal(await meter.inputValue(),'')
 assert.equal(await p.locator('#reviewForm [name=probe]').count(),1)
 assert.equal(await p.locator('#reviewForm :checked').count(),0)
 await p.locator('#reviewForm [name=conditions]').check()
 await p.locator('#reviewForm [name=probe]').check()
 await p.locator('#submitReview').click()
 assert.ok(!(await replies()).some(l=>l.startsWith('@decision:')))
 await meter.fill('3300')
 await p.locator('#submitReview').click()
 const decision=(await replies()).find(l=>l.startsWith('@decision:'+trial.ticket+':'))
 assert.deepEqual(JSON.parse(decision.slice(43)),{modes:['disturb'],independent_mv:3300,
    pins:{},minutes:30,conditions:true})
 await send('review:'+trial.ticket+':ACCEPTED')
 assert.ok(!await p.locator('#presentation').isVisible())
 assert.ok(await p.locator('#experimentStop').isVisible())
 assert.equal((await replies()).filter(l=>l.startsWith('@decision:'+trial.ticket+':')).length,1)
 assert.deepEqual(errors,[])

 console.log('parts and diagnostic UI passed')
 }finally{peer?.stdin.end();await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})
