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
 // Delegate only to the view's cancel action, which also guards in-flight saves.
 function dismissView(){surface.querySelector('#dismissView')?.click()}
 bar.addEventListener('click',ev=>{
  const button=ev.target.closest('[data-window]')
  if(!ev.isTrusted||!button||!bar.contains(button))return
  if(surface.open&&button===close)return dismissView()
  pipe.postMessage('@window:'+button.dataset.window)
 })
 pipe.addEventListener('message',({data})=>{
  if(data==='window:dismiss'&&surface.open)return dismissView()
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
