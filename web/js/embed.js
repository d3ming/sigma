(()=>{const dark=()=>{const t=document.documentElement.dataset.theme;return t==='dark'||(t!=='light'&&matchMedia('(prefers-color-scheme:dark)').matches)};
let widgets;function load(){return widgets||(widgets=new Promise((ok,no)=>{if(window.twttr&&window.twttr.widgets)return ok();const s=document.createElement('script');
s.src='https://platform.twitter.com/widgets.js';s.async=true;s.onload=ok;s.onerror=no;document.head.append(s)}))}
const io=new IntersectionObserver(es=>es.forEach(e=>{if(!e.isIntersecting)return;io.unobserve(e.target);const box=e.target,q=document.createElement('blockquote'),a=document.createElement('a');
q.className='twitter-tweet';q.dataset.dnt='true';q.dataset.theme=dark()?'dark':'light';a.href=box.dataset.href;a.className='open';a.textContent='Open on X';q.append(a);
load().then(()=>{box.textContent='';box.append(q);window.twttr.widgets.load(box)}).catch(()=>{})}),{rootMargin:'700px 0px'});
document.querySelectorAll('.embed').forEach(b=>io.observe(b))})()
