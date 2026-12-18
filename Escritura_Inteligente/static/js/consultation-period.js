(function(root){'use strict';
function monthBounds(m){if(!/^[0-9]{4}-(0[1-9]|1[0-2])$/.test(m)||m.startsWith('0000'))throw Error('Mês inválido.');const [y,n]=m.split('-').map(Number);return [m+'-01',m+'-'+[31,y%4===0&&(y%100!==0||y%400===0)?29:28,31,30,31,30,31,31,30,31,30,31][n-1]]}
function validDate(v){if(typeof v!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(v))return false;try{const [a,b]=monthBounds(v.slice(0,7));return v>=a&&v<=b}catch(_){return false}}
function bounds(v){if(!v)return null;v=String(v).trim();if(/^\d{4}-\d{2}$/.test(v))return monthBounds(v);const br=v.match(/^(\d{2}\/\d{2}\/\d{4})\s+(?:até|a)\s+(\d{2}\/\d{2}\/\d{4})$/i);const a=br?br.slice(1).map(x=>x.split('/').reverse().join('-')):v.split('/');if(a.length!==2||!a.every(validDate)||a[0]>a[1])throw Error('Intervalo inválido. Confira as datas inicial e final.');return a}
function valid(v){try{return !!bounds(v)}catch(_){return false}}
function label(v){const b=bounds(v);return b?b.map(d=>d.split('-').reverse().join('/')).join(' a '):'Todos os períodos'}
function fullMonth(v){const b=bounds(v);if(!b)return '';const m=b[0].slice(0,7);return monthBounds(m).every((x,i)=>x===b[i])?m:''}
function key(v){const b=bounds(v);return b?(fullMonth(v)||b.join('/')):''}
// Preserve the legacy parameter so an outdated server fails closed for partial ranges.
// A complete month is compatible with pre-UI.4 servers.
function query(q,v){const b=bounds(v);for(const k of ['competence','date_from','date_to'])q.delete(k);if(b){q.set('competence',key(v));q.set('date_from',b[0]);q.set('date_to',b[1]);}return q}
const api={bounds,validDate,valid,label,fullMonth,key,query};if(typeof module==='object'&&module.exports)module.exports=api;else root.escrituraPeriod=api;
})(typeof window==='undefined'?null:window);