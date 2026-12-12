(()=>{
const b=document.getElementById('copy-llm'),status=document.getElementById('copy-status');
if(!b||!status)return;b.hidden=false;
b.addEventListener('click',async()=>{
 const d=b.dataset,lines=['# '+d.title,'Episode ID: '+d.id];
 if(d.transcript)lines.push('Transcript: '+d.transcript);
 else lines.push("Transcript lookup: sigma transcript '"+d.id.replace(/'/g, `'"'"'`)+"' --json");
 if(d.show)lines.push('Show: '+d.show);
 if(d.date)lines.push('Published: '+d.date);
 if(d.source)lines.push('Source: '+d.source);
 if(d.youtube&&d.youtube!==d.source)lines.push('YouTube: '+d.youtube);
 if(d.page)lines.push('Sigma page: '+d.page);
 const context=document.querySelector('[data-episode-context]');
 if(context)lines.push('',context.innerText.trim());
 const take=document.querySelector('[data-episode-take]');
 if(take)lines.push('',take.innerText.trim());
 const sections=document.querySelectorAll('.key-insights,.dense-summary');
 if(sections.length)sections.forEach(s=>{
  lines.push('');
  s.querySelectorAll('h2,summary,h3,p,.meta').forEach(part=>lines.push(part.textContent.trim()));
 });
 else {const claims=document.querySelector('main .claims');if(claims&&claims.innerText.trim())lines.push('','Claims',claims.innerText.trim())}
 const references=document.querySelector('.episode-references');
 if(references){
  lines.push('','## References');
  references.querySelectorAll('li').forEach(item=>{
   lines.push('',item.innerText.trim());
   item.querySelectorAll('a').forEach(link=>lines.push(link.textContent.trim()+': '+link.href));
  });
 }
 try{if(!navigator.clipboard||!navigator.clipboard.writeText)throw new Error();await navigator.clipboard.writeText(lines.join('\n').trim()+'\n');status.textContent='Copied.'}
 catch(e){status.textContent='Copy failed. Select and copy the text on this page.'}
})})();
