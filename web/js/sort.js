(()=>{const g=document.querySelector('.sort'),ol=g&&document.getElementById(g.dataset.list);if(!ol)return;
const K='sigma-sort-'+(g.dataset.key||g.dataset.list),bs=[...g.querySelectorAll('button')],rows=[...ol.children];rows.forEach((r,i)=>r.dataset.i=i);
function paint(s,save){bs.forEach(b=>b.setAttribute('aria-pressed',b.dataset.s===s));
rows.slice().sort((a,b)=>(s==='rating'?b.dataset.s-a.dataset.s:(a.dataset.published||a.dataset.d)<(b.dataset.published||b.dataset.d)?1:(a.dataset.published||a.dataset.d)>(b.dataset.published||b.dataset.d)?-1:0)||a.dataset.i-b.dataset.i).forEach(r=>ol.append(r));
if(save)try{localStorage.setItem(K,s)}catch(e){}}
g._paint=paint;bs.forEach(b=>b.addEventListener('click',()=>paint(b.dataset.s,1)));let s=g.dataset.default;try{const v=localStorage.getItem(K);if(v==='rating'||v==='newest')s=v}catch(e){}
g.hidden=false;paint(s)})()
