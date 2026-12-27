(()=>{
const link=document.querySelector('.copy-page a'),status=document.querySelector('.copy-page [role=status]');
if(!link||!status)return;
const b=document.createElement('button');b.type='button';b.textContent=link.textContent;link.replaceWith(b);
const text=()=>fetch(link.href).then(r=>{if(!r.ok)throw new Error();return r.text()});
const say=m=>{status.textContent='';requestAnimationFrame(()=>{status.textContent=m})};
b.addEventListener('click',async()=>{
 const got=text();got.catch(()=>{});
 try{
  if(window.ClipboardItem&&navigator.clipboard&&navigator.clipboard.write)
   await navigator.clipboard.write([new ClipboardItem({'text/plain':got.then(t=>new Blob([t],{type:'text/plain'}))})]);
  else await navigator.clipboard.writeText(await got);
  say('Copied');
 }catch(_){
  let t;try{t=await got}catch(_){say('Could not load the text. Check your connection and try again.');return}
  let box=document.querySelector('.copy-page+textarea');
  if(!box){box=document.createElement('textarea');box.readOnly=true;box.setAttribute('aria-label','Page as Markdown');b.parentNode.after(box)}
  box.value=t;box.focus();box.select();
  let ok=false;try{ok=document.execCommand('copy')}catch(_){}
  if(ok){box.remove();b.focus();say('Copied')}else say('Your browser blocked copying. The text is selected below: copy it from there.');
 }
});
})();
