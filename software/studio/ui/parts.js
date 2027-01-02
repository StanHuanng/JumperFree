// Coordinates share a fixed front reference. Rotations move pins, never their identities.
function partModel(kind,rows,cols){
 return {kind,rows,cols}
}
function moduleArt(kind){
 if(!Object.hasOwn(parts,kind))kind='custom'
 const color={temp:'#527ea3',sun:'#4d768c',oled:'#293848',gate:'#35528a',led:'#385842',flash:'#385441',mic:'#323537',sound:'#314d61'}[kind]||'#626663'
 const detail={
 temp:'<rect x="27" y="15" width="19" height="17" rx="2" fill="#e8ece9"/><path d="M33 19v9m4-9v9m4-9v9" stroke="#505458" stroke-width="2"/>',
 oled:'<rect x="10" y="9" width="52" height="29" rx="2.4" fill="#19252d"/><rect x="10" y="7.8" width="52" height="28.6" rx="2.4" fill="#65747c"/><rect x="10.6" y="8.4" width="50.8" height="27.4" rx="2" fill="#11191f"/><path fill="#263139" d="M12 10h34L22 34H12Z" opacity=".6"/><path d="M15 24h8l4-5 5 9 7-14 6 12 4-5h8" stroke="#9adfd9" stroke-linejoin="round" stroke-linecap="round" stroke-width=".83" fill="none"/><circle cx="57" cy="21" r="1.05" fill="#b7f3e5"/>',
 gate:'<path d="M24 11h9v17h6V11h9v23H24Z" fill="#232626"/>',
 sound:'<circle cx="36" cy="22" r="15" fill="#292b2b" stroke="#737679"/><circle cx="36" cy="22" r="4" fill="#121212"/>',
 mic:'<rect x="26" y="14" width="20" height="16" rx="2" fill="#d1d2c9"/><circle cx="31" cy="21" r="2" fill="#333"/>',
 led:'<rect x="25" y="11" width="22" height="22" fill="#eeede7"/><circle cx="36" cy="22" r="9" fill="#ead39c"/><circle cx="36" cy="22" r="2" fill="#c6ab75"/>',
 sun:'<rect x="26" y="12" width="20" height="20" fill="#c9c7bd"/><rect x="30" y="16" width="12" height="12" fill="#424143"/>'
 }[kind]||'<rect x="24" y="12" width="24" height="20" rx="2" fill="#222"/><path d="M28 16h16M28 28h16" stroke="#aaa"/>'

 return {color,detail:kind==='custom'?'':detail}
}
function slotsOf({rows,cols}){
 return Array.from({length:rows*cols},(_,i)=>'r'+(1+Math.floor(i/cols))+'c'+(1+i%cols))
}
function turn(x,y,deg){
 for(let a=0;a<deg;a+=90)[x,y]=[-y,x]
 return [x,y]
}
function partGeometry(model,pitch=58,h=148){
 const {kind,rows,cols}=model
 const pins=slotsOf(model).map((id,i)=>{
  const side=rows===2&&i<cols?-1:1
  return {id,x:(i%cols-(cols-1)/2)*pitch,y:side*(h/2+pitch*.49),side,row:Math.floor(i/cols)}
 })
 return {kind,pins,pitch,w:Math.max(3.7,cols+.72)*pitch,h}
}
function partFace({kind,pins,pitch,w,h}){
 const {color,detail}=moduleArt(kind),scale=Math.min(w/60,h/43)
 const metal=pitch*.135
 const wire=pins.map(p=>`<g data-leg="${p.id}" transform="translate(${p.x} ${p.y}) scale(1 ${p.side})">
  <path class="contact" fill="#bf9652" d="M${-metal/2} ${-pitch*.56}h${metal}v${.5*pitch}l${-metal*.2} ${.06*pitch}h${-metal*.6}l${-metal*.2} ${-pitch*.06}Z"/>
  <rect x="${-metal*.28}" y="${-pitch*.46}" width="${metal*.36}" height="${pitch*.41}" rx="${metal*.1}" fill="#ffedbd"/>
  <rect x="${-pitch*.38}" y="${-pitch*.52}" width="${pitch*.76}" height="${pitch*.57}" fill="transparent"/></g>`).join('')
 const pads=pins.map(p=>`<g transform="translate(${p.x} ${p.side*(h/2-.19*pitch)})">
  <circle r="${pitch*.09}" fill="#c29a5a"/><circle data-pad="${p.id}" r="${pitch*.067}" fill="#f6e3b8"/>
  <circle r="${pitch*.038}" fill="${detail?'#525c60':'#999990'}" pointer-events="none"/></g>`).join('')
 const plate=(y,fill,stroke)=>`<rect x="${-w/2}" y="${-h/2+y}" width="${w}" height="${h}" rx="${pitch*.24}"
   fill="${fill}" stroke="${stroke}" stroke-width="${pitch*.018}"/>`
 const notch=`<circle cx="${-w/2+pitch*.24}" cy="${-h/2+pitch*.26}" r="${pitch*.082}" fill="#fffcf0" stroke="#c7b992" stroke-width="${pitch*.032}"/>`
 const traces=detail&&pins.length?pins.map(p=>`<path d="M${p.x} ${p.side*(h/2-.19*pitch)}v${-p.side*pitch*.16}l${-p.x*.1} ${-p.side*h*.15}" stroke="#ffffff" opacity=".13" stroke-width="${pitch*.022}" fill="none"/>`).join(''):''
 return `<g stroke="none">${wire}${plate(pitch*.08,detail?'#222b30':'#b9bbb3','none')}${plate(0,detail?color:'#e4e4dc',detail?'#303f44':'#85877f')}
 ${traces}<g transform="scale(${scale}) translate(-36 -23)">${detail}</g>${notch}${pads}</g>`
}
function cardModel(c,count){
 // Catalog thumbnails illustrate examples only. Never infer a user's physical layout.
 return c.model||(c.source==='example'?partModel(c.kind,1,count):null)
}
function chipArt(kind,count,spec=null){
 // A legacy ordered list carries no row geometry. Only show its body.
 const model=spec||partModel(kind,1,4)
 const g=partGeometry(model)
 if(!spec||model.cols>12){g.pins=[];g.w=256}
 const width=g.w+52,height=g.h+122
 return `<svg class="chip" viewBox="${-width/2} ${-height/2} ${width} ${height}" aria-hidden="true">
 <g transform="rotate(-8)">${partFace(g)}</g></svg>`
}
function plotPart(svg,item){
 const {mapping,model,rotation_deg:angle,pin_slots:slots}=item
 if(!mapping||!model||!slots||model.cols>12)return
 const point=m=>{
  const hole=svg.querySelector('[data-hole="'+m.clip+'-'+m.hole+'"]')
  return hole?[Number(hole.dataset.x),Number(hole.dataset.y)]:null
 }
 const origin=point(mapping[0])
 if(!origin)return
 const pitch=2.54
 const h=model.rows===2?item.row_pitch_mm-.98*pitch:6.45
 const geom=partGeometry(model,pitch,h)
 const [dx,dy]=turn(geom.pins[0].x,geom.pins[0].y,angle)
 const art=`<g data-overlay="" opacity=".86" pointer-events="none" transform="translate(${origin[0]-dx} ${origin[1]-dy}) rotate(${angle})">${partFace(geom)}</g>`
 svg.insertAdjacentHTML('beforeend',art)
 for(const [i,p] of mapping.entries()){
  const xy=point(p)
  if(!xy)continue
  const hole=svg.querySelector('[data-hole="'+p.clip+'-'+p.hole+'"]')
  hole.classList.add('fitted')
  const title=document.createElementNS('http://www.w3.org/2000/svg','title')
  title.textContent=p.clip+' · '+(slots[i].label??'未标注')
  hole.append(title)
 }
}
function partsSheet(surface,d,dismiss){
 const get=s=>surface.querySelector(s),all=s=>[...surface.querySelectorAll(s)]
 const shortcuts=['GND','VCC','SDA','SCL','TX','RX','NC','+','-']
 const keyList=e=>{
  const id=slotsOf(e.model)[e.index]
  const related=e.cards.filter(c=>c.model?.rows===e.model.rows&&c.model.cols===e.model.cols)
  const local=related.map(c=>c.pin_slots[e.index]?.label)
  return [...new Set([...(e.item.suggestions?.[id]||[]),...local,...shortcuts].filter(Boolean))]
 }
 function remember(e){
  e.undo.push({values:[...e.values],index:e.index})
  if(e.undo.length>64)e.undo.shift()
 }
 const fresh=()=>({anchor:'r1c1',clip:'',hole:null,pitch_mm:null,row_pitch_mm:null,clearance:false})
 const batch=d.items.map(item=>{
  const cards=(item.candidate_ids||[]).map(id=>d.cards[id])
  const model=item.model||cards[0]?.model||partModel(cards[0]?.kind||'custom',1,4)
  const values=slotsOf(model).map(id=>item.empty_slots?.includes(id)?false:item.known_labels?.[id]??null)
  const reuse=item.reuse_id&&cards[0]
  return {item,cards,model,name:item.name,values,angle:0,undo:[],custom:null,selected:reuse,
    choice:reuse?'selected':cards.length?'':'entered',locating:reuse&&item.need.includes('placement'),
    index:Math.max(0,values.indexOf(null)),previous:[],pos:fresh()}
 })
 let at=0,ready=false,sending=false,done=false,preview=null
 const button=(action,label,cls='',disabled=false,hint='')=>`<button type="button" data-part="${action}" class="${cls}" ${disabled?'disabled':''}
  ${hint?`title="${esc(hint)}" aria-label="${esc(hint)}"`:''}>${label}</button>`
 const tool=(action,ic,hint,disabled=false)=>button(action,icon(ic),'icon',disabled,hint)
 const toggle=(a,t,on)=>button(a,t,on?'chosen':'')
 const rotate=e=>button('rotate',icon('rotate')+(e.angle?e.angle+'°':''),'rotate',false,'顺时针旋转 90°')
 const note=msg=>get('#partsNote').textContent=msg
 const active=e=>['selected','entered'].includes(e.choice)
 const spec=e=>e.choice==='selected'?e.selected.model:e.model
 const labels=e=>e.choice==='selected'?e.selected.pin_slots?.map(p=>p.empty?false:p.label):e.values
 const canLocate=e=>active(e)&&spec(e)&&e.item.need.includes('placement')
 function options(e){
  const pins=e.cards.map(c=>c.pin_slots?.map(p=>p.label)??c.pins)
  const cards=e.cards.slice(0,e.more?8:2).map((c,i)=>{
   const summary=pins[i].map((x,j)=>`<span class="${pins.some(p=>p[j]!==x)?'diff':''}">${esc(x??'—')}</span>`).join('')
   const on=e.choice==='selected'&&e.selected===c
   const source={personal:'个人',example:'示例',draft:'草稿',candidate:'资料'}[c.source]
   return button('pick-'+i,`<span class="pick-mark">${on?icon('check',16):''}</span>
    <small>${source} · ${pins[i].length} 针</small>
    ${chipArt(c.kind,pins[i].length,cardModel(c,pins[i].length))}
    <strong>${esc(c.reference_source||c.name)}</strong><div class="card-labels">${summary}</div>`,'pick'+(on?' chosen':''))
  }).join('')
  return `<div class="choices">${cards}</div>
   <div class="option-actions">${e.cards.length>2?button('more',e.more?'收起':'更多选项','secondary'):''}
   ${button('own',icon('pencil',16)+(e.choice==='selected'&&e.selected.model?'只改不同处':'都不匹配'),'secondary')}</div>
   ${e.choice==='selected'&&!spec(e)&&e.item.need.includes('placement')?'<p>补齐脚位后可定位</p>':''}`
 }
 // DOM and keyboard order follow the view. Storage and answers always use slot order.
 function order(e){
  const {cols}=e.model
  const indices=e.values.map((_,i)=>i)
  return indices.sort((a,b)=>{
   const [x,y]=turn(a%cols-b%cols,Math.floor(a/cols)-Math.floor(b/cols),e.angle)
   return y||x
  })
 }
 function diagram(e){
  const m=e.model,vertical=e.angle%180!==0
  const g=partGeometry(m,m.cols<=6?72:60,m.cols<=6?184:164)
  const offset=!vertical&&m.rows===1?(e.angle===180?40:-40):0
  const w=vertical?g.h+280:g.w+16,h=vertical?g.w+12:g.h+184-2*Math.abs(offset)
  const fields=order(e).map(i=>{
   const p=g.pins[i],[x,y]=turn(p.x,p.y+p.side*(vertical?48:32),e.angle)
   const style=m.cols>12?'':`left:${x+w/2}px;top:${y+h/2+offset}px`
   const text=e.values[i]===false?'空位':e.values[i]??''
   const props=`class="pin-label" style="${style}" data-index="${i}" data-slot="${p.id}"
     aria-label="${p.id} ${esc(text||'待选')}" title="${esc(text||'选择脚名')}" value="${esc(text)}"`
   if(e.custom===i)return `<input ${props} autocomplete="off" spellcheck="false" maxlength="40" placeholder="脚名">`
   return `<button type="button" ${props} data-part="slot-${i}">${esc(text)||'·'}</button>`
  }).join('')
  if(m.cols>12)return `<p>几何待核实</p><div class="many-pins" style="--cols:${vertical?m.rows:m.cols}">${fields}</div>`
  return `<div class="pin-stage" style="width:${w}px;height:${h}px;--label:${g.pitch-8}px">
   <svg width="${w}" height="${h}" viewBox="${-w/2} ${-h/2} ${w} ${h}" aria-hidden="true">
   <g class="pin-model"><g transform="translate(0 ${offset}) rotate(${e.angle})">${partFace(g)}</g></g></svg>${fields}</div>`
 }
 function formatMenu(e){
  const {rows,cols}=e.model
  if(e.item.missing_slot_ids)return '<span class="fixed-size">'+rows+' × '+cols+'</span>'
  const presets=[[1,4],[1,8],[2,4]].map(([r,c])=>toggle(`size-${r}-${c}`,r+' × '+c,r===rows&&c===cols)).join('')
  return `<details class="pin-spec"><summary title="调整脚位" aria-label="调整脚位">${icon('pins')}${rows} × ${cols}${icon('down',14)}</summary>
   <div class="spec-menu"><div class="sizes">${presets}</div><div class="custom-size">
    <select id="rows" aria-label="排数"><option value="1">单排</option><option value="2" ${rows===2?'selected':''}>双排</option></select>
    <label><input id="cols" aria-label="每排针数" type="number" min="1" max="64" value="${cols}"> 针</label>${tool('set','check','应用规格')}</div></div></details>`
 }
 function keypad(e){
  const keys=keyList(e).map((k,i)=>button('key-'+i,esc(k))).join('')
  return keys+'<i></i>'+button('empty','空位')+button('other','自定义')+
    tool('blank','skip','未知，跳过')+tool('undo','undo','撤销',!e.undo.length)
 }
 function editor(e){
  const old=e.previous.map((v,i)=>v?button('old-'+i,esc(v)):'').join('')
  return `<div class="pin-box">${diagram(e)}</div>
   <div class="part-inputs">
    <div class="pin-hint">${icon('look',17)}看实物针脚旁的字，从左到右点选</div>
    <div class="keys current">${keypad(e)}</div>
    ${old?'<div class="keys old"><small>原脚名</small>'+old+'</div>':''}
    <div id="pastePreview" role="status"></div>
   </div>`
 }
 // Animate the actual SVG and each corresponding input from its previous position.
 // Layout still lands at its final coordinates immediately, even with motion off.
 function rotatePart(e){
  const stage=get('.pin-stage')
  const old=stage?[stage.querySelector('.pin-model'),...all('.pin-label')]:[]
  const rects=new Map(old.map(el=>[el.dataset.slot,el.getBoundingClientRect()]))
  e.custom=null;e.angle=(e.angle+90)%360;e.pos.clearance=false
  render(!e.locating)
  if(!stage||matchMedia('(prefers-reduced-motion: reduce)').matches)return
  const container=get('.pin-stage')
  const scale=container.getBoundingClientRect().width/container.offsetWidth
  for(const el of all('.pin-model,.pin-label')){
   const from=rects.get(el.dataset.slot),to=el.getBoundingClientRect()
   if(!from)continue
   const x=from.x+from.width/2-to.x-to.width/2,y=from.y+from.height/2-to.y-to.height/2
   const turn=el.dataset.slot?'0deg':'-90deg'
   el.animate([{translate:`${x/scale}px ${y/scale}px`,rotate:turn},{translate:'0px 0px',rotate:'0deg'}],
    {duration:180,easing:'ease-out'})
  }
 }
 function mark(e,i,focus=true){
  e.index=i
  const field=get('.pin-label[data-index="'+i+'"]')
  if(!field)return
  for(const pin of all('[data-leg], [data-pad], .pin-label')){
   pin.classList.toggle('target',(pin.dataset.leg||pin.dataset.pad||pin.dataset.slot)===field.dataset.slot)
  }
  get('.keys.current').innerHTML=keypad(e)
  if(focus&&e.custom===i){field.focus();field.select()}
 }
 function fill(e,value){
  remember(e)
  e.values[e.index]=value
  e.custom=null
  const indices=order(e),n=indices.indexOf(e.index)
  const next=indices.slice(n+1).concat(indices.slice(0,n)).find(i=>e.values[i]===null)
  e.index=next??e.index
  render()
 }
 function paste(event,e,i){
  if(preview){
   event.preventDefault()
   return note('请先核对粘贴内容')
  }
  const text=event.clipboardData.getData('text/plain').trim()
  if(!/[\s,，]/.test(text))return
  event.preventDefault()
  const names=text.split(/(?:\s*[,，]\s*|\s+)/)
  const orderNow=order(e),width=e.angle%180?e.model.rows:e.model.cols
  const start=orderNow.indexOf(i),indices=orderNow.slice(start,start+width-start%width)
  if(names.length!==indices.length||names.some(x=>!x||x.length>40))return note(`本排从这里还需 ${indices.length} 个脚名，原值已保留`)
  if(names.some((v,j)=>e.values[indices[j]]&&e.values[indices[j]]!==v))return note('与已有脚名冲突，原值已保留')
  note('')
  preview={indices,names}
  get('#pastePreview').innerHTML=`${button('discard','取消')}${button('apply',icon('check',16)+'填入本排','secondary')}`
  for(const field of all('.pin-label')){
   field.readOnly=true
   const j=indices.indexOf(Number(field.dataset.index))
   if(j!==-1){
    field.classList.add('preview');field.value=names[j]
    if(field.tagName==='BUTTON')field.textContent=names[j]
   }
  }
 }
 function placement(e){
  const select=(id,label,v,opts)=>`<label>${label}<select id="${id}"><option value="">待核实</option>${opts.map(n=>`<option ${n===v?'selected':''} value="${n}">${n} mm</option>`).join('')}</select></label>`
  return `<section class="locate"><div class="location-board">${drawing()}
    <span class="far">A</span><span class="near">B</span><span class="usb">${icon('usb',16)}</span></div>
    <div class="position-panel">
     <label>定位脚<select id="anchor"></select></label>
     ${select('pitch_mm','脚距',e.pos.pitch_mm,[2.54])}
     ${spec(e).rows===2?select('row_pitch_mm','排距',e.pos.row_pitch_mm,[2.54,7.62]):''}
     <label class="clearance"><input id="clearance" type="checkbox" ${e.pos.clearance?'checked':''}>已核实无遮挡</label>
     <div id="placeStatus" role="status"></div>
    </div></section>`
 }
 function syncAnchor(e){
  if(!get('#anchor'))return
  const m=spec(e),names=labels(e)
  get('#anchor').innerHTML=slotsOf(m).map((id,i)=>{
   const row=m.rows===2?(i<m.cols?'上排 ':'下排 '):''
   return `<option value="${id}" ${e.pos.anchor===id?'selected':''}>${row}${i%m.cols+1} · ${esc(names[i]??'—')}</option>`
  }).join('')
 }
 // Preview only. Host independently reconstructs every mapping from the anchor.
 function project(e){
  const p=e.pos,m=spec(e)
  if(!p.clip||!m||!p.pitch_mm||m.cols>12||m.rows===2&&!p.row_pitch_mm)return {}
  const ids=slotsOf(m),i=ids.indexOf(p.anchor),cols=m.cols
  const mapping=ids.map((id,j)=>{
   const [x,y]=turn(j%cols-i%cols,(Math.floor(j/cols)-Math.floor(i/cols))*Math.round((p.row_pitch_mm||2.54)/2.54),e.angle)
   const n=+p.clip.slice(1)+x,r=(p.clip[0]==='A'?0:8)+p.hole-1+y
   if(n<1||n>24||r<0||r>13||r%8>=6)return null
   return {id,clip:(r<8?'A':'B')+n,hole:r%8+1}
  })
  if(labels(e).includes(false))return {error:'空位待核实'}
  if(mapping.includes(null))return {error:'超出可用孔位'}
  if(new Set(mapping.map(p=>p.clip)).size!==ids.length)return {error:'多个针脚共用一个点位'}
  return {mapping}
 }
 function showLocation(e){
  const p=e.pos,svg=get('.location-board svg')
  svg.querySelectorAll('.anchor,.fitted').forEach(h=>h.classList.remove('anchor','fitted'))
  svg.querySelectorAll('[data-overlay],title').forEach(h=>h.remove())
  const status=get('#placeStatus')
  status.textContent='点选定位脚所在的孔'
  if(!p.clip)return
  get(`[data-hole="${p.clip}-${p.hole}"]`).classList.add('anchor')
  const {mapping,error}=project(e),prefix=p.clip+' · 第 '+p.hole+' 孔'
  const taken=new Set(d.occupied)
  for(const other of batch)if(other!==e&&active(other)&&other.pos.clip){
   const candidate=project(other).mapping
   for(const m of candidate&&other.pos.clearance?candidate:[other.pos])taken.add(m.clip)
  }
  const overlap=(mapping||[p]).some(m=>taken.has(m.clip))
  if(!mapping||overlap||!p.clearance){
   status.textContent=prefix+' · '+(overlap?'位置重叠':error||(!mapping?'几何待核实':'遮挡待核实'))
   return
  }
  plotPart(svg,{mapping,model:spec(e),rotation_deg:e.angle,row_pitch_mm:p.row_pitch_mm,pin_slots:labels(e).map(label=>({label}))})
  const rows=[...new Set(mapping.map(m=>m.clip[0]))]
  const spans=rows.map(row=>{
   const pins=mapping.filter(m=>m.clip[0]===row)
   return pins.length===1?pins[0].clip:pins[0].clip+' → '+pins.at(-1).clip
  })
  status.innerHTML=`<span>${esc(prefix)}</span><b>${esc(spans.join(' / '))}</b>`
 }
 function bindLocation(e){
  if(!get('#anchor'))return
  syncAnchor(e)
  for(const el of all('.locate select,.locate input'))el.onchange=()=>{
   e.pos[el.id]=el.id==='anchor'?el.value:el.id==='clearance'?el.checked:Number(el.value)||null
   showLocation(e)
  }
  get('.location-board').onclick=event=>{
   const hole=event.target.closest('[data-hole]')
   if(!hole)return
   const [clip,h]=hole.dataset.hole.split('-')
   Object.assign(e.pos,{clip,hole:Number(h)})
   showLocation(e)
  }
  showLocation(e)
 }
 function render(focus=false){
  const e=batch[at],multi=batch.length>1
  const location=canLocate(e)&&e.locating,edit=e.choice==='entered'&&!location
  const skipped=['unavailable','unsure'].includes(e.choice)
  const tabs=multi?batch.map((b,i)=>toggle('goto-'+i,`<b>${i+1}</b><span>${esc(b.item.name)}</span>`,i===at)).join(''):''
  const title=edit?`<label class="part-name"><input id="partName" aria-label="器件名" maxlength="70" value="${esc(e.name)}">${icon('pencil',16)}</label>`:
    `<h1>${esc(e.choice==='selected'?e.selected.name:e.item.name)}</h1>`
  const alternate=e.cards.length&&edit?button('compare',icon('prev',16)+'候选','secondary'):''
  const tools=edit?`${formatMenu(e)}<i></i>${rotate(e)}`:location?`${rotate(e)}<i></i>${tool('reset','undo','清除位置')}`:''
  const skip=e.choice==='unsure'?'不确定':'没有这个器件'
  const body=skipped?`<div class="part-skip">${icon(e.choice==='unsure'?'help':'absent',48)}<h2>${skip}</h2>
    ${button('restore',icon('undo',16)+'重新选择','secondary')}</div>`:
    location?placement(e):edit?editor(e):options(e)
  const hasNew=batch.some(b=>b.choice==='entered'||b.choice==='selected'&&b.selected.source==='candidate')
  const voltage=active(e)&&e.item.need.includes('signal_mv')?`<div class="signal-level">
   <span>信号电压 · 看不清选“不确定”</span>
   ${[1800,2500,3300,5000,null].map(v=>toggle('mv-'+(v||0),v?v/1000+' V':'不确定',e.mv===v)).join('')}</div>`:''
  const step=canLocate(e)?button('locate',icon(location?'prev':'locate',16)+(location?e.choice==='selected'?'重选器件':'脚名':'定位'),'secondary'):''
  surface.innerHTML=`<div class="parts-shell">
   <div class="parts-bar">
    <span class="mini-tag">${icon('library',18)}器件库</span>
    ${multi?`<div class="batch-nav">${tool('back','prev','上一个器件',at===0)}<div class="part-tabs">${tabs}</div>${tool('next','next','下一个器件',at===batch.length-1)}</div>`:''}
    <button class="icon" id="dismissView" aria-label="取消" title="取消">${icon('close',20)}</button>
   </div>
   <div class="part-scroll"><div class="part-body ${edit?'editing':location?'locating':'choosing'}">
    <div class="part-head">${alternate}${title}${tools?`<div class="part-tools">${tools}</div>`:''}${step}</div>
    ${body}${voltage}</div></div>
   <div class="parts-foot">
    <div class="part-modes">${toggle('missing',icon('absent',16)+'没有这个器件',e.choice==='unavailable')}
    ${toggle('unsure',icon('help',16)+'不确定',e.choice==='unsure')}</div>
    <output id="partsNote" role="status"></output>
    ${multi&&at<batch.length-1?button('next','下一个'+icon('next',16),'secondary next-part'):''}
    ${button('save',(hasNew?'保存并继续':'提交')+icon('arrow',16),'primary',!ready||sending,hasNew?'存入个人器件库，继续交给 Agent':'提交给 Agent')}
   </div></div>`
  get('#dismissView').onclick=()=>{if(!sending)dismiss()}
  const tab=get('.part-tabs .chosen')
  if(tab)tab.scrollIntoView({block:'nearest',inline:'nearest'})
  if(edit){
   get('#partName').oninput=ev=>e.name=ev.target.value
   for(const field of all('.pin-label')){
    const i=Number(field.dataset.index)
    if(field.tagName!=='INPUT')continue
    field.onfocus=()=>mark(e,i,false)
    field.onkeydown=ev=>{
     if(ev.isTrusted&&ev.key==='Enter'&&!preview){ev.preventDefault();fill(e,e.values[i])}
    }
    field.oninput=()=>{e.values[i]=field.value.trim()||null;syncAnchor(e);note('')}
    field.onpaste=ev=>paste(ev,e,i)
   }
   if(get('#cols'))get('#cols').onkeydown=ev=>{
    if(ev.key==='Enter'&&ev.isTrusted&&!preview)customSize(e)
   }
   mark(e,e.index,focus)
  }
  bindLocation(e)
 }
 function answer(e){
  const a={item_id:e.item.item_id,choice:e.choice}
  if(!active(e))return a
  if(e.choice==='selected')a.card_id=e.selected.card_id
  else Object.assign(a,{name:e.name.trim()||e.item.name,model:e.model,pin_slots:slotsOf(e.model).map((id,i)=>
   e.values[i]===false?{id,label:null,empty:true}:{id,label:e.values[i]})})
  if(e.item.need.includes('signal_mv'))a.signal_mv=e.mv??null
  if(e.item.need.includes('placement')&&e.pos.clip)a.placement={...e.pos,rotation_deg:e.angle}
  return a
 }
 function save(){
  if(!ready||sending||done)return
  const missing=batch.findIndex(e=>!e.choice)
  if(missing>=0){at=missing;render();return note(batch[at].choice?'请填写器件名':'请选择一个选项')}
  sending=true
  get('.parts-shell').inert=true
  note('正在保存')
  pipe.postMessage('@answer:'+d.channel+':'+JSON.stringify({request_id:d.request_id,items:batch.map(answer)}))
 }
 function resize(e,rows,cols){
  if(rows===e.model.rows&&cols===e.model.cols)return
  e.previous=e.previous.concat(e.values).filter(Boolean)
  e.model=partModel(e.model.kind,rows,cols)
  e.values=slotsOf(e.model).map(()=>null)
  e.index=0;e.pos=fresh();e.custom=null;e.undo=[]
 }
 function customSize(e){
  const rows=Number(get('#rows').value),cols=Number(get('#cols').value)
  if(!Number.isInteger(cols)||cols<1||rows*cols>64)return note('请检查针数，最多 64 针')
  resize(e,rows,cols);render(true)
 }
 function act(event){
  if(done||sending||!event.isTrusted)return
  const menu=get('.pin-spec[open]')
  if(menu&&!menu.contains(event.target))menu.open=false
  const e=batch[at],pin=event.target.closest('[data-leg],[data-pad]')
  if(pin&&pin.closest('.pin-stage')&&!preview){
   e.index=slotsOf(e.model).indexOf(pin.dataset.leg||pin.dataset.pad)
   e.custom=null
   return render()
  }
  const key=event.target.closest('[data-part]')?.dataset.part
  if(!key)return
  if(preview){
   if(!['apply','discard','save'].includes(key))return note('请先核对粘贴内容')
   if(key!=='discard')remember(e)
   if(key!=='discard')preview.indices.forEach((i,j)=>e.values[i]=preview.names[j])
   preview=null;e.custom=null
   render()
   if(key!=='save')return
  }
  const [op,n,c]=key.split('-')
  if(op!=='other')e.custom=null
  switch(op){
   case 'more':e.more=!e.more;break
   case 'mv':e.mv=Number(n)||null;break
   case 'slot':e.index=Number(n);e.custom=null;break
   case 'goto':at=Number(n);break
   case 'back':at--;break
   case 'next':at++;break
   case 'restore':e.choice=e.beforeSkip??(e.cards.length?'':'entered');break
   case 'compare':e.choice='';e.locating=false;break
   case 'locate':e.locating=!e.locating;break
   case 'pick':
    if(e.selected!==e.cards[n]||e.choice!=='selected')e.pos=fresh()
    e.selected=e.cards[n];e.choice='selected';e.locating=!!canLocate(e);break
   case 'own':
    if(e.choice==='selected'&&e.selected.model){
     if(e.values.some(Boolean))e.previous=e.previous.concat(e.values).filter(Boolean)
     e.model=e.selected.model;e.name=e.selected.name;e.values=labels(e);e.undo=[]
     e.index=Math.max(0,e.values.findIndex((v,j)=>!v||e.cards.some(c=>c.pin_slots?.[j]?.label!==v)))
    }
    e.choice='entered';e.locating=false;break
   case 'unsure':case 'missing':
    if(!['unsure','unavailable'].includes(e.choice))e.beforeSkip=e.choice
    e.choice=op==='missing'?'unavailable':'unsure';break
   case 'rotate':return rotatePart(e)
   case 'reset':e.pos=fresh();render();return
   case 'size':resize(e,Number(n),Number(c));break
   case 'set':return customSize(e)
   case 'key':
    fill(e,keyList(e)[n])
    if(event.detail===0)get('.keys.current button')?.focus()
    return
   case 'other':remember(e);e.custom=e.index;if(e.values[e.index]===false)e.values[e.index]=null
    return render(true)
   case 'empty':return fill(e,false)
   case 'undo':if(e.undo.length)Object.assign(e,e.undo.pop());e.custom=null;break
   case 'blank':return fill(e,null)
   case 'old':return fill(e,e.previous.splice(Number(n),1)[0])
   case 'save':return save()
   default:return
  }
  e.custom=null
  render()
  if(event.detail===0)get('.pin-label.target,.pick.chosen')?.focus()
 }
 function cancel(){
  const menu=get('.pin-spec[open]')
  if(menu){menu.open=false;menu.querySelector('summary').focus();return}
  if(preview){preview=null;render(true);return}
  if(batch[at].custom!==null){batch[at].custom=null;render();return}
  if(!sending)dismiss()
 }
 function receive(key,code){
  if(key!==d.channel||done)return
  sending=false
  get('.parts-shell').inert=false
  if(code==='READY'){ready=true;get('[data-part=save]').disabled=false;return}
  if(code==='INVALID'||code==='RETRY')return note(code==='RETRY'?'未能保存，请重试':'请检查器件名和脚名')
  done=true
  clearTimeout(timer)
  if(code==='SAVED'){
   refreshParts().catch(error)
   if(!window.studioViewer){dismiss();toast('已提交给 Agent');return}
  }
  surface.innerHTML=`<div class="parts-done"><span class="finish-mark ${code==='SAVED'?'':'expired'}">${icon(code==='SAVED'?'check':'clock',32)}</span><h2>${code==='SAVED'?'已提交给 Agent':'本次填写已结束，未保存'}</h2>
   <button class="secondary" id="dismissView">关闭</button></div>`
  get('#dismissView').onclick=dismiss
 }
 const timer=setTimeout(()=>{if(!done){pipe.postMessage('@leaveParts');receive(d.channel,'EXPIRED')}},d.ttl*1000)
 render(true)
 surface.addEventListener('click',act)
 pipe.postMessage('@parts:'+d.channel)
 return {busy:()=>!done,cancel,receive,dispose(){
  clearTimeout(timer);surface.removeEventListener('click',act)
  if(!done)pipe.postMessage('@leaveParts')
 }}
}
