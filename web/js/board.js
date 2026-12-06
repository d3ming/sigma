(()=>{const list=document.getElementById('board'),buttons=[...document.querySelectorAll('[data-o]')];if(!list)return;
const rows=[...list.children];buttons.forEach(button=>button.addEventListener('click',()=>{const order=button.dataset.o;
rows.slice().sort((a,b)=>(order==='bull'?+b.dataset.net-a.dataset.net:order==='bear'?+a.dataset.net-b.dataset.net:+b.dataset.voices-a.dataset.voices)).forEach(row=>list.append(row));
buttons.forEach(other=>other.setAttribute('aria-pressed',String(other===button)))}))})()
