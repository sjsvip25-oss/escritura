'use strict';
(()=>{
 const root=document.documentElement, prefix='escritura-', allowed=['olive','light','dark','oled','blue','pink','auto'];
 const fallback=new Map();const get=k=>{try{return localStorage.getItem(prefix+k)??fallback.get(k)??null}catch(_){return fallback.get(k)??null}};
 const set=(k,v)=>{fallback.set(k,String(v));try{localStorage.setItem(prefix+k,String(v))}catch(_){}};
 const media=matchMedia('(prefers-color-scheme: dark)'), reduced=matchMedia('(prefers-reduced-motion: reduce)');
 const motion=()=>['off','minimal','balanced','full'].includes(get('motion'))?get('motion'):'balanced';
 const theme=()=>allowed.includes(get('theme'))?get('theme'):'light';
 const apply=()=>{const t=theme();root.dataset.theme=t==='auto'?(media.matches?'dark':'light'):t;root.dataset.themePreference=t;root.dataset.density=get('density')==='compact'?'compact':'comfortable';root.dataset.font=['small','large'].includes(get('font'))?get('font'):'normal';root.dataset.nav=get('nav')==='compact'?'compact':'expanded';root.dataset.motionPreference=motion();root.dataset.motion=reduced.matches?'off':motion();root.dataset.reducedMotion=String(reduced.matches);};
 const update=(k,v)=>{set(k,v);apply();document.dispatchEvent(new CustomEvent('escritura:preferences'))};
 media.addEventListener('change',()=>{if(theme()==='auto')apply()});reduced.addEventListener('change',apply);window.addEventListener('storage',e=>{if(e.key?.startsWith(prefix))apply()});apply();
 window.escrituraPreferences={get,set,update,theme,motion,apply};
})();
