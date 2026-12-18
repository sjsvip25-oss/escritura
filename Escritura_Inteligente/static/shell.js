'use strict';
(()=>{
 const root=document.documentElement,P=window.escrituraPreferences,N=window.escrituraNavigation;
 const picker=document.getElementById('theme-select'),density=document.getElementById('density');
 function sync(){if(picker){picker.value=P.theme()}if(density)density.checked=root.dataset.density==='compact'}
 if(picker){picker.replaceChildren();for(const [v,t] of [['olive','Verde oliva'],['light','Claro'],['dark','Escuro'],['oled','OLED'],['blue','Azul'],['pink','Rosa'],['auto','Automático']]){const o=document.createElement('option');o.value=v;o.textContent=t;picker.append(o)}picker.onchange=()=>P.update('theme',picker.value)}if(density)density.onchange=()=>P.update('density',density.checked?'compact':'comfortable');sync();document.addEventListener('escritura:preferences',sync);
 const nav=document.getElementById('side-nav'),toggle=document.getElementById('menu-toggle'),mobile=matchMedia('(max-width:780px)');
 function toggleState(){if(toggle){const open=mobile.matches?nav.classList.contains('open'):root.dataset.nav!=='compact';toggle.setAttribute('aria-expanded',String(open));toggle.setAttribute('aria-label',open?'Recolher menu':'Expandir menu')}}
 if(nav&&toggle){toggle.onclick=()=>{if(mobile.matches)nav.classList.toggle('open');else P.update('nav',root.dataset.nav==='compact'?'expanded':'compact');toggleState()};nav.addEventListener('click',e=>{if(mobile.matches&&e.target.closest('.nav-item')){nav.classList.remove('open');toggleState()}});mobile.addEventListener('change',toggleState);document.addEventListener('escritura:preferences',toggleState);toggleState()}
 const signout=document.getElementById('shell-logout');if(signout)signout.onclick=async()=>{signout.disabled=true;try{const r=await fetch('/api/logout',{method:'POST',headers:{'X-Escritura':'1'}});if(!r.ok)throw Error();location.replace('/login')}catch(_){alert('Não foi possível sair. Tente novamente.');signout.disabled=false}};
 window.escrituraContext={preferredCompany:()=>new URLSearchParams(location.search).get('company')||P.get('company'),document:()=>new URLSearchParams(location.search).get('document')};
 const version=document.getElementById('product-version');
 if(version)fetch('/static/product.json',{cache:'no-store'}).then(r=>{if(!r.ok)throw Error();return r.json()}).then(p=>{version.textContent=`${p.name} · ${p.version}`}).catch(()=>{version.textContent='Versão indisponível'});

 function desktopShell(){
  if(!nav)return;
  const {el,icon,button,dialog}=N, header=document.querySelector('.glass-header'),bar=document.querySelector('.account-bar');
  if(!header||!bar)return;
  const brand=header.querySelector('.brand');
  if(brand){const home=el('div','desktop-brand');home.append(brand);nav.prepend(home);}
  if(toggle){toggle.replaceChildren(icon('sidebar'));toggle.title='Alternar barra lateral';}
  const actions=bar.querySelector('.ui-header-actions');
  if(actions){
   const icons={'ui-search':'search','ui-preferences':'settings','ui-notices':'bell'};
   for(const b of actions.querySelectorAll('button')){b.prepend(icon(icons[b.id]||'file'));b.title=b.textContent.trim();}
   const search=document.getElementById('ui-search');if(search)header.querySelector('.brand-wrap')?.append(search);

  }
  const account=el('details','desktop-profile'),summary=el('summary','desktop-avatar','U');summary.title='Menu da conta';summary.setAttribute('aria-label','Menu da conta');const menu=el('div','desktop-profile-menu');account.append(summary,menu);bar.append(account);
  const user=document.getElementById('current-user');if(user)menu.append(user);
  for(const id of ['change-password','logout','shell-logout']){const control=document.getElementById(id);if(control)menu.append(control)}
  const themeControl=document.getElementById('ui-preferences');if(themeControl)themeControl.remove();const pref=button('Preferências',()=>{account.open=false;window.escrituraComponents.openPreferences()});menu.prepend(pref);
  const security=el('a','button secondary','Segurança da conta');security.href='/static/security-r2.html';menu.append(security);const help=el('a','button secondary','Central de ajuda');help.href='/?view=help';menu.append(help);
  fetch('/api/me',{headers:{'X-Escritura':'1'}}).then(r=>r.ok?r.json():null).then(u=>{if(!u?.username)return;summary.textContent=u.username.slice(0,2).toUpperCase();if(!user)menu.prepend(el('span','desktop-user',u.username));}).catch(()=>{});
  document.addEventListener('click',e=>{if(account.open&&!account.contains(e.target))account.open=false});document.addEventListener('keydown',e=>{if(e.key==='Escape'&&account.open){account.open=false;summary.focus()}});
  const content=document.querySelector('.workspace-main>.content');if(content){const title=content.querySelector('h1');if(title&&!title.closest('.top'))title.classList.add('desktop-page-title');}
 }
 N.mount();window.escrituraComponents.mount();desktopShell();window.escrituraTables.mount();window.escrituraMotion?.mount();
})();
