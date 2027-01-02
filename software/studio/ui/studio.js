const $ = s=>document.querySelector(s)
const page = $('#page'), modal = $('dialog'), pipe = window.chrome?.webview
const names={device:'我的 Mini',lights:'灯光',library:'器件库'}
const clients=['Codex','Claude Code','Cursor','其他 MCP 客户端']
const displayClient=c=>c===clients[3]?'其他应用':c
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const pending=new Map()
let seq=0,view='device',busy=false,pollBusy=false,connecting=false,toastId
let env,setup,board,ports=[],client,register,phase='check',replay=false,issue=''
let light,syncing=false,applying=false,syncError='',lightRev=0,lightTimer,localCards=[]
let releaseWarning='',sessionStatus='',anotherSession=false
function setSessionStatus(text){
 sessionStatus=text
 if(anotherSession){issue='';anotherSession=false}
 if(phase==='home'&&view==='device')dashboard()
}
const esc = v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const action=(id,label,kind='',ic='')=>`<button class="${kind}" data-a="${id}">${ic?icon(ic,16):''}${label}</button>`
const ib=(id,ic,title)=>`<button class="icon" title="${title}" aria-label="${title}" data-a="${id}">${icon(ic)}</button>`
function request(method,args={}) {
 if(!pipe) return Promise.reject(Error('请打开 JumperFree Studio'))
 return new Promise((resolve,reject)=>{
  const id=++seq
  const timer=setTimeout(()=>{pending.delete(id);reject(Error('请重新打开 Studio'))},18000)
  pending.set(id, response=>{clearTimeout(timer);pending.delete(id);response.error?reject(Object.assign(Error(response.error),{code:response.code})):resolve(response.value)})
  pipe.postMessage(JSON.stringify({id,method,args}).replace(/[^\x00-\x7f]/g,c=>'\\u'+c.charCodeAt(0).toString(16).padStart(4,'0')))
 })
}
pipe?.addEventListener('message',e=>pending.get(e.data.id)?.(e.data))
function clearToast(){
 clearTimeout(toastId)
 const node=$('#toast')
 node.classList.remove('on')
 node.textContent=''
}
function toast(message){
 const node=$('#toast');node.textContent=message;node.classList.add('on')
 clearTimeout(toastId);toastId=setTimeout(clearToast,3200)
}
function dialog(title,body){
 modal.innerHTML=`<div class="flex"><h2>${title}</h2>${ib('close','close','关闭')}</div>`+body+'<div role="alert" id="error"></div>'
 if(!modal.open)modal.showModal()
 modal.scrollTop=0
}
function error(e){
 const msg=e.message||String(e)
 if(modal.open){$('#error').textContent=msg;$('#error').scrollIntoView({block:'nearest'})}else toast(msg)
}
async function copy(s){
 try{await navigator.clipboard.writeText(s)}
 catch{const t=document.createElement('textarea');t.value=s;(modal.open?modal:document.body).append(t);t.select();const ok=document.execCommand('copy');t.remove();if(!ok)throw Error('请手动选中文字复制。')}
 if(modal.open){$('#feedback')?.remove();modal.insertAdjacentHTML('beforeend','<div role="status" id="feedback">已复制</div>')}else toast('已复制')
}

