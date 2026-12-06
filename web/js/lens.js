(()=>{const K='sigma-lens',bs=[...document.querySelectorAll('.lensbar button')],ok=new Set(bs.map(b=>b.dataset.lens));
function get(){let l=new URLSearchParams(location.search).get('lens');if(l===null)try{l=localStorage.getItem(K)}catch(e){}return ok.has(l)?l:ok.has('')?'':bs[0].dataset.lens}
function paint(l){const r=document.documentElement;l?r.dataset.lens=l:delete r.dataset.lens;bs.forEach(b=>b.setAttribute('aria-pressed',b.dataset.lens===l));
document.querySelectorAll('.lf').forEach(x=>x.classList.toggle('lens-off',!!l&&!(' '+x.dataset.l+' ').includes(' '+l+' ')));
document.querySelectorAll('[data-sec]').forEach(x=>x.classList.toggle('lens-off',!x.querySelector('.lf:not(.lens-off)')));
document.dispatchEvent(new CustomEvent('sigma-lens',{detail:l}))}
window.sigmaLens={get,set(l){try{l?localStorage.setItem(K,l):localStorage.removeItem(K)}catch(e){}
const u=new URL(location);if(u.searchParams.has('lens')){l?u.searchParams.set('lens',l):u.searchParams.delete('lens');history.replaceState(null,'',u)}paint(l)}};
bs.forEach(b=>b.addEventListener('click',()=>sigmaLens.set(b.dataset.lens)));
document.readyState==='loading'?document.addEventListener('DOMContentLoaded',()=>paint(get())):paint(get())})()
