// Orthographic top view in assembly millimetres, USB away from the user.
// R06 cap / R08 base / Fit_Key. Invert CAD Y for the screen. The USB socket
// is recessed into the vertical wall, so only the plug is visible from above.
function drawing({cable=false,live=false}={}){
 const columns=Array.from({length:24},(_,i)=>+(2.54*(i-11.5)).toFixed(2))
 const clips=['A','B'].map((row,r)=>columns.map((x,i)=>{
  const holes=Array.from({length:6},(_,j)=>{
   const y=+((r?14.61:-5.71)+2.54*j).toFixed(2)
   return `<g data-hole="${row}${i+1}-${j+1}" data-x="${x}" data-y="${y}" transform="translate(${x} ${y})">
    <rect class="hole" x="-.9951" y="-.9951" width="1.9902" height="1.9902"/>
    <path d="M-.9951-.9951H.9951L.51-.51H-.51V.51L-.9951.9951Z" fill="#cbc9c1" stroke="none"/>
    <rect x="-.51" y="-.51" width="1.02" height="1.02" fill="#777970" stroke="none"/>
   </g>`
  }).join('')
  return `<g class="clip">${holes}
   <circle class="pixel" data-clip="${row}${i+1}" cx="${x}" cy="${r?11.664:9.936}" r=".7041"/></g>`
 }).join('')).join('')
 return `<svg class="mini-line ${live?'lit':''} ${cable?'connect-art':''}" viewBox="${cable?'-48 -62 96 109':'-48 -48 96 96'}" role="img" aria-label="JumperFree Mini">
 <g class="silhouette">
  <path d="M21.81-42.2v-1.05a.75.75 0 0 1 .75-.75h10.5a.75.75 0 0 1 .75.75v1.05Z" fill="#ed8056" stroke="#ad5332"/>
  <rect x="-42.71" y="-42.2" width="85.42" height="84.4" rx="7.5" fill="#d8d8d4"/>
  <rect x="-41.51" y="-41" width="83.02" height="82" rx="6.3" fill="#ecece8" stroke="#a9aba5" stroke-width=".16"/>
  <rect x="-38.96" y="-38.45" width="77.92" height="76.9" rx="3.75" fill="#969790" stroke="#62635e" stroke-width=".2"/>
  <rect x="-38.56" y="-38.05" width="77.12" height="76.1" rx="3.35" fill="#eeede8" stroke="#babcb5" stroke-width=".13"/>
  <rect x="-37.36" y="-36.85" width="74.72" height="73.7" rx="2.15" fill="#fcfbf8" stroke="none"/>
 </g>
 ${clips}
 ${cable?`<g class="plug"><path d="M0 -72v16" stroke-width="2.3"/><rect x="-3.9" y="-50" width="7.8" height="4.7" rx=".7" fill="#b9bdb7"/><rect x="-5.5" y="-59" width="11" height="10" rx="1.5" fill="#faf9f6"/><path d="M-2 -50.6h4" stroke="#d3623d"/></g>`:''}
 </svg>`
}
function loadingMark(){
 // Four cropped layers use the original artwork, including its exact corner radii.
 return '<div class="loading-mark" role="img" aria-label="JumperFree"><i></i><i></i><i></i><i></i></div>'
}
function agentMark(i){
 const d=['<path d="M9 12l5 4-5 4m8 0h5" fill="none" stroke="white" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>',
  Array.from({length:12},(_,k)=>'<path d="M16 4v12" transform="rotate('+k*30+' 16 16)" stroke="white" stroke-width="2" stroke-linecap="round"/>').join(''),
  '<path d="m6 10 10-6 10 6v12l-10 6-10-6z" fill="white"/><path d="m7 11 9 16V16l9-5Z" fill="#565752"/><path d="M16 16v11l9-6V11Z" fill="#252621"/>',
  '<path d="M10 16h12m-6-6v12" stroke="#6c6d65" stroke-width="2" stroke-linecap="round"/>']
 return '<svg width="34" height="34" viewBox="0 0 32 32" aria-hidden="true"><rect width="32" height="32" rx="10" fill="'+['#4b75aa','#d47854','#40413d','#e4e5dd'][i]+'"/>'+d[i]+'</svg>'
}