function moveSelection(from,active){
 if(!from||!active||matchMedia('(prefers-reduced-motion: reduce)').matches)return
 const to=active.getBoundingClientRect()
 if(!to.width||!from.width||Math.abs(from.left-to.left)<1)return
 const highlight=document.createElement('i')
 highlight.className='sliding-highlight'
 active.prepend(highlight)
 const shift=from.left-to.left+(from.width-to.width)/2
 const motion=highlight.animate([{transform:`translateX(${shift}px) scaleX(${from.width/to.width})`},{transform:'none'}],
   {duration:180,easing:'cubic-bezier(.16,1,.3,1)'})
 motion.onfinish=()=>highlight.remove()
}
function shell(){
 const from=$('nav button[aria-current]')?.getBoundingClientRect()
 document.body.classList.toggle('wizard',phase!=='home')
 $('nav').innerHTML=Object.entries(names).map(([id,label])=>
  `<button data-a="go-${id}" ${id===view?'aria-current="page"':''}>${label}</button>`).join('')
 moveSelection(from,$('nav button[aria-current]'))
 $('#menu').innerHTML=ib('settings','settings','设置')
}
async function go(t){
 if(connecting||phase!=='home')return
 modal.close();view=t;shell();page.scrollTop=0
 if(t==='device')return dashboard()
 if(t==='lights'&&light)return lights()
 page.innerHTML='<div class="loading" aria-label="载入中"></div>'
 const data=await request(t)
 if(view!==t)return
 if(t==='library'){localCards=data;library()}
 if(t==='lights'){light={...(board?.startup||data)};lights()}
}
function wizard(n,art,title,controls='',notice=''){
 document.body.classList.add('wizard')
 page.innerHTML=`<section class="stage" data-stage="${n}">
 ${art?`<div class="artboard">${art}</div>`:''}
 <div class="step-copy">
 ${n>1&&!connecting?`<div class="step-count">第 ${n} 步 <i></i> 共 3 步</div>`:''}
 <h1 aria-live="polite">${esc(title)}</h1>
 ${notice?`<p ${issue?'role="alert"':''}>${esc(notice)}</p>`:''}
 ${controls?`<div class="step-actions">${controls}</div>`:''}
 ${n>1&&!connecting?action('later',setup?'返回设备':'稍后设置','skip'):''}</div></section>`
}
function agentChoices(){
 return '<div class="choose">'+clients.map((c,i)=>{
  const current=board?.clients.includes(c)||setup?.client===c
  return `<button data-a="client-${i}">${agentMark(i)}<span>${displayClient(c)}</span>${current?'<small>已接入</small>':env.clients[c]?'<small>已安装</small>':''}${icon(current?'check':'next',16)}</button>`
 }).join('')+'</div>'
}
function device(){
 if(view!=='device')return
 if(phase==='check')return wizard(1,loadingMark(),issue||'正在检查电脑环境',issue?action('retry','重试','primary','refresh'):'')
 if(phase==='connect'){
  const blocked=board&&!board.ready
  return wizard(2,drawing({cable:true}),connecting?'正在寻找 Mini…':blocked?'已暂停连接':'用 USB 线接上 Mini',
   connecting?'':action('connect',issue||blocked?'重新检测':'检测并连接','primary','usb'),
   issue||(blocked?'请先检查设备':connecting?'':'请先确认 Mini 的插孔都是空的。'))
 }
 if(phase==='agent')return wizard(3,'','选择你的 AI 助手',agentChoices(),'以后在它的对话里说出你想做的事。')
 if(phase==='matched')return wizard(3,'<div class="success">'+icon('approved',50)+'</div>',displayClient(client)+' 已接入')
 dashboard()
}
function dashboard(){
 shell()
 const ready=board?.ready
 const own=!!$('#experimentStatus')
 const label=releaseWarning||sessionStatus||(connecting?'正在连接':syncing?'灯光同步中':issue||(ready?'已连接':board?'请先检查设备':ports.length?'待连接':'未连接'))
 const connected=ready&&!issue&&!connecting&&!releaseWarning&&!own
 const state=own||connected?'good':issue||board?.locked?'warn':''
 const linked=setup&&(!board||sameDevice(setup,board))
 const agentLabel=linked?displayClient(setup.client):'选择 AI 助手'
 page.innerHTML=`<section class="home">
 <div class="artboard">${drawing({live:syncing,cable:!ready&&!board&&!ports.length})}</div>
 <div class="device-info"><h1>JumperFree Mini</h1>
 <div class="status ${releaseWarning?'warn':state}" role="status"><i></i>${esc(label)}
 ${connected&&!syncing?ib('connect','refresh','重新检测'):''}</div>
 <div class="dock">
 ${!own&&!releaseWarning&&!connected&&!connecting?action('connect',board||issue||sessionStatus?'重新检测':'一键检测','primary','usb'):''}
 ${connected?`<button data-a="agent" class="app-link">${linked?'AI 助手<small>'+esc(agentLabel)+'</small>':agentLabel}${icon('next',16)}</button>
 ${linked&&!syncing?`<button data-a="first" class="shortcut">试着点亮两盏灯${icon('next',16)}</button>`:''}
 ${syncing?action('stop','停止同步','shortcut','power'):`<button data-a="go-lights" class="shortcut">设置开机灯光${icon('next',16)}</button>`}`:''}</div>
 </div>
 </section>`
 if(syncing)paint()
}
function sameDevice(saved,p){
 return saved.serial?saved.serial===p.serial:saved.port===p.port
}
function present(b){
 return ports.some(p=>p.port===b.port&&p.serial===b.serial&&p.location===b.location)
}
async function begin(force=false){
 if(connecting||syncing||applying)return
 replay=force;view='device';phase='check';issue='';modal.close();device()
 try{
  const [result]=await Promise.all([request('environment'),sleep(1280)])
  env=result
  setup=env.setup
  ports=await request('ports')
  phase=force||!setup?'connect':'home'
  if(!$('#presentation').open&&!$('#experimentStatus')&&phase==='home'&&ports.length===1&&sameDevice(setup,ports[0]))return detect()
 }catch(e){issue=e.message}
 device()
}
async function poll(){
 if(pollBusy||connecting||applying)return
 pollBusy=true
 try{
  const data=await request('ports')
  if(syncing&&!applying){
   const state=await request('live')
   if(!applying&&board&&state.saved){board.startup=state.saved;syncLabels()}
   if(!state.active&&!applying){
    syncing=false;syncError=issue=state.message||'';lightRev++
    if(issue)board=null
    refresh()
   }
  }
  if(JSON.stringify(data)===JSON.stringify(ports))return
  ports=data
  if(!$('#experimentStatus'))sessionStatus=''
  if(board&&!present(board)){
   board=null;register=null;syncing=false;issue=syncError=''
   if(modal.open&&$('#hardware'))modal.close()
   if(phase!=='home')phase='connect'
  }
  if(!board)issue=''
  refresh()
 }finally{pollBusy=false}
}
function refresh(){
 if(view==='lights')syncLabels()
 if(view==='device')device()
}
async function detect(){
 if(releaseWarning)return toast(releaseWarning)
 if($('#experimentStatus'))return toast('请先结束当前实验')
 if(connecting||syncing||applying)return
 const guided=phase==='connect'||phase==='agent'
 connecting=true;issue=syncError=sessionStatus='';anotherSession=false;register=null;board=null;modal.close()
 refresh()
 try{
  const [report]=await Promise.all([request('identify'),sleep(guided?500:220)])
  ports=await request('ports')
  if(!present(report))throw Error('请重新连接 Mini')
  board=report
  if(setup&&(!sameDevice(setup,board)||(board.ready&&clients.slice(0,3).includes(setup.client)&&!board.clients.includes(setup.client))))setup=null
  if(board.locked)issue='设备保护已开启，请暂停使用'
  if(board.ready&&guided)phase='agent'
 }catch(e){
  anotherSession=e.code==='PORT_BUSY'
  issue=anotherSession&&sessionStatus?'':e.message
 }
 finally{connecting=false;refresh()}
}
const starter='请帮我的 JumperFree Mini 完成第一次亮灯。先确认插孔为空，再点亮 A3 和 B5，在 Studio 显示板图，告诉我位置和颜色，等我确认后再熄灯。不要接线或供电。'
function firstLight(restart=false){
 if(!setup)return agent()
 const name=displayClient(setup.client)
 const tip=restart?'重新打开 '+name:'打开 '+name
 dialog('试着点亮两盏灯',`<div id="hardware" class="first-light">
  <div class="prompt-art">${icon('lights',42)}<i></i>${agentMark(clients.indexOf(setup.client))}</div>
  <p>复制后，${esc(tip)}，粘贴到新对话。</p>
  <details><summary>只亮灯，不接线，不供电 ${icon('down',15)}</summary><p>${esc(starter)}</p></details></div>
 <div class="end">${action('close','稍后','ghost')}${action('starter','复制给 '+esc(name),'primary','copy')}</div>`)
}
function settings(){
 dialog('设置',`<div class="choose">
 <button data-a="agent">${icon('agent')}<span>AI 助手</span><small>${esc(displayClient(setup?.client)||'未接入')}</small>${icon('next',16)}</button>
 ${setup?'<button data-a="first">'+icon('sun')+'<span>第一次亮灯</span>'+icon('next',16)+'</button>':''}
 <button data-a="guide">${icon('refresh')}<span>重新体验首次设置</span>${icon('next',16)}</button></div>`)
}
async function agent(){
 if(!board?.ready){
  await detect()
  if(!board?.ready){if(view==='library')toast(issue||'请先连接 Mini');return}
 }
 dialog('选择 AI 助手','<div id="hardware"></div>'+agentChoices())
}
async function preview(i){
 client=clients[i]
 register=await request('preview',{client})
 const {mode}=register,manual=mode==='copy'
 const name=displayClient(client)
 if(mode==='missing'||mode==='conflict'){
  const tip=mode==='missing'?'未找到 Claude Code':'请先移除 Claude Code 中原有的 Mini 连接'
  return dialog(esc(name),'<div id="hardware"></div><p>'+tip+'</p><div class="end">'+action('back','返回','secondary')+'</div>')
 }
 const prompt=manual?'在应用中导入配置后重新打开' :
  mode==='same'?'已接入':mode==='replace'?'更新此应用的 Mini 连接？':'允许 '+name+' 使用 Mini？'
 dialog(esc(name),`<div id="hardware" class="pair">${agentMark(i)}<span></span><img src="mark.svg" alt="JumperFree"></div>
 <p>${esc(prompt)}</p>
 <div class="end">${action('back','返回','ghost')}${manual?action('snippet','复制配置','secondary','copy'):''}
 ${action(manual||mode==='same'?'manual':'install',manual?'验证':mode==='same'?'完成':mode==='replace'?'更新':'接入','primary')}</div>`)
}
async function complete(write){
 const onboarding=phase==='agent'||!setup
 if(write)await request('install',{client})
 setup=await request('complete',{client})
 if(!board.clients.includes(client))board.clients.push(client)
 modal.close();phase='matched';view='device';replay=false;connecting=true;device()
 await sleep(880)
 phase='home';connecting=false;dashboard()
 if(onboarding)firstLight(write)
 else if(write)toast('重新打开 '+displayClient(client)+' 后生效')
}

