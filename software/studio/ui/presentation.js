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
 if(d.source==='unknown'&&d.railConflict){
  surface.innerHTML=frame('供电位置不符','',
   '<div class="rail-stop"><h2>先断开所有外部电源</h2><p>确认断电后，核对小板朝向和屏幕共用的插孔。</p><strong>← J3　　Type-C →</strong></div>')
  return
 }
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
 const meta=d.source==='layout'?chip('48 个点位','device'):d.source==='unknown'?'':d.source==='pins'?chip('插接灯 · '+d.groups.length,'device'):chip('会话快照','clock')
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
   if(d.review?.fixture&&coords.length===2&&Math.abs(coords[0].x-coords[1].x)>9){
    const tag=el('g',{class:'wire-tag',stroke:'none',transform:'translate('+x+' '+(far?-4:26)+')'})
    const text=el('text',{'text-anchor':'middle',y:1.13,'font-size':3.2,'font-weight':'600',fill:'#fff'})
    text.textContent=node
    tag.append(el('rect',{x:-4.3,y:-2.3,width:8.6,height:4.6,rx:1.5,fill:'#353630'}),text)
    overlay.append(tag)
    tag.dataset.wireIndex=i
   }
   if(!d.devices&&bright&&groups.length<=6&&coords.length<=4&&separate(node)){
    const txt=el('text',{x,y:far?-8.6:32.3,'text-anchor':'middle','font-size':2.15,'font-weight':'650',
     fill:'#353630',stroke:'#fcfbf8','stroke-width':.8,'paint-order':'stroke'})
    txt.textContent=node;g.append(txt)
   }
  })
 })
 if(d.devices?.length)deviceMap(d,svg,el,pins,groups)
 else for(const item of d.placements||[])plotPart(svg,item)
}
function deviceMap(d,svg,el,pins,groups){
 const panel=surface.querySelector('.present-board')
 panel.classList.add('grouped')
 const list=panel.querySelector('aside')
 const colors=new Map(groups.filter(g=>g.live).flatMap(g=>g.nodes.map(n=>[n,g.color])))
 const x=n=>+pins.get(n).getAttribute('cx'),column=n=>+n.slice(1)
 const parts=d.devices,lines=[],buttons=[],tabs=[]
 const sharedNodes=[...new Set(parts.flatMap(it=>it.rows.flat().filter(p=>p.owners?.length>1).map(p=>p.node)))]
 const kit=parts.length===2&&parts.some(it=>it.name==='C532'&&it.ends?.join()==='J3,Type-C')&&parts.some(it=>it.name==='OLED')
 const friendly=it=>kit?(it.name==='C532'?'小板':'屏幕'):it.name
 const names=new Map(parts.map(it=>[it.id,parts.some(p=>p!==it&&p.name===it.name)?it.name+' · '+it.id:friendly(it)]))
 if(kit){
  const hint=document.createElement('div')
  hint.className='map-hint'
  hint.innerHTML=icon('usb',17)+'小板的 USB 口朝右 '+icon('arrow',15)
  panel.querySelector('.mini-drawing').append(hint)
  if(d.review&&sharedNodes.length){
   const shared=document.createElement('div')
   shared.className='map-hint map-common'
   shared.textContent=sharedNodes.join('、')+' 各插两根针'
   panel.querySelector('.mini-drawing').append(shared)
  }
 }
 const select=(i,scroll=false)=>{
  lines.forEach((g,j)=>{
   g.classList.toggle('chosen',i===j)
   buttons[j].setAttribute('aria-pressed',String(i===j))
   if(tabs[j])tabs[j].setAttribute('aria-pressed',String(i===j))
  })
  if(tabs.length)list.scrollTop=0
  else if(scroll&&buttons[i].isConnected)buttons[i].scrollIntoView({block:'nearest'})
 }
 list.innerHTML=''
 if(parts.some(it=>!it.outline))list.innerHTML='<div class="list-label">插位范围示意</div>'
 if(parts.length===2&&parts.some(it=>it.rows[0].length>12)){
  list.classList.add('long-guide')
  const nav=document.createElement('div')
  nav.className='guide-nav'
  parts.forEach((it,i)=>{
   const b=document.createElement('button')
   b.type='button';b.innerHTML=(kit?icon(it.name==='C532'?'device':'monitor',18):'')+esc(names.get(it.id));b.onclick=()=>select(i,true)
   tabs.push(b);nav.append(b)
  })
  list.append(nav)
 }
 if(sharedNodes.length){
  const note=document.createElement('p')
  note.className='shared-nodes'
  note.textContent=kit?sharedNodes.join('、')+' 两件共用，各插一孔':'共用插位　'+sharedNodes.join(' · ')
  list.append(note)
 }
 // Keep names in separate lanes above and below the holes. Place all LED rings on top.
 const overlay=svg.querySelector('.wires'),lanes=[[],[]]
 parts.forEach((it,i)=>{
  const all=it.rows.flat(),used=all.filter(p=>p.label!=null),first=used.find(p=>p.node===it.first)
  const xs=used.map(p=>x(p.node)),far=used.some(p=>p.node.startsWith('A')),near=used.some(p=>p.node.startsWith('B'))
  let left=Math.min(...xs)-1.16,right=Math.max(...xs)+1.16,top=far?-7.55:12.98,bottom=near?29.1:8.65
  const fy=first.hole?Number(svg.querySelector('[data-hole="'+first.node+'-'+first.hole+'"]').dataset.y):
    first.node[0]==='A'?-5.71:27.31
  if(it.outline){
   left=x(it.first)+it.outline.left_mm;right=left+it.outline.width_mm
   top=fy+it.outline.top_mm;bottom=top+it.outline.height_mm
  }
  const g=el('g',{class:'part-boundary',role:'button',tabindex:'0','aria-label':names.get(it.id)})
  lines.push(g);svg.insertBefore(g,overlay)
  const corners=[left,right].flatMap(cx=>[top,bottom].map(cy=>
    'M'+(cx+(cx===left?1:-1))+' '+cy+'H'+cx+'v'+(cy===top?1:-1))).join('')
  g.append(el('rect',{x:left,y:top,width:right-left,height:bottom-top,rx:.7}),
    el('path',{d:corners,'stroke-width':.57}),el('circle',{cx:x(it.first),cy:fy,r:.83,fill:'currentColor'}))
  const mid=(left+right)/2,slots=lanes[+!far]
  let level=0
  while(slots[level]?.some(v=>Math.abs(mid-v)<19))level++
  ;(slots[level]??=[]).push(mid)
  const ty=far?-11-level*4.4:33+level*4.4
  const text=el('text',{x:mid,y:ty,'text-anchor':'middle'})
  const title=names.get(it.id)
  text.textContent=(title.length>8?title.slice(0,7)+'…':title)+(/USB/i.test(it.orientation)?' '+it.orientation:'')
  g.append(text)
  if(text.getComputedTextLength()>18){text.setAttribute('textLength','18');text.setAttribute('lengthAdjust','spacingAndGlyphs')}
  if(it.ends?.length===2){
   it.ends.forEach((name,j)=>{
    const tag=el('text',{class:'connector-end',x:j?right:left,y:ty-5,'text-anchor':j?'end':'start'})
    tag.textContent=kit&&d.review?(j?'USB →':''):j?name+' →':'← '+name
    g.append(tag)
   })
  }
  g.onclick=()=>select(i,true)
  g.onkeydown=e=>{if(['Enter',' '].includes(e.key)){e.preventDefault();select(i,true)}}
  const cols=[...new Set(all.map(p=>column(p.node)))].sort((a,b)=>a-b)
  if(column(it.rows[0][0].node)>column(it.rows[0].at(-1).node))cols.reverse()
  const cell=p=>{
   if(!p||p.label==null)return '<span class="spare">—</span>'
   const shared=(p.owners||[]).filter(k=>k!==it.id)
   const color=colors.get(p.node)?.toLowerCase()
   return '<span>'+(color?dot(color):'<i class="keydot unlit"></i>')+
    '<b>'+esc(p.node)+'</b>'+esc(p.label)+(color?'<small class="lamp-text">'+esc(lampNames[color]||color)+'灯</small>':'')+
    (shared.length?'<small>共用 · '+esc(shared.map(k=>names.get(k)).join(' / '))+'</small>':'')+'</span>'
  }
  const button=document.createElement('button')
  button.type='button';button.className='part-group'
  button.innerHTML='<strong>'+esc(title)+'</strong><small>'+esc(it.orientation)+'　第一针 '+esc(it.first)+'</small>'+
    cols.map(c=>'<span class="part-column">'+it.rows.map(row=>cell(row.find(p=>column(p.node)===c))).join('')+'</span>').join('')
  if(it.access?.native_usb_required)button.querySelector('small').insertAdjacentHTML('afterend',
   '<small>EN / GPIO0 未引出 · 下载和复位需原生 USB</small><small>串口 —　进入下载 —　自动复位 —　写入校验 —</small>')
  button.onclick=()=>select(i)
  if(kit&&tabs.length&&d.source==='pins'){
   const placement=document.createElement('section')
   placement.className='placement'
   const span=row=>{
    const occupied=row.filter(p=>p.label!=null).sort((a,b)=>column(a.node)-column(b.node))
    if(!occupied.length)return ''
    const [start]=occupied,end=occupied.at(-1)
    return '<div class="place-span"><small>'+(start.node[0]==='A'?'远排':'近排')+'</small><b>'+esc(start.node)+'</b>'+
     (start===end?'':'<i></i><b>'+esc(end.node)+'</b>')+'</div>'
   }
   const position=far&&near?'小板横跨两排':title+'插在'+(near?'靠近你':'远离你')+'的一排'
   placement.innerHTML='<h2>'+esc(position)+'</h2>'+it.rows.map(span).join('')+
    '<p>'+icon('locate',16)+'第一针 '+esc(first.label)+' 对准 '+esc(first.node)+'</p>'
   if(it.name==='C532'){
    const detail=document.createElement('details')
    detail.className='wire-details'
    detail.innerHTML='<summary>'+icon('details',16)+'查看全部针脚'+icon('down',15)+'</summary>'
    detail.append(button);placement.append(detail)
   }else placement.append(button)
   list.append(placement)
  }else list.append(button)
  buttons.push(button)
 })
 if(d.source==='pins')for(const node of sharedNodes){
  const p=pins.get(node)
  overlay.append(el('circle',{cx:p.getAttribute('cx'),cy:p.getAttribute('cy'),r:1.18,stroke:'#413e39',fill:'none','stroke-width':.23}))
 }
 const bounds=svg.getBBox()
 svg.setAttribute('viewBox',[bounds.x-2,bounds.y-2,bounds.width+4,bounds.height+4].join(' '))
 select(Math.max(0,parts.findIndex(it=>it.rows.flat().some(p=>d.focus.includes(p.node)))))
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
 const label=d.source==='saved'?(d.origin==='current'?'本次采集':'本地存档'):
  d.origin==='archive'?'外部存档':d.origin==='example'?'示例':'助手提供'
 const origin=label+(d.time?' · '+String(d.time).replace('T',' ').slice(0,19):'')
 const ranges=present.map(c=>{
  const a=c.values.slice(from,to+1)
  return Math.max(...a)-Math.min(...a)
 })
 const quiet=analog&&ranges.every(span=>span<50)
 const fluctuation=quiet?'<div class="wave-range">波动 '+present.map((c,i)=>esc(c.name)+' '+Number(ranges[i].toFixed(2))+' mV').join(' · ')+'　不能判定是否通信</div>':''
 const legend=present.map((c,j)=>`<div>${dot(c.color)}<b>${esc(c.name)}</b><span id="value${j}"></span></div>`).join('')
 const marks=notes.map((a,i)=>`<li><i>${i+1}</i><b>${esc(a.label)}</b><small>${esc(at(a.start_sample))}${a.end_sample===a.start_sample?'':' – '+esc(at(a.end_sample))}</small></li>`).join('')
 surface.innerHTML=frame(analog?'电压变化':'信号的高低变化',chip(origin,'clock'),
   `<section class="scope-panel"><div class="scope-key">${legend}<span class="time-point">${icon('clock',17)}<output id="scopeTime"></output></span></div>
    ${fluctuation}
    <div id="plotBox"></div><div class="scope-axis"><span>采样 ${esc(rate)}　${n} 点${analog&&d.source==='saved'?'　未校准':''}</span><span>${at(from)} – ${at(to)}</span></div></section>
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
 const size=()=>({width:Math.max(180,box.clientWidth),height:Math.max(86,box.clientHeight)})
 const opts={...size(),legend:{show:false},padding:[17,24,0,0],cursor:{y:false,drag:{x:false,y:false},points:{size:7}},
  axes:[{...axis,size:32,space:68,values:(u,vs)=>vs.map(v=>fmt(v)+' '+unit)},yAxis],
  scales:{x:{time:false,range:()=>[time[from],time[to]]},y:analog?(quiet?{
   range:(u,min,max)=>max-min<.1?[(min+max)/2-.05,(min+max)/2+.05]:[min-.025,max+.025]
  }:{}):{range:()=>[-.46,2*present.length-.52]}},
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
let review=null,experiment=null
function endProgress(completed=false){
 if(!experiment)return
 const external=experiment.external
 clearTimeout(experiment.timer)
 experiment?.bar.remove()
 if(experiment)pipe.postMessage('@leave')
 experiment=null
 setSessionStatus(completed?'已结束 · Mini 已断线':'')
 if(completed){
  const text=external?'Mini 已断线 · 小板仍可能由下载器供电':'测量已结束 · Mini 输出已关'
  const meta=surface.open&&surface.querySelector('.present-meta')
  if(meta){
   meta.innerHTML='<span tabindex="-1" role="status" class="wave-ended">'+esc(text)+'</span>'
   meta.firstChild.focus({preventScroll:true})
  }else toast(text)
 }
 if(completed&&window.studioViewer&&!surface.open)pipe.postMessage('@finished')
}
const warningText={
 LOCKED_OFF:['设备锁定，不能继续','Mini 输出已关，外部供电可能仍在'],
 LOCKED:['设备锁定，不能继续','请勿移动器件，先核实输出'],
 OFF_UNVERIFIED:['交还待核实','Mini 输出已关，请勿继续操作'],
 UNKNOWN:['关断待核实','请勿移动器件，先核实输出']
}
function warnRelease(code){
 const [title,message]=warningText[code]
 if(experiment?.warning&&code==='UNKNOWN')return
 clearToast()
 releaseWarning=title
 if(experiment){
  experiment.warning=code
  progress(window.studioViewer?title+' · '+message:message,true)
 }
 if(phase==='home'&&view==='device')dashboard()
 if(surface.open&&surface.querySelector('.rail-stop')&&!surface.querySelector('#reviewForm')){
  if(surface.querySelector('h1').textContent!=='供电位置不符')surface.querySelector('h1').textContent=title
 }
}
function progress(message,terminal=false){
 if(!experiment||(!terminal&&(experiment.stopping||experiment.uncertain)))return
 const bar=experiment.bar
 clearTimeout(experiment.timer)
 if(!terminal&&['已接通 · 等待采集','正在采集','已确认 · 等待助手操作'].includes(message)){
  const active=experiment
  experiment.timer=setTimeout(()=>{
   if(experiment!==active||active.stopping||active.uncertain)return
   progress('仍在等待助手 · 请勿拔下器件，可随时停止')
  },message==='正在采集'?5000:12000)
 }
 if(terminal)experiment.stopping=true
 bar.classList.toggle('paused',terminal)
 bar.querySelector('span').textContent=message
 bar.querySelector('button').disabled=terminal
}
function dockProgress(){
 if(!experiment||surface.open)return
 const parent=modal.open?modal:document.body
 if(experiment.bar.parentElement!==parent)parent.append(experiment.bar)
}
new MutationObserver(dockProgress).observe(modal,{childList:true,attributeFilter:['open']})
function accepted(r){
 if(!review?.sent||review.stopping||review.expired||review.key!==r.ticket)return
 clearToast()
 clearTimeout(review.timer)
 const committed=review.committed
 review=null
 dispose();dispose=()=>{}
 surface.close();surface.replaceChildren()
 const bar=document.createElement('div')
 experiment={key:r.ticket,owner:current.owner,seq:current.seq,bar,external:r.fixture?.power==='external_3v3'}
 bar.id='experimentStatus'
 bar.tabIndex=-1
 bar.innerHTML='<i aria-hidden="true"></i><span role="status"></span><button type="button" id="experimentStop">停止</button>'
 dockProgress()
 setSessionStatus('助手正在使用 Mini')
 progress(committed?'已接通 · 等待采集':r.mode?'测点已确认':'已确认 · 等待助手操作')
 bar.querySelector('button').onclick=e=>{
  if(!e.isTrusted||experiment?.key!==r.ticket||experiment.stopping)return
  progress('已收到停止 · 等待关断',true)
  pipe.postMessage('@decision:'+r.ticket+':{"stop":true}')
 }
 pipe.postMessage('@accepted:'+r.ticket)
 // Keyboard focus belongs on the status, never an action in the restored page.
 bar.focus({preventScroll:true})
}
function leaveReview(){
 if(review){
  clearTimeout(review.timer)
  pipe.postMessage('@leave')
  review=null
 }
}
const lampNames={'#ff0000':'红','#00ff00':'绿','#0000ff':'蓝','#ffa000':'琥珀','#00ffff':'青',
 '#ff00ff':'品红','#ffff00':'黄','#ffffff':'白','#8000ff':'紫','#0080ff':'天蓝','#ff4080':'粉',
 '#80ff00':'黄绿','#ff4000':'橙','#00ff80':'薄荷','#6060ff':'蓝紫'}
function fixtureReview(card,r,groups){
 const {pins,readings:sample,address,rails,rates=[64000,160000,320000]}=r.fixture
 const panel=card.querySelector('aside')
 card.classList.add('pair-review')
 surface.querySelector('h1').textContent='小板和屏幕'
 surface.querySelector('.present-meta').replaceChildren()
 const missing=[]
 if(rails?.missing.length){
  const measured=['GND','3V3'].map(rail=>{
   const nodes=rails.missing.filter(n=>rails.expected[n]===rail)
   return nodes.length?nodes.join('/')+(rail==='GND'?' 接地':' 约 3.3 V'):''
  }).filter(Boolean)
  missing.push(['仪表未核实插孔电压',measured.join(' · ')])
 }
 if(!sample)missing.push(['检查小板程序','程序匹配，四脚高阻无上下拉，I²C1 关闭'])
 const supply=[]
 if(!sample?.external_3v3)supply.push('外供 3.3 V')
 if(!sample?.common_reference)supply.push('共地')
 if(!sample?.pullups_3v3)supply.push('两路独立 3.3 V 上拉')
 if(supply.length)missing.push(['仪表未核实供电和接线',supply.join(' · ')])
 const links=r.changes.map(({after})=>{
  const micro=after.find(n=>pins[n].name.startsWith('PB')),oled=after.find(n=>n!==micro)
  const index=groups.findIndex(g=>g.nodes.length===2&&after.every(n=>g.nodes.includes(n)))
  const color=groups[index]?.color.toLowerCase()
  return {micro,oled,index,color}
 })
 const lines=links.map(({micro,oled,index,color})=>
  '<div class="wire-row" tabindex="0" data-wire="'+index+'"><b>'+esc(micro)+'</b>'+
  '<span class="wire-bridge" style="--lamp:'+(color||'#898980')+'"><i></i>'+
  '<small>'+(color?esc(lampNames[color]||color)+'灯':'待核实')+'</small><i></i></span>'+
  '<b>'+esc(oled)+'</b></div>').join('')
 const wiring=links.map(({micro,oled})=>esc(micro)+' '+esc(pins[micro].name)+' ↔ '+esc(oled)+' '+esc(pins[oled].name)).join('　')
 const voltages=Object.entries(rails?.observed_mv||{}).map(([n,v])=>esc(n)+' '+esc(v)+' mV').join(' · ')
 const ends=performance.now()+r.expires_in*1000
 const duration=()=>{const left=Math.max(0,Math.ceil((ends-performance.now())/1000))
  return '剩余 '+Math.floor(left/60)+':'+String(left%60).padStart(2,'0')}
 const program=Object.entries(sample?.gpio||{}).map(([n,p])=>esc(n)+' '+esc(p.name)).join(' · ')
 const common=Object.keys(rails?.expected||{}).filter(n=>n.startsWith('B')).join('、')
 const extra=address==null?'':'<p class="address-action">另发一次请求，检查屏幕是否回应（0x'+Number(address).toString(16).toUpperCase()+'）</p>'
 const detail='<details class="wire-details"><summary>'+icon('details',16)+'查看检测详情'+icon('down',15)+'</summary>'+
  '<p>'+wiring+'</p><p>测电压，采集 '+rates.map(v=>v/1000).join(' / ')+' kSa/s 波形，每路 256 点</p>'+
  '<p>'+esc(r.fixture.orientation||'')+' · 共用 '+esc(common)+' · 屏幕接触待验证</p>'+
  (sample?'<p>程序匹配 · I²C1 已关闭 · 四脚高阻无上下拉</p><p>'+program+'</p>':'')+
  (voltages?'<p>'+voltages+'</p>':'')+
  '<p>PB6 / PB7 高阻 · SCL / SDA 开漏 · 3.3 V</p></details>'
 const pending=missing.length>0
 const todo=pending?'<div class="verify-list" hidden><h2><button type="button" id="returnReview" aria-label="返回插孔对照">'+icon('prev',17)+'</button>请先核实这 '+missing.length+' 项</h2>'+
  missing.map(([name,value])=>'<div><strong>'+name+'</strong><p>'+esc(value)+'</p></div>').join('')+
  '<details class="wire-details verify-help"><summary>'+icon('help',16)+'怎么核实？'+icon('down',15)+'</summary>'+
   '<p>先看 USB 方向和屏幕的四个插孔，和左图对照。不要拔插。</p>'+
   '<p>请用独立仪表核对电压和供电来源。两块板的 GND 要连通，两条信号线各需一个电阻接到 3.3 V。</p>'+
   '<p>只看灯或电压无法全部确认。没有把握就取消，请助手协助。</p></details>'+
  '<label class="conditions"><input type="checkbox" required name="missing">我已逐项核实，结果相符</label></div>':''
 const submitText='已插好，允许连接'
 panel.innerHTML='<form id="reviewForm"><fieldset disabled><div class="wire-overview">'+
  '<h2>和图里插得一样吗？</h2><p>助手将自动接线，检查信号。</p>'+
  '<div class="wire-map"><div class="wire-head"><span>'+icon('device',18)+'小板</span><span>'+icon('monitor',18)+'屏幕</span></div>'+lines+'</div>'+
  detail+'</div>'+todo+'</fieldset><div class="review-foot">'+extra+
  '<section class="pair-meta">'+chip('外部供电 3.3 V','supply')+chip(duration(),'clock')+'</section>'+
  (pending?'<p class="unverified">'+icon('warning',18)+'<span>有 '+missing.length+' 项待核实，不确定就先取消。</span></p>':'')+
  '<p class="pair-check">请确认两组空闲、无其他接线。检查时勿插拔。</p>'+
  '<output role="status">等待连接</output><div><button type="button" class="secondary" id="haltReview" disabled>取消</button>'+
  '<button type="button" class="primary" id="submitReview" disabled>'+(pending?'查看缺项':submitText)+'</button></div></div></form>'
 const wires=[...card.querySelectorAll('.wires>g:not(.wire-tag)')]
 const tags=card.querySelectorAll('.wire-tag')
 tags.forEach(g=>g.parentElement.append(g))
 for(const row of panel.querySelectorAll('[data-wire]')){
  const focus=on=>{
   wires.forEach((g,i)=>g.classList.toggle('wire-muted',on&&+row.dataset.wire>=0&&i!==+row.dataset.wire))
   tags.forEach(g=>g.classList.toggle('lit-tag',on&&g.dataset.wireIndex===row.dataset.wire))
  }
  row.onmouseenter=row.onfocus=()=>focus(true)
  row.onmouseleave=row.onblur=()=>focus(false)
 }
 const form=$('#reviewForm'),submit=$('#submitReview'),halt=$('#haltReview'),output=form.querySelector('output')
 const fields=form.querySelector('fieldset'),check=form.querySelector('[name=missing]')
 const verify=form.querySelector('.verify-list'),back=form.querySelector('#returnReview')
 const canReview=()=>review?.key===r.ticket&&!review.expired&&!review.sent&&!review.stopping&&!fields.disabled
 if(check){
  const help=verify.querySelector('details')
  help.ontoggle=()=>{
   if(help.open){
    fields.scrollTop=0
    check.checked=false
    submit.disabled=true
    form.querySelector('.unverified').hidden=false
   }
  }
  check.onchange=()=>{
   submit.disabled=!check.checked||!canReview()
   form.querySelector('.unverified').hidden=check.checked
  }
  back.onclick=()=>{
   if(!canReview())return
   check.checked=false
   form.querySelector('.unverified').hidden=false
   verify.hidden=true
   form.querySelector('.wire-overview').hidden=false
   submit.textContent='查看缺项'
   submit.disabled=false
   fields.scrollTop=0
   verify.querySelector('details').open=false
   submit.focus({preventScroll:true})
  }
 }
 const update=code=>{
  if(review?.key!==r.ticket||review.terminal)return
  if(code==='ACCEPTED')return accepted(r)
  if(code==='READY'&&(review.sent||review.stopping||review.expired))return
  if(code==='REVIEW_STALE'&&!review.stopping&&!review.sent){
   if(window.studioAudit)pipe.postMessage('@audit:expired')
   review.expired=review.terminal=review.timedOut=true
   clearTimeout(review.timer)
   pipe.postMessage('@leave')
   form.innerHTML='<section class="review-expired"><h2 role="status" tabindex="-1">已过期，未接线</h2>'+
    '<p>如需继续，请让助手重新核对这次接线。</p>'+
    '<button type="button" class="primary">复制核对请求</button></section>'
   form.querySelector('button').onclick=async e=>{
    if(!e.isTrusted)return
    try{await copy('请重新核对小板和屏幕的插接，发起新的确认。');e.target.textContent='已复制，发给助手'}catch{e.target.textContent='请在对话中要求重新核对'}
   }
   form.querySelector('h2').focus({preventScroll:true})
   return
  }
  const ready=code==='READY'
  if(!ready)review.expired=true
  fields.disabled=!ready
  submit.disabled=!ready||!!(check&&!verify.hidden&&!check.checked)
  halt.disabled=['CLOSED','STOPPED','UNKNOWN'].includes(code)
  if(halt.disabled){review.terminal=true;clearTimeout(review.timer)}
  output.textContent=({READY:'',STOPPED:review.sent?'已停止':'已取消',UNKNOWN:'尚未核实是否已断开，请勿移动器件',
   RAIL_CONFLICT:'供电位置不符，先断开外部电源，核对方向和共用插孔',
   CLOSED:'连接已断开，请核实状态',REVIEW_STALE:'确认已过期，请重新核对'})[code]??'条件已变，请停止并重新核对'
 }
 review={key:r.ticket,update}
 const tick=()=>{
  if(review?.key!==r.ticket||review.terminal||review.expired)return
  panel.querySelector('.pair-meta .meta:last-child').lastChild.textContent=duration()
  const left=ends-performance.now()
  if(left<=0){
   if(review.sent||review.stopping){output.textContent='等待回执 · 请勿拔插';return}
   return update('REVIEW_STALE')
  }
  review.timer=setTimeout(tick,Math.min(1000,left))
 }
 tick()
 const send=value=>pipe.postMessage('@decision:'+r.ticket+':'+JSON.stringify(value))
 form.onsubmit=e=>e.preventDefault()
 halt.onclick=e=>{
  if(!e.isTrusted||review?.key!==r.ticket||review.stopping)return
  review.stopping=true
  fields.disabled=submit.disabled=halt.disabled=true
  output.textContent=review.sent?'正在停止':'正在取消'
  send({stop:true})
 }
 submit.onclick=e=>{
  if(!e.isTrusted||!canReview())return
  if(check&&verify.hidden){
   verify.hidden=false
   form.querySelector('.wire-overview').hidden=true
   fields.scrollTop=0
   submit.textContent=submitText
   submit.disabled=true
   back.focus({preventScroll:true})
   return
  }
  if((check&&(!check.checked||verify.querySelector('details').open))||!form.reportValidity())return
  review.sent=true
  fields.disabled=submit.disabled=true
  halt.textContent='停止'
  output.textContent='正在核对'
  send({conditions:true,confirm_fixture:true,minutes:5,...(check?{verified_missing:check.checked}:{})})
 }
}
function reviewForm(d){
 const r=d.review
 if(!/^[a-f0-9]{32}$/.test(r.ticket)||!r.nodes.every(validClip))throw Error()
 const card=surface.querySelector('.present-board')
 card.classList.add('reviewing')
 if(r.fixture){
  fixtureReview(card,r,d.groups)
  if(!review.timedOut)pipe.postMessage('@review:'+r.ticket)
  return
 }
 const names={input:'只接收信号',high_z:'不输出（高阻）',push_pull:'推挽输出',open_drain:'开漏输出',power:'电源',ground:'接地'}
 const pick=(key,title,choices)=>`<select name="${key}" aria-label="${title}" required><option value="">${title}</option>`+
   Object.entries(choices).map(([id,text])=>`<option value="${id}">${text}</option>`).join('')+'</select>'
 const pins=r.nodes.map(n=>{
  const known=r.known[n]
  const color=d.groups.find(g=>g.nodes.includes(n))?.color
  const clip=`<b>${color?dot(color):''}${esc(n)}</b>`
  if(known)return `<div class="checked-pin">${clip}<span>${esc(known.name)} · ${esc(names[known.role])} · ${esc(known.mv/1000)} V</span></div>`
  return `<div class="review-pin" data-pin="${n}">${clip}
   <div class="review-name">
    <select name="pin" required aria-label="${n} 脚名">
     ${r.hints?.[n]?'':'<option value="">针脚旁的字</option>'}
     ${[...new Set([r.hints?.[n],'SCL','SDA','TX','RX','CLK','MOSI','MISO','CS','IN','OUT'].filter(Boolean))]
       .map(text=>`<option value="${esc(text)}">${esc(text)}</option>`).join('')}
     <option data-custom value="">自定义</option>
    </select>
    <input hidden disabled name="custom" maxlength="40" placeholder="实际脚名" aria-label="${n} 自定义脚名">
   </div>
   ${pick('role','引脚类型',names)}
   ${pick('mv','信号电压',{1800:'1.8 V',2500:'2.5 V',3300:'3.3 V'})}
   ${pick('basis','功能如何确定',{fixed:'针脚功能固定',held:'程序固定了功能'})}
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
 const test=job?.action==='bias'?'检查针脚反应 · 100 kΩ 弱下拉与上拉':
            repair?'换路一次 · '+job.name+' · '+address:
            job?.action==='i2c'?'检查器件是否回应 · '+address:
            job?.action==='pwm'?'发送短脉冲 · 10 kHz · 均值 '+Number(job.target_mv)+' mV':''
 const permit=repair?'器件在位，已排除接触和焊接问题，原主机已隔离。允许短时断开、换路和复测地址与旁路，失败时核实后恢复。':
              job?.action==='i2c'?esc(job.nodes[0])+' SCL · '+esc(job.nodes[1])+' SDA。已核对器件与地址，原主机静默或已隔离。只测地址应答和空闲电压。':
              job?.action==='pwm'?'允许最多 4 段脉冲，按波形均值调整，每段结束释放。':'允许本次弱偏置。'
 surface.querySelector('h1').textContent=test|| (r.mode?'检查测量位置':'检查插孔')
 panel.innerHTML=`<form id="reviewForm">
 <fieldset disabled><h2>${test?'检查前请核实':r.mode?'允许测量哪些信号？':'检查这些位置'}</h2>${delta}${pins}
 ${repair?'<label class="duration">'+esc(r.terminal)+' 器件端独立表读数<input type="number" name="meter" min="3100" max="3450" required> mV</label>':''}
 <div class="probe-perms">${test?'<label><input type="checkbox" required name="probe" value="disturb">'+permit+'整网已静默，无复位、启动或共享脚。</label>':mode('analog','看电压变化')+mode('logic','看高低变化 · 3.3 V')}</div>
 <label class="duration">${r.remaining==null?'运行时长':'沿用剩余时长'}
 <input type="number" min="1" max="1440" name="minutes" required value="${r.remaining==null?30:Math.max(1,Math.ceil(r.remaining/60))}" ${r.remaining==null?'':'readonly'}> 分钟</label>
 <label class="conditions"><input type="checkbox" name="conditions" required>
 <span>插对位置和方向，每处只接一个信号脚，板外无并线。<br>设备已供电并共地，模式和电压不变，可随时断开。</span></label>
 </fieldset>
 <div class="review-foot"><output role="status">等待连接</output><p class="uncertain">${icon('help',16)} 不确定就先停止，让助手核对。</p>
 <div><button type="button" class="secondary" id="haltReview" disabled>停止</button>
 <button type="button" class="primary" id="submitReview" disabled>确认${test?'本次诊断':r.mode?'测点':'本次连接'}</button></div></div></form>`
 const form=$('#reviewForm'), submit=$('#submitReview'), halt=$('#haltReview')
 const output=form.querySelector('output'), fields=form.querySelector('fieldset')
 const rows=[...form.querySelectorAll('[data-pin]')]
 const codes={EVIDENCE_CONFLICT:'器件资料与实物核对不一致，请先停止并核实',VOLTAGE_CONFLICT:'信号电压不一致',PIN_UNKNOWN:'请核实引脚',PULLUP_UNKNOWN:'请核实开漏上拉',
  LOGIC_LEVEL:'逻辑采集仅支持已核实的 3.3 V 信号',POWER_FORBIDDEN:'无法连接电源或回地',
  OUTPUT_CONFLICT:'输出可能互相驱动',REVIEW_STALE:'核对已失效',CLOSED:'核对已结束',
  UNKNOWN:'未收到停止回执，请勿移动器件',STOPPED:'已停止',RESOURCE_CONFLICT:'可用测量通道不足'}
 const send=value=>pipe.postMessage('@decision:'+r.ticket+':'+JSON.stringify(value))
 const update=code=>{
  if(review?.key!==r.ticket||review.terminal)return
  if(window.studioAudit&&code==='REVIEW_STALE'&&!review.expired)pipe.postMessage('@audit:expired')
  if(code==='READY'){
   if(review.sent||review.expired||review.stopping)return
   fields.disabled=halt.disabled=submit.disabled=false;output.textContent='';return
  }
  if(code==='ACCEPTED')return accepted(r)
  if(code==='CLOSED'&&['已停止',codes.UNKNOWN].includes(output.textContent))return
  const done=['REVIEW_STALE','CLOSED','STOPPED','UNKNOWN'].includes(code)
  if(done&&code!=='REVIEW_STALE')review.terminal=true
  review.sent=false
  if(done){review.expired=true;clearTimeout(review.timer);halt.disabled=code!=='REVIEW_STALE'}
  fields.disabled=submit.disabled=done
  output.textContent=codes[code]||'无法确认，请检查引脚与条件'
 }
 review={key:r.ticket,update}
 review.timer=setTimeout(()=>update('REVIEW_STALE'),Math.max(0,r.expires_in??300)*1000)
 form.onsubmit=e=>e.preventDefault()
 for(const row of rows){
  const pin=row.querySelector('[name=pin]'),custom=row.querySelector('[name=custom]')
  pin.onchange=()=>{
   const edit=pin.selectedOptions[0].hasAttribute('data-custom')
   custom.hidden=custom.disabled=pin.required=!edit
   custom.required=edit
   if(edit)custom.focus()
  }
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
  if(!e.isTrusted||review?.key!==r.ticket||review.stopping)return
  review.stopping=true
  fields.disabled=halt.disabled=submit.disabled=true
  output.textContent='正在停止'
  send({stop:true})
 }
 submit.onclick=e=>{
  if(!e.isTrusted||review?.key!==r.ticket||review.sent||review.stopping||review.expired||!form.reportValidity())return
  review.sent=true
  const pins={}
  for(const row of rows){
   const val=k=>row.querySelector('[name='+k+']').value
   pins[row.dataset.pin]={name:val('pin')||val('custom'),role:val('role'),mv:Number(val('mv')),basis:val('basis'),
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
 dockProgress()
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
  if(review?.key===key){
   if(review.timedOut)return
   if(code==='STOPPED'&&review.stopping&&!review.terminal){
    const status=review.sent?'已停止 · Mini 输出已关':'已取消'
    dismiss();setSessionStatus('已取消 · Mini 已断线');toast(status)
    return
   }
   if(Object.hasOwn(warningText,code)){
    warnRelease(code)
    review.update('UNKNOWN')
    surface.querySelector('#reviewForm output').textContent=warningText[code].join(' · ')
    return
   }
   review.update(code)
  }
  else if(experiment?.key===key){
   if(experiment.warning&&!Object.hasOwn(warningText,code))return
   if(code==='STOPPED')endProgress(true)
   if(code==='CAPTURING')progress('正在采集')
   if(code==='CAPTURED')progress('采集完成')
   if(code==='CAPTURE_FAILED')progress('采集未完成')
   if(code==='CLOSED')warnRelease('UNKNOWN')
   if(Object.hasOwn(warningText,code))warnRelease(code)
  }
  return
 }
 if(line==='main'){
  if(sheet?.busy())return
  if(current&&!experiment)clear()
  if(window.studioViewer){window.studioViewer=false;begin().catch(error)}
  return
 }
 const m=/^display:(\d+):(.+)$/.exec(line)
 if(!m)return
 const reply=value=>pipe.postMessage('@display:'+m[1]+':'+value)
 try{
  const msg=JSON.parse(m[2]),{op,owner,seq,view_id:id,data:d}=msg
  if(!['show','update','close','progress'].includes(op)||!Number.isSafeInteger(seq)||
     !/^[0-9a-f]{32}$/.test(id)||!/^[0-9a-f]{32}$/.test(owner))return reply('error')
  if(op==='progress'){
   if(experiment?.key!==id||owner!==experiment.owner||seq<=experiment.seq||
      (current?.owner===owner&&seq<=current.seq))return reply('stale')
   experiment.seq=seq
   if(experiment.warning)return reply('stale')
   if(d?.state==='released')endProgress(true)
   else if(d?.state==='unknown')warnRelease('UNKNOWN')
   else if(d?.state==='connected')progress('已接通 · 等待采集')
   else return reply('error')
   return reply('updated')
  }
  if(op!=='show'&&(!current||current.owner!==owner||current.id!==id||seq<=current.seq))return reply('stale')
  if(op==='update'&&review?.timedOut&&d?.source==='layout'){
   current.seq=seq
   return reply('updated')
  }
  if(sheet?.busy()&&op!=='close'||review&&d?.kind==='parts')return reply('busy')
  if(op==='close'){
   if(!d?.view_only&&experiment?.owner===owner&&!experiment.warning)endProgress(true)
   clear();return reply('closed')
  }
  if(!['wave','board','parts'].includes(d.kind)||!Array.isArray(d.focus)||!d.focus.every(validClip))return reply('error')
  if(op==='update'&&experiment?.owner===owner&&d.source==='unknown'){
   dispose();dispose=()=>{}
   if(!surface.open)surface.showModal()
   surface.innerHTML=frame(d.railConflict?'供电位置不符':'关断待核实','',
    '<div class="rail-stop"><h2>请勿移动器件</h2><p>核实关断和故障状态后再继续</p></div>')
   $('#dismissView').onclick=dismiss
   if(experiment.warning)warnRelease(experiment.warning)
   else{
    progress('停止结果待核实')
    experiment.uncertain=true
   }
   const bar=document.getElementById('experimentStatus')
   if(bar){
    surface.append(bar)
    dispose=()=>{if(bar.isConnected)document.body.append(bar)}
   }
   current.seq=seq
   return reply('show')
  }
  if(op==='update'&&d.source==='confirmed'&&(experiment?.owner===owner||review?.sent)){
   if(experiment?.uncertain||experiment?.stopping)return reply('stale')
   if(experiment)progress('已接通 · 等待采集')
   else review.committed=true
   if(!surface.open||review?.sent){
    current.seq=seq
    return reply('updated')
   }
  }
  if(d.review&&experiment){
   if(experiment.stopping||experiment.uncertain)return reply('busy')
   endProgress()
  }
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
   if(experiment){
    const bar=document.getElementById('experimentStatus'),previous=dispose
    if(d.kind==='wave'){
     const origin=surface.querySelector('.present-meta .meta')
     origin.classList.add('wave-origin')
     surface.querySelector('.scope-panel').prepend(origin)
    }
    surface.querySelector('.present-meta').replaceChildren(bar)
    if(d.kind==='wave')progress('波形已显示')
    dispose=()=>{
     if(bar.isConnected)document.body.append(bar)
     if(d.kind==='wave'&&bar.querySelector('span').textContent==='波形已显示')progress('波形已关闭，接线仍保留')
     previous()
    }
   }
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
