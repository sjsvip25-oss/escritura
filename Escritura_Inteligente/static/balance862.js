'use strict';
(()=>{
 const get=id=>document.getElementById(id), prefix='b862-', g=s=>get(prefix+s), host=g('results'), msg=g('msg');
 const ctx=()=>({company:get('company').value,chart:get('chart').value}), key=()=>JSON.stringify(ctx());
 const base=()=>{const {company,chart}=ctx();if(!company||!chart)throw Error('Selecione empresa e plano ativo.');return ['/api/companies/'+encodeURIComponent(company)+'/balances862/', '?chart='+encodeURIComponent(chart)]};
 const url=kind=>{const [a,b]=base();return a+kind+b};
 let edit=null, generation=0, busy=false, scope=key();
 const clear=()=>{edit=null;for(const k of ['alias','code','reason'])g(k).value='';g('direction').value='out';g('confirm').checked=false;g('alias').readOnly=false;g('direction').disabled=false;g('edit').textContent='Nova associação (sem substituir registro existente).';g('revoke').disabled=true;};
 const invalidate=()=>{generation++;scope=key();clear();host.replaceChildren();msg.textContent='Selecione a empresa e o plano ativo; atualize a lista.'};
 get('company').addEventListener('change',invalidate);get('chart').addEventListener('change',invalidate);
 function checkScope(){if(scope!==key())invalidate()}
 function select(r){checkScope();edit=r;g('alias').value=r.alias;g('direction').value=r.direction;g('code').value=r.code;g('reason').value='';g('confirm').checked=false;g('alias').readOnly=true;g('direction').disabled=true;g('edit').textContent='Editando revisão '+r.revision+' · '+(r.active?'Ativa':'Revogada')+' · '+r.name;g('revoke').disabled=!r.active;}
 async function run(fn){if(busy)return;checkScope();busy=true;const token=++generation,k=key(),valid=()=>token===generation&&k===key();const buttons=[...g('panel').querySelectorAll('button')];buttons.forEach(x=>x.disabled=true);msg.textContent='Processando…';try{await fn(valid)}catch(e){if(valid())msg.textContent=e.message}finally{busy=false;buttons.forEach(x=>x.disabled=false);g('revoke').disabled=!edit?.active;}}
 async function list(valid){const rows=await api(url('aliases'));if(!valid())return;host.replaceChildren(el('p',rows.length+' associações. Exibindo até 500.'),table(['Nome no extrato','Sentido','Conta','Situação','Revisão','Responsável','Ação'],rows.slice(0,500).map(r=>[r.alias,r.direction==='out'?'Saída':'Entrada',r.code+' · '+r.name,r.active?'Ativa':'Revogada',r.revision,r.actor,actionButton('Editar',()=>{if(!busy&&valid())select(r)})])));msg.textContent='Lista atualizada.'}
 g('list').onclick=()=>run(list);
 g('history').onclick=()=>run(async valid=>{const rows=await api(url('history'));if(!valid())return;host.replaceChildren(el('p','Últimas '+rows.length+' alterações do plano selecionado.'),table(['Data','Nome','Sentido','Conta anterior','Conta atual','Situação','Revisão','Responsável','Justificativa'],rows.map(r=>[r.at,r.alias,r.direction==='out'?'Saída':'Entrada',r.before?.code||'—',r.code,r.active?'Ativa':'Revogada',r.revision,r.actor,r.reason])));msg.textContent='Histórico carregado.'});
 const change=action=>run(async valid=>{if(action==='revoke'&&!edit?.active)throw Error('Selecione uma associação ativa.');if(!g('confirm').checked)throw Error('Confirme a identidade e a alteração.');const r=await api(url('aliases'),'POST',{action,alias:g('alias').value,direction:g('direction').value,code:g('code').value.trim(),reason:g('reason').value,revision:edit?.revision||0,confirmed:true});if(!valid())return;clear();window.dispatchEvent(new Event('balance862-changed'));await list(valid);if(valid())msg.textContent=(r.active?'Associação registrada':'Associação revogada')+' · revisão '+r.revision+'. Execute novamente a simulação.';});
 g('save').onclick=()=>change('save');g('revoke').onclick=()=>change('revoke');g('clear').onclick=()=>{checkScope();clear()};
 window.addEventListener('balance862-draft',e=>{if(busy)return;checkScope();const r=e.detail;if(r.company!==ctx().company||r.chart!==ctx().chart)return;clear();g('alias').value=r.alias;g('direction').value=r.direction;g('code').value=r.code;g('msg').textContent='Rascunho preenchido. Confira o código e confirme a identidade; para alterar uma associação existente, use a lista.';g('alias').focus()});
 clear();
})();
