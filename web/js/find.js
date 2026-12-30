(async()=>{const $=id=>document.getElementById(id),P=new URLSearchParams(location.search);
let D;try{D=await(await fetch('/find-index.json')).json()}catch(e){$('f-count').textContent='The index did not load. Try again later.';return}
const E=D.eps;E.forEach(e=>{e.h=[e.t,e.s,...e.p.map(p=>D.people[p]||''),...e.c.map(c=>D.companies[c]||''),e.x].join(' ').toLowerCase()});
const MO=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];const byName=m=>Object.entries(m).sort((a,b)=>a[1].localeCompare(b[1]));
function fill(id,pairs){const s=$(id);pairs.forEach(([v,n])=>{const o=document.createElement('option');o.value=v;o.textContent=n;s.append(o)})}
fill('f-topic',Object.entries(D.topics));fill('f-company',byName(D.companies));fill('f-person',byName(D.people));
fill('f-show',[...new Set(E.map(e=>e.s).filter(Boolean))].sort((a,b)=>a.localeCompare(b)).map(s=>[s,s]));
const F={q:'f-q',topic:'f-topic',company:'f-company',person:'f-person',show:'f-show',days:'f-days',min:'f-min',picks:'f-picks'};
for(const[k,id]of Object.entries(F))if(P.has(k))$(id).value=P.get(k);
const narrow = matchMedia('(max-width: 760px)');
const showFilters = () => {
  const active = ['topic', 'company', 'person', 'show', 'days', 'min'].some(key => {
    const value = $(F[key]).value;
    return value && value !== '0';
  });
  $('f-filters').open = !narrow.matches || active;
};
showFilters();
narrow.addEventListener('change', showFilters);
const STEP=50;let hits=[],n=0;
let saved={};try{saved=history.state||{}}catch(e){}
const restoreShown=+saved.shown||0,restoreScroll=+saved.scroll||0;
if('scrollRestoration' in history)history.scrollRestoration='manual';
const saveState=()=>{try{history.replaceState({shown:n,scroll:Math.round(window.scrollY)},'',location.href)}catch(e){}};
function pacDay(when){const parts=Object.fromEntries(new Intl.DateTimeFormat('en',{timeZone:'America/Los_Angeles',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(when).map(part=>[part.type,part.value]));return parts.year+'-'+parts.month+'-'+parts.day}
function pacCut(days){if(!+days)return'';return new Date(Date.parse(pacDay(new Date())+'T00:00:00Z')-(days-1)*864e5).toISOString().slice(0,10)}
const human=d=>MO[+d.slice(5,7)-1]+' '+(+d.slice(8))+', '+d.slice(0,4);
const desc=(a,b)=>a<b?1:a>b?-1:0;
function row(e) {
  const li = document.createElement('li');
  li.className = 'entry';
  if (e.d) {
    const time = document.createElement('time');
    time.className = 'entry-date';
    time.dateTime = e.d;
    time.textContent = human(e.d);
    li.append(time);
  }
  const body = document.createElement('div');
  body.className = 'entry-content';
  const heading = document.createElement('h3');
  const title = document.createElement('a');
  title.href = e.i;
  title.textContent = e.t;
  heading.append(title);
  body.append(heading);
  const meta = document.createElement('div');
  meta.className = 'meta';
  for (const lens of e.l) {
    const mark = document.createElement('span');
    const info = D.lenses[lens] || {};
    mark.className = 'mark ' + lens;
    mark.textContent = info.mark || lens;
    mark.dataset.tip = (info.name || lens) + ': ' + (info.about || '');
    mark.setAttribute('aria-label', mark.dataset.tip);
    mark.setAttribute('role', 'img');
    mark.tabIndex = 0;
    meta.append(mark);
  }
  if (e.s) meta.append(e.s, ' ');
  if (e.user_pick) {
    const pick = document.createElement('a');
    pick.className = 'chip';
    pick.href = '/find/?picks=1';
    pick.textContent = D.picks_label;
    meta.append(pick, ' ');
  }
  if ($(F.picks).value && e.picked_at) {
    meta.append('Picked ' + human(e.picked_at.length > 10 ? pacDay(new Date(e.picked_at)) : e.picked_at), ' ');
  }
  for (const company of e.c.slice(0, 6)) {
    const link = document.createElement('a');
    link.className = 'chip';
    link.href = '/companies/' + encodeURIComponent(company);
    link.textContent = D.companies[company] || company;
    meta.append(link, ' ');
  }
  body.append(meta);
  li.append(body);
  if (e.r) {
    const rating = document.createElement('div');
    rating.className = 'entry-rating';
    const meter = document.createElement('span');
    meter.className = 'meter';
    meter.setAttribute('role', 'img');
    meter.dataset.tip = 'Rated ' + e.r + ' out of 10.';
    meter.tabIndex = 0;
    meter.setAttribute('aria-label', meter.dataset.tip);
    const value = document.createElement('b');
    value.textContent = e.r;
    meter.append(value, '/10');
    rating.append(meter);
    li.append(rating);
  }
  return li;
}
function more(){const out=$('f-out');hits.slice(n,n+STEP).forEach(e=>out.append(row(e)));n=Math.min(n+STEP,hits.length);$('f-more').hidden=n>=hits.length;saveState()}
function run(){const v=k=>$(F[k]).value,q=v('q').trim().toLowerCase().split(/\s+/).filter(Boolean),
cut=pacCut(v('days')),min=+v('min');
hits=E.filter(e=>(!v('topic')||e.o.includes(v('topic')))&&(!v('company')||e.c.includes(v('company')))&&(!v('person')||e.p.includes(v('person')))&&
(!v('picks')||e.user_pick)&&(!v('show')||e.s===v('show'))&&e.d>=cut&&(e.r||0)>=min&&q.every(w=>e.h.includes(w)));
if(v('picks'))hits.sort((a,b)=>desc(a.picked_at||a.d,b.picked_at||b.d)||desc(a.d,b.d)||a.t.localeCompare(b.t));
$('f-empty').hidden=hits.length>0;
n=0;$('f-out').textContent='';more();$('f-count').textContent=hits.length+(hits.length===1?' episode':' episodes');
const u=new URL(location);u.search='';for(const k of Object.keys(F)){const x=v(k);if(x&&x!=='0')u.searchParams.set(k,x)}history.replaceState({shown:n,scroll:Math.round(window.scrollY)},'',u)}
Object.values(F).forEach(id=>$(id).addEventListener('input',run));$('f-more').addEventListener('click',more);
$('f-out').addEventListener('click',e=>{if(e.target.closest('a'))saveState()});
let ticking=false;addEventListener('scroll',()=>{if(ticking)return;ticking=true;requestAnimationFrame(()=>{ticking=false;saveState()})},{passive:true});
addEventListener('pageshow',()=>{const s=history.state;if(!s)return;while(+s.shown>n&&n<hits.length)more();if(+s.scroll>0){window.scrollTo(0,+s.scroll);requestAnimationFrame(()=>window.scrollTo(0,+s.scroll))}});
run();
while(restoreShown>n&&n<hits.length)more();
if(restoreScroll>0){window.scrollTo(0,restoreScroll);requestAnimationFrame(()=>window.scrollTo(0,restoreScroll))}})()
