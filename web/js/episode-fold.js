(()=>{const top=document.getElementById('top');const rows=top&&[...top.querySelectorAll('li.fold')];if(!rows||!rows.length)return;const cache={},bad={};
const get=(r,retry)=>{const u=r.querySelector('.epb').dataset.src;if(!u)return Promise.resolve('');if(retry)delete bad[u];return cache[u]||(cache[u]=fetch(u,{credentials:'same-origin'}).then(x=>{if(!x.ok)throw 0;return x.text()}).catch(e=>{delete cache[u];bad[u]=1;throw e}))};
const load=r=>{const b=r.querySelector('.epb'),st=r.querySelector('.eps');if(r.dataset.done||!b.dataset.src)return;st.className='meta eps busy';st.textContent='Loading summaries…';
get(r,1).then(h=>{if(r.dataset.done)return;r.dataset.done='1';st.remove();b.insertAdjacentHTML('beforeend',h)}).catch(()=>{if(b.hidden)return;st.className='meta eps';st.textContent='Could not load the summaries. ';const a=document.createElement('a');a.href=b.dataset.page;a.textContent='Open the episode page';st.append(a,'.')})};
const flip=r=>{const t=r.querySelector('.epc-t'),b=r.querySelector('.epb'),o=t.getAttribute('aria-expanded')!=='true';t.setAttribute('aria-expanded',o);b.hidden=!o;if(o)load(r);else{const st=r.querySelector('.eps');if(st&&!r.dataset.done){st.textContent='';st.className='meta eps'}}};
top.classList.add('js');
top.addEventListener('click',ev=>{const r=ev.target.closest&&ev.target.closest('li.fold');if(!r||!r.querySelector('.epc-t'))return;const t=ev.target;
if(t.closest('.epb,.eps')||t.closest('a,input,select,textarea,[tabindex]')||(String(getSelection())&&!t.closest('.epc-t')))return;flip(r)});
const near=ev=>{const r=ev.target.closest&&ev.target.closest('li.fold'),b=r&&r.querySelector('.epb');if(b&&b.dataset.src&&b.hidden&&!bad[b.dataset.src])get(r).catch(()=>{})};
['pointerover','pointerdown','focusin'].forEach(n=>top.addEventListener(n,near));
const q=rows.filter(r=>r.hasAttribute('data-new')).slice(0,8);const idle=window.requestIdleCallback||(f=>setTimeout(f,300));
const next=()=>{const r=q.shift();if(r)get(r).catch(()=>{}).then(()=>idle(next,{timeout:3000}))};idle(next,{timeout:3000});
})()
