// Only a desktop host that supports native draggable regions opts in.
;(()=>{
 if(!window.studioFramed||!pipe)return
 const bar=document.createElement('div')
 bar.className='window-bar'
 const control=(action,label)=>`<button type="button" data-window="${action}" aria-label="${label}" title="${label}">${icon(action,18)}</button>`
 bar.innerHTML=`<img class="window-mark" src="mark.svg" draggable="false" alt="JumperFree Studio">
  <div class="window-controls" role="group" aria-label="窗口">
   ${control('minimize','最小化')}${control('maximize','最大化')}${control('close','关闭窗口')}
  </div>`
 const toggle=bar.querySelector('[data-window=maximize]')
 const close=bar.querySelector('[data-window=close]')
 const surface=$('#presentation')
 // Only a deliberate Tab moves focus to Stop. Restoring a window must
 // never put an action under the key that submitted the previous form.
 document.addEventListener('keydown',e=>{
  if(e.key!=='Tab'||e.shiftKey||e.altKey||e.ctrlKey||e.metaKey||surface.open||modal.open)return
  const stop=$('#experimentStop')
  if(stop&&!stop.disabled&&(e.target===document.body||e.target.id==='experimentStatus')){
   e.preventDefault()
   stop.focus({preventScroll:true})
  }
 })
 if(window.studioAudit){
  const record=(event,via)=>pipe.postMessage('@audit:'+(via?via+'.':'')+event)
  let keyTarget=null
  document.addEventListener('keydown',e=>{
   keyTarget=e.isTrusted&&['Enter',' '].includes(e.key)?e.target:null
  },true)
  document.addEventListener('keyup',()=>{keyTarget=null},true)
  document.addEventListener('pointerdown',()=>{keyTarget=null},true)
  const buttons={haltReview:'cancel',returnReview:'back',experimentStop:'stop',dismissView:'dismiss'}
  document.addEventListener('click',e=>{
   const el=e.target.closest('button,input,summary')
   if(!el||el.disabled)return
   const via=!e.isTrusted?'program':el===keyTarget?'keyboard':
    e.pointerType==='mouse'?'mouse':e.pointerType?'pointer':'indirect'
   if(el.dataset.window)return record(el.dataset.window,via)
   if(el.id==='submitReview')return record($('#reviewForm .verify-list')?.hidden?'missing':'approve',via)
   if(el.id==='haltReview'&&el.textContent==='停止')return record('stop',via)
   if(el.name==='missing')return record(el.checked?'check':'uncheck',via)
   if(el.matches('#reviewForm summary'))return record('details',via)
   if(Object.hasOwn(buttons,el.id))record(buttons[el.id],via)
  },true)
  surface.addEventListener('cancel',e=>{if(e.isTrusted)record('escape','keyboard')})
  document.addEventListener('focusin',e=>{
   const key={experimentStop:'stop',experimentStatus:'status',submitReview:'submit',haltReview:'cancel'}[e.target.id]
   if(key)record('focus-'+key)
  })
  window.addEventListener('focus',()=>record('focus'))
  window.addEventListener('blur',()=>record('blur'))
 }
 // Delegate only to the view's cancel action, which also guards in-flight saves.
 function dismissView(){surface.querySelector('#dismissView')?.click()}
 bar.addEventListener('click',ev=>{
  const button=ev.target.closest('[data-window]')
  if(!ev.isTrusted||!button||!bar.contains(button))return
  if(surface.open&&button===close)return dismissView()
  pipe.postMessage('@window:'+button.dataset.window)
 })
 pipe.addEventListener('message',({data})=>{
  if(data==='window:restored'&&!surface.open&&!modal.open)
   return $('#experimentStatus')?.focus({preventScroll:true})
  if(data==='window:dismiss'&&surface.open){
   if(window.studioAudit)pipe.postMessage('@audit:native-close')
   return dismissView()
  }
  if(data!=='window:maximized'&&data!=='window:normal')return
  const max=data==='window:maximized'
  toggle.dataset.window=max?'restore':'maximize'
  toggle.title=max?'还原':'最大化'
  toggle.setAttribute('aria-label',toggle.title)
  toggle.innerHTML=icon(toggle.dataset.window,18)
 })
 // Modal dialogs make other elements inert. Keep one set of window controls
 // on the active surface.
 function attach(){
  const root=surface.open?surface:modal.open?modal:document.body
  if(bar.parentNode!==root)root.append(bar)
  const parts=surface.querySelector('.parts-shell')
  close.title=root!==surface?'关闭窗口':parts?'取消填写':'关闭视图'
  close.setAttribute('aria-label',close.title)
  const exit=surface.querySelector('#dismissView.icon')
  if(exit)exit.hidden=true
 }
 document.documentElement.classList.add('framed')
 const observer=new MutationObserver(attach)
 for(const el of [modal,surface])observer.observe(el,{childList:true,attributeFilter:['open']})
 attach()
 pipe.postMessage('@window:ready')
})()
