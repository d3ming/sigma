(async()=>{const $=id=>document.getElementById(id),P=new URLSearchParams(location.search),L=()=>window.sigmaLens?sigmaLens.get():'';
let D;try{D=await(await fetch('/find-index.json')).json()}catch(e){$('f-count').textContent='The index did not load. Try again later.';return}
const E=D.eps;E.forEach(e=>{e.h=[e.t,e.s,...e.p.map(p=>D.people[p]||''),...e.c.map(c=>D.companies[c]||''),e.x].join(' ').toLowerCase()});
const MO=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];const byName=m=>Object.entries(m).sort((a,b)=>a[1].localeCompare(b[1]));
function fill(id,pairs){const s=$(id);pairs.forEach(([v,n])=>{const o=document.createElement('option');o.value=v;o.textContent=n;s.append(o)})}
fill('f-topic',Object.entries(D.topics));fill('f-company',byName(D.companies));fill('f-person',byName(D.people));
fill('f-show',[...new Set(E.map(e=>e.s).filter(Boolean))].sort((a,b)=>a.localeCompare(b)).map(s=>[s,s]));
const F={q:'f-q',topic:'f-topic',company:'f-company',person:'f-person',show:'f-show',days:'f-days',min:'f-min',picks:'f-picks'};
for(const[k,id]of Object.entries(F))if(P.has(k))$(id).value=P.get(k);
const STEP=50;let hits=[],n=0;
function row(e){const li=document.createElement('li'),d=document.createElement('div'),h=document.createElement('h3'),a=document.createElement('a'),m=document.createElement('div');
li.className='entry';a.href=e.i;a.textContent=e.t;h.append(a);m.className='meta';
e.l.forEach(l=>{const k=document.createElement('span');k.className='mark '+l;k.textContent=(D.lenses[l]||{}).mark||l;const L=D.lenses[l]||{},t=(L.name||l)+': '+(L.about||'');k.dataset.tip=t;k.setAttribute('aria-label',t);k.setAttribute('role','img');k.tabIndex=0;m.append(k)});
if(e.user_pick){const b=document.createElement('a');b.className='chip';b.href='/find/?picks=1';b.textContent=D.picks_label;m.append(b,' ')}
m.append([e.s,e.d&&(MO[+e.d.slice(5,7)-1]+' '+(+e.d.slice(8))+', '+e.d.slice(0,4))].filter(Boolean).join(' · '));
if(e.r){const b=document.createElement('span');b.className='meter';b.style.setProperty('--n',e.r);b.setAttribute('role','img');const h='Rated '+e.r+' out of 10.';b.dataset.tip=h;b.tabIndex=0;b.setAttribute('aria-label',h);m.prepend(b)}
d.append(h,m);
if(e.c.length){const w=document.createElement('div');w.className='meta';e.c.slice(0,6).forEach(c=>{const x=document.createElement('a');x.className='chip';x.href='/companies/'+encodeURIComponent(c);x.textContent=D.companies[c]||c;w.append(x,' ')});d.append(w)}
li.append(d);return li}
function more(){const out=$('f-out');hits.slice(n,n+STEP).forEach(e=>out.append(row(e)));n=Math.min(n+STEP,hits.length);$('f-more').hidden=n>=hits.length}
function run(){const v=k=>$(F[k]).value,q=v('q').trim().toLowerCase().split(/\s+/).filter(Boolean),l=L(),
cut=+v('days')?new Date(Date.now()-v('days')*864e5).toISOString().slice(0,10):'',min=+v('min');
hits=E.filter(e=>(!v('topic')||e.o.includes(v('topic')))&&(!v('company')||e.c.includes(v('company')))&&(!v('person')||e.p.includes(v('person')))&&
(!v('picks')||e.user_pick)&&(!v('show')||e.s===v('show'))&&(!l||e.l.includes(l))&&e.d>=cut&&(e.r||0)>=min&&q.every(w=>e.h.includes(w)));
n=0;$('f-out').textContent='';more();$('f-count').textContent=hits.length+(hits.length===1?' episode':' episodes');
const u=new URL(location);u.search='';for(const k of Object.keys(F)){const x=v(k);if(x&&x!=='0')u.searchParams.set(k,x)}if(l)u.searchParams.set('lens',l);history.replaceState(null,'',u)}
Object.values(F).forEach(id=>$(id).addEventListener('input',run));$('f-more').addEventListener('click',more);document.addEventListener('sigma-lens',run);run()})()