const parts={
 temp:['温湿度传感器','测量室内的温度和湿度'],
 gate:['光电开关','感应物体经过'],
 flash:['存储芯片','保存小项目的数据'],
 sun:['光照传感器','感应环境的明暗变化'],
 oled:['小显示屏','显示文字和图案'],
 led:['彩色灯','混合红、绿、蓝三种颜色'],
 mic:['麦克风','采集周围的声音'],
 sound:['蜂鸣器','发出提示音']
}
function library(){
 page.innerHTML=`<section class="collection"><div class="library-head"><h1>器件库</h1><label class="search">${icon('search',20)}<input type="search" placeholder="找器件或用途" aria-label="搜索器件" id="filter"></label></div>
 <div class="grid"></div></section>`
 $('#filter').oninput=renderCards;renderCards()
}
function renderCards(){
 const q=$('#filter').value.toLowerCase().trim()
 $('.grid').innerHTML=localCards.map((c,i)=>{
  const name=c.source==='example'?parts[c.kind]?.[0]||c.name:c.name
  const use=c.source==='example'?parts[c.kind]?.[1]:''
  if(!(name+c.name+(use||'')).toLowerCase().includes(q))return ''
  const similar=localCards.filter(other=>other.name===c.name&&other.pin_slots)
  const variant=c.pin_slots&&similar.length>1?'<div class="card-labels">'+c.pin_slots.map((p,j)=>
   '<span class="'+(similar.some(x=>x.pin_slots[j]?.label!==p.label)?'diff':'')+'">'+esc(p.label??'—')+'</span>').join('')+'</div>':''
  const flag=c.source==='personal'?'<i class="saved-card" title="个人器件">'+icon('bookmark',16)+'</i>':c.draft?'<small>草稿</small>':''
  return `<button data-a="card-${i}" class="card">${flag}${chipArt(c.kind,c.count,cardModel(c,c.count))}<span>${esc(name)}</span>${use?'<small>'+esc(use)+'</small>':''}${variant}</button>`
 }).join('')||'<p>没有找到器件</p>'
}
async function card(i){
 const c=localCards[i],detail=await request('card',{card_id:c.card_id})
 const desc=c.source==='example'?parts[c.kind]?.[1]:c.draft?'草稿':'个人器件'
 const pins=detail.pin_slots?.map(p=>p.label)??detail.pins??[]
 const rowWidth=c.model?.cols??pins.length
 const rows=[]
 for(let j=0;j<pins.length;j+=rowWidth)rows.push(pins.slice(j,j+rowWidth))
 dialog(esc(c.name),`<div class="part">${chipArt(c.kind,c.count,cardModel(c,c.count))}</div>
 <p class="card-meta">${esc(desc||'器件')} · ${c.count} 针</p>
 ${rows.map(a=>'<div class="card-labels">'+a.map(v=>'<span>'+esc(v??'—')+'</span>').join('')+'</div>').join('')}
 <div class="end">${action('export-'+i,'复制给 AI 助手','secondary','copy')}</div>`)
}
async function refreshParts(){
 if(window.studioViewer||view!=='library')return
 const data=await request('library')
 if(view==='library'&&$('#filter')){localCards=data;renderCards()}
}
const colors={'#ed713f':'橘橙','#ffb742':'琥珀','#57c4a6':'薄荷','#3f8de9':'湖蓝','#a984eb':'紫藤'}
function lights(){
 const picker=Object.entries({wave:'波浪',breath:'呼吸',still:'常亮',off:'熄灯'}).map(([k,v])=>
  `<button data-a="fx-${k}" aria-pressed="${k===light.effect}">${icon(({still:'sun',off:'power'})[k]||k,20)}${v}</button>`).join('')
 page.innerHTML=`<section class="light-layout"><div class="display">
 <div class="artboard">${drawing({live:true})}</div>
 <div class="status" id="lightState" role="status"></div></div>
 <div class="panel"><h2>选择灯效</h2><div class="fx" role="group" aria-label="灯效">${picker}</div>
 <fieldset ${light.effect==='off'?'disabled':''}>
 <div class="swatches">${Object.entries(colors).map(([c,n])=>`<button aria-label="${n}" aria-pressed="${light.color===c}" style="background:${c}" data-a="color-${c}"></button>`).join('')}
 <label class="palette" title="自定义颜色"><input aria-label="自定义颜色" type="color" value="${esc(light.color)}">${icon('plus',16)}</label></div>
 ${['brightness','speed'].map((k,i)=>`<label class="meter"><span>${icon(i?'speed':'sun',18)}${['亮度','速度'][i]}<output>${light[k]}%</output></span>
 <input aria-label="${i?'速度':'亮度'}" type="range" min="1" max="100" data-k="${k}" value="${light[k]}" ${i&&light.effect==='still'?'disabled':''}></label>`).join('')}
 </fieldset><div id="syncline"></div></div></section>`
 $('input[type=color]').oninput=e=>{
  light.color=e.target.value
  document.querySelectorAll('[data-a^="color-"]').forEach(el=>el.setAttribute('aria-pressed',el.dataset.a==='color-'+light.color))
  changed()
 }
 document.querySelectorAll('[data-k]').forEach(el=>el.oninput=()=>{
  light[el.dataset.k]=Number(el.value);el.parentElement.querySelector('output').textContent=el.value+'%';changed()
 })
 paint();syncLabels()
}
function syncLabels(){
 if(!$('#syncline'))return
 const available=board?.ready
 const errorText=syncError||issue||(board&&!available?'请先检查设备':'')
 const off=light.effect==='off'
 const saved=available&&board.startup&&['effect','color','brightness','speed'].every(k=>board.startup[k]===light[k])
 const stored=off?'开机灯光已关闭':'已设为开机灯光'
 const label=connecting?'正在连接':errorText||(saved?(syncing?'同步中 · ':'')+stored:
  syncing?(board.canSave?'同步中 · 正在保存':'同步中'):'预览')
 const button=board?.canSave?(off?'关闭开机灯光':saved?'开始同步':'设为开机灯光'):'仅同步这一次'
 const state=$('#lightState')
 state.className='status '+(errorText?'warn':syncing||saved?'good':'')
 state.innerHTML='<i></i>'+esc(label)
 $('#syncline').innerHTML=syncing?action('stop','停止同步','secondary','power'):
  !available?action('connect','检测并连接','primary','usb'):action('start',button,'primary','lights')
 $('#syncline button').disabled=connecting||applying||(!syncing&&available&&off&&(!board.canSave||saved))
}
function paint(){
 for(const el of document.querySelectorAll('.meter input'))el.style.setProperty('--progress',((el.value-1)/99*100)+'%')
 const deck=$('.mini-line.lit')
 if(!deck||!light)return
 const dur=1/(.12+light.speed*.008)
 deck.style.setProperty('--led',light.color)
 deck.style.setProperty('--level',light.effect==='off'?0:Math.sqrt(light.brightness/100))
 deck.querySelectorAll('.pixel').forEach((el,i)=>{el.style.animation=light.effect==='breath'||light.effect==='wave'?'pulse '+dur+'s ease-in-out '+(light.effect==='wave'?-dur*(1-i%24/24):0)+'s infinite':'none'})
 const picker=$('.palette')
 if(picker)picker.style.background=colors[light.color]?'':light.color
}
function changed(){
 paint();lightRev++;syncError='';clearTimeout(lightTimer);syncLabels()
 if(!applying)lightTimer=setTimeout(()=>applyLight(false),100)
}
async function applyLight(start){
 if(start&&releaseWarning)return toast(releaseWarning)
 if(start&&$('#experimentStatus'))return toast('请先结束当前实验')
 clearTimeout(lightTimer);lightTimer=null
 if(applying)return
 const rev=lightRev
 const sending=start||syncing
 applying=true
 if(sending)syncLabels()
 try{
  if(sending){
   const state=await request('sync',{value:light,start})
   if(board&&state.saved)board.startup=state.saved
   syncing=state.active;syncError=state.message||'';issue=''
  }else await request('lights',{value:light})
 }catch(e){
  syncError=e.message
  if(sending){syncing=false;board=null;issue=syncError}
 }finally{
  applying=false
  if(view==='device'&&sending)dashboard()
  else syncLabels()
  if(rev!==lightRev)changed()
 }
}
async function stop(){
 if(syncing&&lightTimer)await applyLight(false)
 if(!syncing)return
 lightRev++
 try{
  const s=await request('stop');syncing=s.active;syncError=s.message||''
  if(board&&s.saved)board.startup=s.saved
 }
 catch(e){syncError=issue=e.message;board=null;syncing=false}
 refresh()
}
async function handle(a){
 if(a.startsWith('go-'))return go(a.slice(3))
 if(a.startsWith('client-'))return preview(+a.slice(7))
 if(a.startsWith('card-'))return card(+a.slice(5))
 if(a.startsWith('export-')){
  const c=localCards[+a.slice(7)]
  return copy('我想用「'+c.name+'」做个小项目。请先按 '+c.card_id+' 查找器件卡，等我确认后再操作。')
 }
 if(a.startsWith('fx-')){
  const from=$('.fx [aria-pressed=true]').getBoundingClientRect()
  light.effect=a.slice(3)
  for(const btn of document.querySelectorAll('.fx button'))btn.setAttribute('aria-pressed',btn.dataset.a===a)
  moveSelection(from,$('.fx [aria-pressed=true]'))
  $('.panel fieldset').disabled=light.effect==='off'
  $('[data-k=speed]').disabled=light.effect==='still'
  return changed()
 }
 if(a.startsWith('color-')){
  light.color=a.slice(6);$('input[type=color]').value=light.color
  document.querySelectorAll('[data-a^="color-"]').forEach(el=>el.setAttribute('aria-pressed',el.dataset.a===a))
  return changed()
 }
 switch(a){
 case 'settings':return settings()
 case 'first':return firstLight()
 case 'starter':await copy(starter);modal.close();return toast('已复制')
 case 'retry':return begin(replay)
 case 'guide':if(syncing||applying)return error(Error('请先停止灯光同步'));return begin(true)
 case 'later':phase='home';replay=false;return device()
 case 'start':return applyLight(true)
 case 'stop':return stop()
 case 'close':return modal.close()
 case 'connect':return detect()
 case 'agent':return agent()
 case 'back':if(phase==='agent')return modal.close();return agent()
 case 'snippet':return copy(register.text)
 case 'install':case 'manual':return complete(a==='install')
 }
}
document.addEventListener('click',async e=>{
 const btn=e.target.closest('button[data-a]')
 if(!btn||busy||btn.disabled)return
 busy=true;btn.setAttribute('aria-busy','true')
 try{await handle(btn.dataset.a)}catch(e){error(e)}
 finally{busy=false;btn.removeAttribute('aria-busy')}
})
if(!window.studioViewer)begin().catch(error)
setInterval(()=>{if(!busy&&env&&!$('#presentation')?.open&&!document.hidden&&phase!=='check')poll().catch(error)},1800)
