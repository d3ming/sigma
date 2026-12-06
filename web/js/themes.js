(()=>{const P='sigma-read:',get=k=>{try{return localStorage.getItem(P+k)==='1'}catch(e){return false}},
put=(k,v)=>{try{v?localStorage.setItem(P+k,'1'):localStorage.removeItem(P+k)}catch(e){}};
const mark=(t,v)=>{t.classList.toggle('read',v);t.querySelector('.done').setAttribute('aria-pressed',v)};
document.querySelectorAll('.theme[data-key]').forEach(t=>{mark(t,get(t.dataset.key));t.querySelector('.done').addEventListener('click',()=>{
const v=!t.classList.contains('read');mark(t,v);put(t.dataset.key,v);if(!v)return;
const all=[...document.querySelectorAll('.theme[data-key]')].filter(x=>x.offsetParent),n=all.slice(all.indexOf(t)+1).find(x=>!x.classList.contains('read'));
(n||t).scrollIntoView({behavior:'smooth',block:'start'})})});
const open=h=>{const e=h&&document.getElementById(h.slice(1));const d=e&&e.closest('details');if(d)d.open=true};
document.addEventListener('click',e=>{const a=e.target.closest('a.cite');if(a)open(a.hash)});open(location.hash)})()
