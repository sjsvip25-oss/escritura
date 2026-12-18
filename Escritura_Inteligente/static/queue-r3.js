'use strict';
(()=>{
 const $=id=>document.getElementById(id),status=$('queue-status'),body=$('queue-rows');let busy=false;
 const labels={queued:'Na fila',running:'Em processamento',completed:'Extração concluída',failed:'Falhou',uploaded:'Enviado',processing:'Processando',reconciled:'Conciliado',review_required:'Revisão necessária',incomplete:'Incompleto'};
 const errors={interrupted_limit:'Limite de retomadas atingido',extraction_failed:'Extração falhou; confira o documento',access_or_conflict:'Acesso ou estado do documento alterado',invalid_request:'Parâmetros inválidos',processing_error:'Erro interno de processamento'};
 const cell=(row,text)=>{const td=document.createElement('td');td.textContent=text;row.append(td);return td};
 async function refresh(){if(busy)return;busy=true;$('queue-refresh').disabled=true;try{
  const response=await fetch('/api/queue/jobs',{headers:{'X-Escritura':'1'},cache:'no-store'});
  if(response.status===401){location.href='/login';return}if(!response.ok)throw Error('Não foi possível consultar a fila.');
  const rows=await response.json();if(!Array.isArray(rows))throw Error('Resposta inválida.');const frag=document.createDocumentFragment();
  for(const job of rows){const tr=document.createElement('tr'),td=cell(tr,'');const a=document.createElement('a');a.textContent=job.document_name||job.document_id;a.href='/ai-recovery?'+new URLSearchParams({company:job.company_id,bank:job.bank_id,document:job.document_id});td.append(a);cell(tr,labels[job.status]||job.status);cell(tr,labels[job.document_status]||job.document_status||'—');cell(tr,String(job.attempts));cell(tr,new Date(job.updated_at).toLocaleString('pt-BR'));cell(tr,errors[job.error_code]||'—');frag.append(tr)}
  body.replaceChildren(frag);const active=rows.filter(j=>['queued','running'].includes(j.status)).length;status.textContent=rows.length?`${rows.length} trabalho(s) listado(s) · ${active} ativo(s)`:'Nenhum trabalho disponível neste contexto.';
 }catch(e){body.replaceChildren();status.textContent=e.message||'Falha na consulta.'}finally{busy=false;$('queue-refresh').disabled=false}}
 $('queue-refresh').onclick=refresh;setInterval(()=>{if($('queue-auto').checked&&!document.hidden)refresh()},3000);refresh();
})();
