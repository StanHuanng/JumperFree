;(()=>{
const surface=$('#presentation')
let sheet=null,current=null,dispose=()=>{}
const chip=(label,ic)=>`<span class="meta">${icon(ic,15)}${esc(label)}</span>`
const titles={layout:'点位',pins:'插接指引',plan:'接线预览',confirmed:'连接记录',unknown:'状态待确认'}
const validClip=c=>typeof c==='string'&&/^[AB](?:[1-9]|1[0-9]|2[0-4])$/.test(c)
const dot=c=>`<i class="keydot" style="background:${c}"></i>`
function frame(title,meta,body){
 return `<div class="present-wrap"><div class="present-bar">
 <div><span class="mini-tag">${icon('device',16)}JumperFree Mini</span><h1>${esc(title)}</h1></div>
 <div class="present-meta">${meta}</div>
 <button type="button" class="icon" id="dismissView" aria-label="关闭视图">${icon('close',20)}</button>
 </div>${body}</div>`
}
function boardView(d){
 if(!Object.hasOwn(titles,d.source)||!Array.isArray(d.groups)||d.groups.length>48)throw Error()
 const focus=d.focus, used=new Set(),groups=d.groups.map(g=>{
  if(!/^#[0-9a-f]{6}$/i.test(g.color)||!g.nodes.length||!g.nodes.every(validClip))throw Error()
  g.nodes.forEach(n=>used.add(n))
  return {...g,live:true}
 })
 for(const c of focus)if(!used.has(c))groups.push({nodes:[c],color:'#d76232',label:'',live:false})
 const labels=groups.flatMap(g=>g.nodes)
 const separate=n=>!labels.some(other=>other!==n&&other[0]===n[0]&&Math.abs(+other.slice(1)-Number(n.slice(1)))<2)
 const rows=groups.map(g=>{
  const dim=focus.length&&!g.nodes.some(n=>focus.includes(n))
  const names=g.nodes.map(n=>`<b class="${focus.includes(n)?'selected':''}">${esc(n)}</b>`).join('')
  const subtitle=g.label&&g.label!==g.nodes.join(' ')?g.label:
    g.nodes.length===1?(g.nodes[0][0]==='A'?'远排':'近排')+' · 第 '+Number(g.nodes[0].slice(1))+' 列':''
  return `<li class="${dim?'quiet':''}">${g.live?dot(g.color):'<i class="target-ring"></i>'}<div>
   <div class="clip-names">${names}</div><small>${esc(subtitle)}</small></div></li>`
 }).join('')
 const key=rows?`<div class="list-label">${d.source==='pins'?'引脚位置':d.source==='plan'||d.source==='confirmed'?'信号网络':'关注点位'}</div>
 <ul class="signal-list">${rows}</ul>`:`<div class="row-map"><div class="list-label">USB 朝上</div>
 <div><b>A</b><span>远排</span><small>1 – 24</small></div>
 <div><b>B</b><span>近排</span><small>1 – 24</small></div></div>`
 const meta=d.source==='layout'?chip('48 个点位','device'):d.source==='unknown'?'':chip('会话快照','clock')
 surface.innerHTML=frame(titles[d.source],meta,`<div class="present-board">
 <div class="mini-drawing">${drawing()}</div><aside>${key}</aside></div>`)
 const svg=surface.querySelector('.mini-line')
 const el=(tag,attrs)=>{const node=document.createElementNS('http://www.w3.org/2000/svg',tag)
   for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v)
   return node}
 const pins=new Map([...svg.querySelectorAll('[data-clip]')].map(p=>[p.dataset.clip,p]))
 const overlay=el('g',{class:'wires'});svg.append(overlay)
 groups.forEach((group,i)=>{
  const bright=!focus.length||group.nodes.some(n=>focus.includes(n))
  const g=el('g',{opacity:bright?1:.23})
  overlay.append(g)
  const coords=group.nodes.map(node=>{
   const p=pins.get(node)
   return {p,x:Number(p.getAttribute('cx')),y:Number(p.getAttribute('cy')),node}
  })
  const color=group.color.toLowerCase()==='#ffffff'?'#797870':group.color
  if(coords.length>1){
   const lane=-12-1.53*(i%15)
   // Bring near-row routes through the gap beside each far Clip, never through its LED.
   const paired=coords.length===2&&coords[0].x===coords[1].x
   const xs=coords.map(c=>c.x+(c.node[0]==='B'?1.27:0))
   const path=paired?`M${coords[0].x} 9.936V11.664`:
    `M${Math.min(...xs)} ${lane}H${Math.max(...xs)}`+coords.map((c,j)=>
      `M${xs[j]} ${lane}`+(c.node[0]==='A'?'V-7.2':`V10.94L${c.x} ${c.y}`)).join('')
   g.append(el('path',{d:path,stroke:'#fffdf7','stroke-width':1.25}))
   g.append(el('path',{d:path,stroke:color,'stroke-width':.59,class:d.source==='plan'?'wire proposed':'wire',pathLength:100}))
  }
  coords.forEach(({p,x,y,node})=>{
   if(group.live){p.style.fill=group.color;p.style.stroke='#686961';p.style.filter='drop-shadow(0 0 .6px '+group.color+')'}
   const far=node[0]==='A',top=far?-7.2:13.1
   g.append(el('rect',{x:x-1.22,y:top,width:2.44,height:15.8,rx:.8,fill:group.color,
     'fill-opacity':.13,stroke:color,'stroke-width':.29}))
   g.append(el('circle',{cx:x,cy:y,r:.91,fill:group.live?group.color:'#fbfaf7',stroke:group.live?'#686961':'#d76232','stroke-width':.24}))
   if(bright&&groups.length<=6&&coords.length<=4&&separate(node)){
    const txt=el('text',{x,y:far?-8.6:32.3,'text-anchor':'middle','font-size':2.15,'font-weight':'650',
     fill:'#353630',stroke:'#fcfbf8','stroke-width':.8,'paint-order':'stroke'})
    txt.textContent=node;g.append(txt)
   }
  })
 })
 for(const item of d.placements||[])plotPart(svg,item)
}
function waveView(d){
 const {nodes,channels,samples:n,hz,annotations:notes}=d
 if(!nodes.every(validClip)||!nodes.length||nodes.length>3||n<2||n>2048||!Number.isFinite(hz)||hz<=0||
  !['analog','logic'].includes(d.mode)||channels.length!==nodes.length||channels.some(a=>a.length!==n||!a.every(Number.isFinite))||
  notes.length>8||notes.some(a=>!Number.isInteger(a.start_sample)||a.start_sample<0||!Number.isInteger(a.end_sample)||a.end_sample>=n||a.start_sample>a.end_sample))throw Error()
 const analog=d.mode==='analog', colors=['#c85b2d','#20816e','#596bb8']
 const present=nodes.map((name,i)=>({name,i,values:channels[i],color:colors[i]})).filter(c=>!d.focus.length||d.focus.includes(c.name))
 if(!present.length)throw Error()
 const from=d.window?.start_sample??0,to=d.window?.end_sample??(n-1)
 if(!Number.isInteger(from)||!Number.isInteger(to)||from<0||to>=n||from>=to)throw Error()
 const duration=(to-from)/hz
 const [unit,factor]=duration>=1?['s',1]:duration>=.01?['ms',1e3]:duration>=.00001?['μs',1e6]:['ns',1e9]
 const time=Array.from({length:n},(_,i)=>i*factor/hz)
 const fmt=v=>String(Number(v.toPrecision(7)))
 const at=i=>fmt(time[i])+' '+unit
 const rate=hz>=1e6?fmt(hz/1e6)+' MSa/s':hz>=1e3?fmt(hz/1e3)+' kSa/s':fmt(hz)+' Sa/s'
 const origin=d.source==='saved'?'采集记录 · '+String(d.time).replace('T',' ').slice(0,19):'传入数据'
 const legend=present.map((c,j)=>`<div>${dot(c.color)}<b>${esc(c.name)}</b><span id="value${j}"></span></div>`).join('')
 const marks=notes.map((a,i)=>`<li><i>${i+1}</i><b>${esc(a.label)}</b><small>${esc(at(a.start_sample))}${a.end_sample===a.start_sample?'':' – '+esc(at(a.end_sample))}</small></li>`).join('')
 surface.innerHTML=frame(analog?'模拟波形':'逻辑波形',chip(origin,'clock'),
   `<section class="scope-panel"><div class="scope-key">${legend}<output id="scopeTime"></output></div>
    <div id="plotBox"></div><div class="scope-axis"><span>${esc(rate)}　${n} 点${analog&&d.source==='saved'?'　未校准':''}</span><span>${at(from)} – ${at(to)}</span></div></section>
    ${marks?`<ol class="notes">${marks}</ol>`:''}`)
 const box=$('#plotBox')
 const active=notes.find(a=>a.start_sample>=from&&a.start_sample<=to)?.start_sample??Math.round((to+from)/2)
 function read(i){
  if(!Number.isInteger(i))i=active
  $('#scopeTime').textContent=at(i)
  present.forEach((c,j)=>$('#value'+j).textContent=analog?fmt(c.values[i]/1000)+' V':c.values[i]?'高':'低')
 }
 const offset=i=>2*(present.length-i-1)
 const data=[time,...present.map((c,i)=>c.values.map(v=>analog?v/1000:v+offset(i)))]
 const grid={stroke:'#eeede7',width:1},axis={stroke:'#84847a',grid,ticks:{show:false},font:'12px Inter, sans-serif',gap:10}
 const yAxis={...axis,size:64,values:(u,vs)=>vs.map(v=>fmt(v)+' V')}
 if(!analog){
  const limits=present.flatMap((c,i)=>[offset(i),offset(i)+1]).sort((a,b)=>a-b)
  yAxis.splits=()=>limits
  yAxis.values=(u,vs)=>vs.map(v=>v%2?present[present.length-1-Math.floor(v/2)].name:'0')
 }
 function marksLayer(u){
  const {left,top,width,height}=u.bbox,ctx=u.ctx,px=window.devicePixelRatio||1
  ctx.save();ctx.beginPath();ctx.rect(left,top,width,height);ctx.clip()
  notes.forEach((a,i)=>{
   const l=Math.max(left,u.valToPos(time[a.start_sample],'x',true))
   const r=Math.min(left+width,u.valToPos(time[a.end_sample],'x',true))
   if(l>r)return
   ctx.fillStyle='#dc692319';ctx.fillRect(l,top,Math.max(px*2,r-l),height)
   ctx.fillStyle='#b9552e';ctx.fillRect(Math.min(l,left+width-px),top,px,height)
   const cx=Math.min(left+width-10*px,l+11*px),cy=top+px*(12+21*(i%3))
   ctx.beginPath();ctx.arc(cx,cy,9*px,0,Math.PI*2);ctx.fill()
   ctx.fillStyle='#fff';ctx.font=`bold ${11*px}px sans-serif`;ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillText(i+1,cx,cy)
  });ctx.restore()
 }
 const size=()=>({width:Math.max(240,box.clientWidth),height:Math.max(150,box.clientHeight)})
 const opts={...size(),legend:{show:false},padding:[17,24,0,0],cursor:{y:false,drag:{x:false,y:false},points:{size:7}},
  axes:[{...axis,size:32,values:(u,vs)=>vs.map(v=>fmt(v)+' '+unit)},yAxis],
  scales:{x:{time:false,range:()=>[time[from],time[to]]},y:analog?{}:{range:()=>[-.46,2*present.length-.52]}},
  series:[{},...present.map(c=>({label:c.name,stroke:c.color,width:2,points:{show:false},
   ...(analog?{}:{paths:uPlot.paths.stepped({align:1})})}))],
  hooks:{draw:[marksLayer],setCursor:[u=>read(u.cursor.idx)]}}
 const plot=new uPlot(opts,data,box)
 read(active)
 const observer=new ResizeObserver(()=>{if(box.isConnected)plot.setSize(size())})
 observer.observe(box)
 dispose=()=>{observer.disconnect();plot.destroy()}
}
// The transient form accepts physical facts only from an explicit local click.
// A label is a spelling hint only. Electrical facts and permission start empty.
let review=null
function leaveReview(){
 if(review){
  clearTimeout(review.timer)
  pipe.postMessage('@leave')
  review=null
 }
}
function reviewForm(d){
 const r=d.review
 if(!/^[a-f0-9]{32}$/.test(r.ticket)||!r.nodes.every(validClip))throw Error()
 const card=surface.querySelector('.present-board')
 card.classList.add('reviewing')
 const names={input:'输入',high_z:'高阻',push_pull:'推挽输出',open_drain:'开漏',power:'电源',ground:'回地'}
 const pick=(key,title,choices)=>`<select name="${key}" aria-label="${title}" required><option value="">${title}</option>`+
   Object.entries(choices).map(([id,text])=>`<option value="${id}">${text}</option>`).join('')+'</select>'
 const pins=r.nodes.map(n=>{
  const known=r.known[n]
  const color=d.groups.find(g=>g.nodes.includes(n))?.color
  const clip=`<b>${color?dot(color):''}${esc(n)}</b>`
  if(known)return `<div class="checked-pin">${clip}<span>${esc(known.name)} · ${esc(names[known.role])} · ${esc(known.mv/1000)} V</span></div>`
  return `<div class="review-pin" data-pin="${n}">${clip}
   <input name="pin" value="${esc(r.hints?.[n]||'')}" required maxlength="40" placeholder="实际脚名" aria-label="${n} 脚名">
   ${pick('role','引脚类型',names)}
   ${pick('mv','信号电压',{1800:'1.8 V',2500:'2.5 V',3300:'3.3 V'})}
   ${pick('basis','模式依据',{fixed:'固定功能',held:'程序保持不变'})}
   <label hidden><input type="checkbox" name="pullup">已核实独立上拉和上拉电压</label></div>`
 }).join('')
 const delta=r.changes.map(c=>`<div class="delta"><b>${esc(c.name)}</b>
   ${c.before.length?'<span>原　'+esc(c.before.join(' · '))+'</span>':''}
   <strong>${c.after.length?'接　'+esc(c.after.join(' · ')):'断开'}</strong></div>`).join('')
 const mode=(key,text)=>`<label><input type="checkbox" name="probe" value="${key}" ${r.mode===key?'required':''}>${text}${r.mode===key?' · 本次':''}</label>`
 const panel=card.querySelector('aside')
 const job=r.task
 const repair=job?.action==='repair'
 const address=job?.address?'0x'+Number(job.address).toString(16).toUpperCase():''
 const test=job?.action==='bias'?'100 kΩ 弱下拉与上拉':
            repair?'换路一次 · '+job.name+' · '+address:
            job?.action==='i2c'?'地址应答 · '+address:
            job?.action==='pwm'?'10 kHz · 均值 '+Number(job.target_mv)+' mV':''
 const permit=repair?'器件在位，已排除接触和焊接问题，原主机已隔离。允许短时断开、换路和复测地址与旁路，失败时核实后恢复。':
              job?.action==='i2c'?esc(job.nodes[0])+' SCL · '+esc(job.nodes[1])+' SDA。已核对器件与地址，原主机静默或已隔离。只测地址应答和空闲电压。':
              job?.action==='pwm'?'允许最多 4 段脉冲，按波形均值调整，每段结束释放。':'允许本次弱偏置。'
 surface.querySelector('h1').textContent=test|| (r.mode?'核对测点':'核对插接')
 panel.innerHTML=`<form id="reviewForm">
 <fieldset disabled><h2>${test?'本次诊断':r.mode?'测量范围':'本次连接'}</h2>${delta}${pins}
 ${repair?'<label class="duration">'+esc(r.terminal)+' 器件端独立表读数<input type="number" name="meter" min="3100" max="3450" required> mV</label>':''}
 <div class="probe-perms">${test?'<label><input type="checkbox" required name="probe" value="disturb">'+permit+'整网已静默，无复位、启动或共享脚。</label>':mode('analog','电压与模拟波形')+mode('logic','逻辑波形 · 3.3 V')}</div>
 <label class="duration">${r.remaining==null?'运行时长':'沿用剩余时长'}
 <input type="number" min="1" max="1440" name="minutes" required value="${r.remaining==null?30:Math.max(1,Math.ceil(r.remaining/60))}" ${r.remaining==null?'':'readonly'}> 分钟</label>
 <label class="conditions"><input type="checkbox" name="conditions" required>
 <span>已按图核对位置与方向。每个点位只有一个信号脚，无板外共接。设备已供电、共参考，模式和电压保持不变，可随时断开。</span></label>
 </fieldset>
 <div class="review-foot"><output role="status">等待连接</output>
 <div><button type="button" class="secondary" id="haltReview" disabled>停止</button>
 <button type="button" class="primary" id="submitReview" disabled>确认${test?'本次诊断':r.mode?'测点':'本次连接'}</button></div></div></form>`
 const form=$('#reviewForm'), submit=$('#submitReview'), halt=$('#haltReview')
 const output=form.querySelector('output'), fields=form.querySelector('fieldset')
 const rows=[...form.querySelectorAll('[data-pin]')]
 const codes={VOLTAGE_CONFLICT:'信号电压不一致',PIN_UNKNOWN:'请核实引脚',PULLUP_UNKNOWN:'请核实开漏上拉',
  LOGIC_LEVEL:'逻辑采集仅支持已核实的 3.3 V 信号',POWER_FORBIDDEN:'无法连接电源或回地',
  OUTPUT_CONFLICT:'输出可能互相驱动',REVIEW_STALE:'核对已失效',CLOSED:'核对已结束',
  UNKNOWN:'未收到停止回执，请勿移动器件',STOPPED:'已停止',RESOURCE_CONFLICT:'可用测量通道不足'}
 const send=value=>pipe.postMessage('@decision:'+r.ticket+':'+JSON.stringify(value))
 const update=code=>{
  if(code==='READY'){fields.disabled=halt.disabled=submit.disabled=false;output.textContent='';return}
  if(code==='ACCEPTED'){
   clearTimeout(review.timer)
   if(!r.mode)review.timer=setTimeout(()=>update('REVIEW_STALE'),repair?15000:300000)
   fields.disabled=submit.disabled=true
   output.textContent=r.mode?'已确认测点':'已确认，等待 Agent 执行'
   return
  }
  if(code==='CLOSED'&&['已停止',codes.UNKNOWN].includes(output.textContent))return
  const done=['REVIEW_STALE','CLOSED','STOPPED','UNKNOWN'].includes(code)
  if(done){clearTimeout(review.timer);halt.disabled=code!=='REVIEW_STALE'}
  fields.disabled=submit.disabled=done
  output.textContent=codes[code]||'无法确认，请检查引脚与条件'
 }
 review={key:r.ticket,update}
 review.timer=setTimeout(()=>update('REVIEW_STALE'),Math.max(0,r.expires_in??300)*1000)
 form.onsubmit=e=>e.preventDefault()
 for(const row of rows){
  const role=row.querySelector('[name=role]')
  role.onchange=()=>{
   const show=role.value==='open_drain'
   row.querySelector('label').hidden=!show
   const check=row.querySelector('[name=pullup]')
   check.required=show
   check.checked=false
  }
 }
 halt.onclick=e=>{
  if(!e.isTrusted||review?.key!==r.ticket)return
  fields.disabled=halt.disabled=submit.disabled=true
  output.textContent='正在停止'
  send({stop:true})
 }
 submit.onclick=e=>{
  if(!e.isTrusted||review?.key!==r.ticket||!form.reportValidity())return
  const pins={}
  for(const row of rows){
   const val=k=>row.querySelector('[name='+k+']').value
   pins[row.dataset.pin]={name:val('pin'),role:val('role'),mv:Number(val('mv')),basis:val('basis'),
     pullup:row.querySelector('[name=pullup]').checked}
  }
  const modes=[...form.querySelectorAll('[name=probe]:checked')].map(el=>el.value)
  submit.disabled=true
  output.textContent='正在核对'
  send({pins,modes,minutes:Number(form.elements.minutes.value),conditions:form.elements.conditions.checked,
        ...(repair?{independent_mv:Number(form.elements.meter.value)}:{})})
 }
 pipe.postMessage('@review:'+r.ticket)
}
function clear(){
 leaveReview()
 dispose();dispose=()=>{};current=null
 surface.close();surface.replaceChildren()
}
function dismiss(){clear();pipe?.postMessage('@dismiss')}
surface.addEventListener('cancel',e=>{e.preventDefault();if(sheet)sheet.cancel();else dismiss()})
function receive({data:line}){
 if(typeof line!=='string')return
 if(line.startsWith('parts:')){
  const [,key,code]=line.split(':')
  sheet?.receive(key,code)
  return
 }
 if(line.startsWith('review:')){
  const [,key,code]=line.split(':')
  if(review?.key===key)review.update(code)
  return
 }
 if(line==='main'){
  if(sheet?.busy())return
  if(current)clear()
  if(window.studioViewer){window.studioViewer=false;begin().catch(error)}
  return
 }
 const m=/^display:(\d+):(.+)$/.exec(line)
 if(!m)return
 const reply=value=>pipe.postMessage('@display:'+m[1]+':'+value)
 try{
  const msg=JSON.parse(m[2]),{op,owner,seq,view_id:id,data:d}=msg
  if(!['show','update','close'].includes(op)||!Number.isSafeInteger(seq)||
     !/^[0-9a-f]{32}$/.test(id)||!/^[0-9a-f]{32}$/.test(owner))return reply('error')
  if(op!=='show'&&(!current||current.owner!==owner||current.id!==id||seq<=current.seq))return reply('stale')
  if(sheet?.busy()&&op!=='close'||review&&d?.kind==='parts')return reply('busy')
  if(op==='close'){clear();return reply('closed')}
  if(!['wave','board','parts'].includes(d.kind)||!Array.isArray(d.focus)||!d.focus.every(validClip))return reply('error')
  leaveReview()
  dispose();dispose=()=>{}
  if(!surface.open)surface.showModal()
  if(d.kind==='parts'){
   if(d.review||op!=='show'||!/^[0-9a-f]{32}$/.test(d.channel))throw Error()
   sheet=partsSheet(surface,d,dismiss)
   dispose=()=>{sheet.dispose();sheet=null}
  }else{
   if(d.kind==='wave')waveView(d);else boardView(d)
   if(d.review)reviewForm(d)
   $('#dismissView').onclick=dismiss
  }
  current={owner,id,seq}
  // A minimized WebView can suspend rAF. Layout is available after this task.
  setTimeout(()=>reply(current?.id===id?(op==='show'?'show':'updated'):'stale'),30)
 }catch(e){clear();reply('error');pipe.postMessage('@dismiss')}
}
pipe?.addEventListener('message',receive)
pipe?.postMessage('@ready')
})()
