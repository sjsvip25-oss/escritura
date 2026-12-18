'use strict';
(()=>{
 const root=document.documentElement;const {el,button}=window.escrituraNavigation;
 const busy=new Map(),timeouts=new WeakMap();let region,theme=root.dataset.theme,themeTimer,queued=false;
 const visible=n=>n.isConnected&&!n.closest('[hidden]')&&n.getClientRects().length>0;
 function updateBusy(n){const active=n.getAttribute('aria-busy')==='true';let entry=busy.get(n);if(!active||!n.isConnected){if(entry){entry.indicator.remove();entry.skeleton?.remove();busy.delete(n)}return}if(entry)return;
  // Only explicit busy states; never infer successful completion or invent percentages.
  const indicator=el('div','ui-busy-indicator');indicator.setAttribute('role','status');indicator.append(el('span','ui-busy-dot'),el('span','','Carregando informações…'));indicator.firstChild.setAttribute('aria-hidden','true');n.before(indicator);entry={indicator};busy.set(n,entry);
  if(n.id==='view'&&!n.children.length){const skeleton=el('div','ui-skeleton');skeleton.setAttribute('aria-hidden','true');for(let i=0;i<3;i++)skeleton.append(el('span'));indicator.after(skeleton);entry.skeleton=skeleton}
 }
 function scan(){queued=false;for(const n of [...busy.keys()]){updateBusy(n);if(n.children.length&&busy.get(n)?.skeleton){busy.get(n).skeleton.remove();busy.get(n).skeleton=null}}for(const n of document.querySelectorAll('#view[aria-busy],#fp-data[aria-busy],#login-form[aria-busy]'))updateBusy(n);
 for(const n of document.querySelectorAll('.fp-empty,.empty-state'))n.classList.add('ui-empty-decoration');}
 function schedule(){if(!queued){queued=true;requestAnimationFrame(scan)}}
 function notice(e){const {source,message}=e.detail||{};if(!source||!message||(document.getElementById('accounting-notice')&&source.matches('#message,#error,.accounting-notice'))||!visible(source)||document.querySelector('dialog[open]'))return;const critical=source.matches('[role=alert],#error,#fp-error,#ex-error');if(!region||!region.isConnected){region=el('div','ui-toast-region');region.setAttribute('aria-label','Avisos rápidos');document.body.append(region)}const item=el('div','ui-toast'+(critical?' ui-toast-alert':''));const p=el('p','',message.slice(0,240));const close=button('Fechar',()=>remove(item));close.setAttribute('aria-label','Dispensar aviso');item.append(p,close);region.append(item);while(region.children.length>3)remove(region.firstElementChild);if(!critical)timeouts.set(item,setTimeout(()=>remove(item),7000));}
 function remove(item){clearTimeout(timeouts.get(item));item.remove();if(region&&!region.children.length){region.remove();region=null}}
 function enter(n){if(!n)return;n.classList.remove('ui-page-enter');requestAnimationFrame(()=>{if(n.isConnected)n.classList.add('ui-page-enter')})}
 function mount(){const host=document.querySelector('.content')||document.querySelector('.login-main');if(!host)return;for(const [id,title] of Object.entries({'menu-toggle':'Expandir ou recolher a navegação lateral','ui-search':'Pesquisar módulos (Ctrl+K)','ui-preferences':'Personalizar tema, fonte, densidade e movimento','ui-notices':'Consultar avisos desta página','shell-logout':'Encerrar a sessão atual'})){const n=document.getElementById(id);if(n)n.title=title}enter(host);document.addEventListener('escritura:navigate',()=>enter(document.getElementById('view')));document.addEventListener('escritura:notice',notice);
 document.addEventListener('escritura:preferences',()=>{if(root.dataset.theme===theme)return;theme=root.dataset.theme;document.body.classList.add('ui-theme-transition');clearTimeout(themeTimer);themeTimer=setTimeout(()=>document.body.classList.remove('ui-theme-transition'),280)});
 host.addEventListener('change',e=>{const row=e.target.closest('tbody tr');if(!row||!e.target.matches('input,select,textarea'))return;row.classList.remove('ui-edited');requestAnimationFrame(()=>{if(row.isConnected)row.classList.add('ui-edited')})});
 new MutationObserver(records=>{if(records.some(r=>r.type==='attributes'||[...r.addedNodes,...r.removedNodes].some(n=>n.nodeType===1)))schedule()}).observe(host,{subtree:true,childList:true,attributes:true,attributeFilter:['aria-busy']});scan();}
 window.escrituraMotion={mount};
})();
