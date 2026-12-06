(()=>{const rows=[...document.querySelectorAll('#top>li')],none=document.getElementById('top-none'),bs=[...document.querySelectorAll('.windows button')];
bs.forEach(button=>button.dataset.label=button.textContent);
function cutoff(days){if(!+days)return '';const parts=Object.fromEntries(new Intl.DateTimeFormat('en',{timeZone:'America/Los_Angeles',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(part=>[part.type,part.value]));
return new Date(Date.parse(parts.year+'-'+parts.month+'-'+parts.day+'T00:00:00Z')-(days-1)*864e5).toISOString().slice(0,10)}
let cur='7';function show(days,save){cur=days;const cut=cutoff(days),lens=window.sigmaLens?sigmaLens.get():'';let count=0;
const matches=row=>!lens||(' '+row.dataset.l+' ').includes(' '+lens+' ');
rows.forEach(row=>{const on=(row.dataset.w||row.dataset.d)>=cut&&matches(row);row.hidden=!on;count+=on});none.hidden=count>0;
bs.forEach(button=>{const start=cutoff(button.dataset.w),total=rows.filter(row=>(row.dataset.w||row.dataset.d)>=start&&matches(row)).length;
button.textContent=button.dataset.label+' ('+total+')';button.setAttribute('aria-pressed',String(button.dataset.w===days))});
if(save)try{localStorage.setItem('sigma-window-2',days)}catch(e){}}
bs.forEach(button=>button.addEventListener('click',()=>show(button.dataset.w,1)));let days='7';try{days=localStorage.getItem('sigma-window-2')||days}catch(e){}
document.addEventListener('sigma-lens',()=>show(cur));show(days);
const hash=location.hash.match(/^#d-(\d{4}-\d{2}-\d{2})$/);if(hash){const target=hash[1];show(target>=cutoff('7')?'7':target>=cutoff('30')?'30':target>=cutoff('90')?'90':'0');
const sort=document.querySelector('.sort');sort&&sort._paint&&sort._paint('newest');
const hit=[...document.querySelectorAll('#top>li')].find(row=>!row.hidden&&row.dataset.d<=target);if(hit){hit.classList.add('hit');hit.scrollIntoView()}}})()
