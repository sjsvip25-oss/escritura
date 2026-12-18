'use strict';
const form=document.getElementById('login-form'), error=document.getElementById('login-error'), submit=document.getElementById('login-submit');
const userField=document.getElementById('username'), passField=document.getElementById('password');
const toggle=document.getElementById('password-toggle'), label=document.getElementById('submit-label'), caps=document.getElementById('caps-warning'), theme=document.getElementById('login-theme');
function hidePassword(){passField.type='password';toggle.setAttribute('aria-pressed','false');toggle.setAttribute('aria-label','Mostrar senha');}
toggle.addEventListener('click',()=>{if(passField.type==='password'){passField.type='text';toggle.setAttribute('aria-pressed','true');toggle.setAttribute('aria-label','Ocultar senha');}else hidePassword();});
for(const event of ['keydown','keyup'])passField.addEventListener(event,e=>{caps.hidden=!e.getModifierState('CapsLock');});
passField.addEventListener('blur',()=>{caps.hidden=true;});
if(window.escrituraPreferences){const syncTheme=()=>{theme.value=window.escrituraPreferences.theme();};syncTheme();theme.addEventListener('change',()=>window.escrituraPreferences.update('theme',theme.value));document.addEventListener('escritura:preferences',syncTheme);window.addEventListener('storage',syncTheme);}else theme.disabled=true;
form.addEventListener('submit',async e=>{
 e.preventDefault();if(submit.disabled)return;
 error.hidden=true;submit.disabled=true;toggle.disabled=true;form.setAttribute('aria-busy','true');label.textContent='Entrando…';hidePassword();caps.hidden=true;
 try{
  const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json','X-Escritura':'1'},body:JSON.stringify({username:userField.value,password:passField.value,mfa_code:document.getElementById('mfa-code')?.value.trim()})});
  if(!r.ok){let d={};try{d=await r.json();}catch(_){}throw Error(typeof d.detail==='string'?d.detail:'Não foi possível entrar. Tente novamente.');}
  location.replace('/');
 }catch(e){error.textContent=e instanceof TypeError?'Não foi possível conectar ao Escritura. Verifique a conexão e tente novamente.':e.message;error.hidden=false;passField.value='';passField.focus();}
 finally{submit.disabled=false;toggle.disabled=false;form.removeAttribute('aria-busy');label.textContent='Entrar no Escritura';}
});
