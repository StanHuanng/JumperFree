const paths = {
 minimize:'M5 12h14',
 maximize:'M8 5h8q3 0 3 3v8q0 3-3 3H8q-3 0-3-3V8q0-3 3-3Z',
 restore:'M8 5.5Q8 3 11 3h7q3 0 3 3v7q0 3-2.5 3M6 8h7q3 0 3 3v7q0 3-3 3H6q-3 0-3-3v-7q0-3 3-3Z',
 rotate:'M20 10a8 8 0 1 0-.8 6.2M20 4v6h-6M9 12l3-3 3 3-3 3Z',
 pins:'M5 4h14q2 0 2 2v8q0 2-2 2H5q-2 0-2-2V6q0-2 2-2ZM6 16v4m4-4v4m4-4v4m4-4v4M7 8h.2',
 down:'m6 9 6 6 6-6',prev:'m15 6-6 6 6 6',
 absent:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM8 12h8',
 skip:'M18 5v14M5 6l8 6-8 6Z',
 undo:'M3 10h12a6 6 0 0 1 0 12h-3M8 5l-5 5 5 5',
 next:'m9 6 6 6-6 6', arrow:'M4 12h16 M14 6l6 6-6 6', return:'M20 12H4m6 6-6-6 6-6',
 check:'M5 12l5 5 9-10', close:'M6 6l12 12M18 6 6 18',
 plus:'M5 12h14M12 5v14',
 box:'M2 7 12 2 22 7v10l-10 5-10-5ZM2 7l10 5 10-5M12 12v10M7 4.5l10 5',
 cable:'M3 18h2v-5h6v5h2M8 13V9a4 4 0 0 1 8 0v5a3 3 0 0 0 6 0M6 18v3m4-3v3',
};
let iconSerial=0
const motionCache=new WeakMap(),stillIcons=matchMedia('(prefers-reduced-motion: reduce)')
function icon(name,size=18) {
 if(Object.hasOwn(kubai.icons,name)){
  const svg=kubai.duoMarkup(kubai.icons[name]).replaceAll('__K__','jf-icon-'+(++iconSerial))
  return `<svg data-ku="${name}" width="${size}" height="${size}" viewBox="0 0 16 16" aria-hidden="true">${svg}</svg>`
 }
 return `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`
}
// Animate only on intent. No polling or per-icon observers on the board.
function animateIcon(svg,on){
 if(!svg||stillIcons.matches)return
 if(!motionCache.has(svg))motionCache.set(svg,kubai.animateDuotone(svg,kubai.icons[svg.dataset.ku]))
 motionCache.get(svg).hover(on)
}
for(const event of ['pointerover','pointerout','focusin','focusout']){
 document.addEventListener(event,e=>{
  const host=e.target.closest('button,summary,.search,.ku-action')
  if(!host||host.contains(e.relatedTarget)||host.disabled)return
  const on=event==='pointerover'||event==='focusin'
  if(!on&&(event==='pointerout'?host.matches(':focus-visible'):host.matches(':hover')))return
  animateIcon(host.querySelector('svg[data-ku]'),on)
 })
}
stillIcons.addEventListener('change',()=>{
 if(stillIcons.matches)document.querySelectorAll('svg[data-ku]').forEach(el=>motionCache.get(el)?.hover(false,true))
})
