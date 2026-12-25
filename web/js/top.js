(()=>{const rows=[...document.querySelectorAll('#top>li')],none=document.getElementById('top-none'),bs=[...document.querySelectorAll('.windows button')],fs=[...document.querySelectorAll('.topfilter button')];
bs.forEach(button=>button.dataset.label=button.textContent);
function cutoff(days){if(!+days)return '';const parts=Object.fromEntries(new Intl.DateTimeFormat('en',{timeZone:'America/Los_Angeles',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(part=>[part.type,part.value]));
return new Date(Date.parse(parts.year+'-'+parts.month+'-'+parts.day+'T00:00:00Z')-(days-1)*864e5).toISOString().slice(0,10)}
let cur='7',topOnly=true;
const matches=row=>!topOnly||+row.dataset.s>=7;
function show(days,save){cur=days;const cut=cutoff(days);let count=0;
rows.forEach(row=>{const on=row.dataset.d>=cut&&matches(row);row.hidden=!on;count+=on});none.hidden=count>0;
bs.forEach(button=>{const start=cutoff(button.dataset.w),total=rows.filter(row=>row.dataset.d>=start&&matches(row)).length;
button.textContent=button.dataset.label+' ('+total+')';button.setAttribute('aria-pressed',String(button.dataset.w===days))});
if(save)try{localStorage.setItem('sigma-window-2',days)}catch(e){}}
function setTop(on){topOnly=on;fs.forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.f==='top')===on)));show(cur)}
bs.forEach(button=>button.addEventListener('click',()=>show(button.dataset.w,1)));
fs.forEach(button=>button.addEventListener('click',()=>setTop(button.dataset.f==='top')));
let days='7';try{days=localStorage.getItem('sigma-window-2')||days}catch(e){}
show(days);
const hash=location.hash.match(/^#d-(\d{4}-\d{2}-\d{2})$/);if(hash){const target=hash[1];setTop(false);show(target>=cutoff('7')?'7':target>=cutoff('30')?'30':target>=cutoff('90')?'90':'0');
const sort=document.querySelector('.sort');sort&&sort._paint&&sort._paint('newest');
const hit=[...document.querySelectorAll('#top>li')].find(row=>!row.hidden&&row.dataset.d<=target);if(hit){hit.classList.add('hit');hit.scrollIntoView()}}})()
