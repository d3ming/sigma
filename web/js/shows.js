(()=>{const bs=[...document.querySelectorAll('.topics button')],secs=[...document.querySelectorAll('[data-sec]')],
on=new Set((new URLSearchParams(location.search).get('topic')||'').split(',').filter(Boolean));
function paint(){bs.forEach(b=>b.setAttribute('aria-pressed',on.has(b.dataset.t)));secs.forEach(s=>s.classList.toggle('topic-off',on.size>0&&!on.has(s.dataset.t)));
const u=new URL(location);on.size?u.searchParams.set('topic',[...on].join(',')):u.searchParams.delete('topic');history.replaceState(null,'',u)}
bs.forEach(b=>b.addEventListener('click',()=>{on.has(b.dataset.t)?on.delete(b.dataset.t):on.add(b.dataset.t);paint()}));paint()})()
