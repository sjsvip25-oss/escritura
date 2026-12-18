'use strict';
(function(root){
 const norm=v=>String(v??'').normalize('NFD').replace(/\p{M}/gu,'').toLocaleLowerCase('pt-BR').trim();
 function cents(value){if(typeof value!=='string'||! /^-?\d+\.\d{2}$/.test(value))throw Error('Valor monetário inválido.');return BigInt(value.replace('.',''))}
 function summarize(items){const out={count:items.length,approved:0,open:0,exceptions:0,invalid:0,incoming:0n,outgoing:0n};for(const t of items){try{const n=cents(t.amount_decimal);if(n<0n)out.outgoing-=n;else out.incoming+=n}catch(_){out.invalid++}if(t.status==='approved')out.approved++;else out.open++;if(['blocked','blocked_rule','conflict'].includes(t.status))out.exceptions++}return out}
 function date(v){if(typeof v!=='string')return '';if(/^\d{4}-\d{2}-\d{2}$/.test(v)){const d=new Date(v+'T00:00:00Z');return !Number.isNaN(d.valueOf())&&d.toISOString().slice(0,10)===v?v:''}if(/^\d{2}\/\d{2}\/\d{4}$/.test(v))return date(v.split('/').reverse().join('-'));return ''}
 function validRange(from,to){return (!from||!!date(from))&&(!to||!!date(to))&&(!from||!to||from<=to)}
 function matches(t,{direction='',from='',to=''}={}){if(!validRange(from,to))return false;if(direction){let n;try{n=cents(t.amount_decimal)}catch(_){return false}if(direction==='in'&&n<=0n||direction==='out'&&n>=0n)return false;}const d=date(t.transaction_date);return !(from||to)||!!d&&(!from||d>=from)&&(!to||d<=to)}
 function exportRows(rows,query,status,pairs){const q=norm(query);return rows.filter(r=>(!status||(status==='eligible'&&!r.blocked&&!r.transfer)||(status==='transfer'&&r.transfer&&!r.blocked)||(status==='blocked'&&r.blocked))&&norm([r.original_history,pairs(r),r.filename].join(' ')).includes(q))}
 const api={summarize,matches,validRange,exportRows};if(typeof module==='object'&&module.exports)module.exports=api;else root.escrituraReviewPremium=api;
})(typeof window==='undefined'?null:window);
