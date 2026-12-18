'use strict';
/* SONE SOURCE WATERMARK | Escritura 2.0 | UI.5.2 Dashboard insights */
/* Presentation only. Never grants permissions or marks a period ready for export. */
(function(root){
  const count=value=>{const n=Number(value);return Number.isFinite(n)&&n>0?Math.trunc(n):0};
  function state(t={}){
    const docs=count(t.documents), reconciled=count(t.reconciled), attention=count(t.attention), processing=count(t.processing), pending=count(t.pending), approved=count(t.approved);
    const total=pending+approved;
    const countLabel=(n,s)=>`${n.toLocaleString('pt-BR')} ${s}`;
    const next= !docs ? {kind:'import',title:'Importe o primeiro extrato',detail:'Nenhum documento bancário registrado neste recorte.'} : attention ? {kind:'queue',title:'Confira as exceções dos extratos',detail:countLabel(attention,'documento(s) exigem atenção.')} : processing ? {kind:'queue',title:'Acompanhe o processamento',detail:countLabel(processing,'documento(s) enviados ou em processamento.')} : docs!==reconciled ? {kind:'queue',title:'Confira o estado dos documentos',detail:'Nem todos os documentos estão conciliados.'} : pending ? {kind:'queue',title:'Revise as movimentações pendentes',detail:countLabel(pending,'movimentação(ões) conciliadas ainda sem aprovação.')} : {kind:'queue',title:'Confira o histórico e a competência',detail:'Os totais registrados não comprovam que a competência está completa ou pronta para exportar.'};
    return {next,total,ratio:total?Math.floor(approved*100/total):null,steps:[
      ['Importar',docs?countLabel(docs,'registrado(s)'):'Não iniciada',docs?'recorded':'idle'],
      ['Processar',processing?countLabel(processing,'na fila / processo'):docs?'Consultar documentos':'Não iniciada',processing?'pending':'idle'],
      ['Conciliar',countLabel(reconciled,'conciliado(s)'),attention?'attention':docs&&docs===reconciled?'recorded':'idle'],
      ['Classificar','Consultar revisão','idle'],
      ['Aprovar',total?`${approved.toLocaleString('pt-BR')} de ${total.toLocaleString('pt-BR')}`:'Sem dados conciliados',pending?'pending':total?'recorded':'idle'],
      ['Exportar','Validar no módulo','idle']
    ]};
  }
  function insights(t={}){
    const documents=count(t.documents),reconciled=count(t.reconciled),attention=count(t.attention),processing=count(t.processing),approved=count(t.approved),pending=count(t.pending);
    const classified=reconciled+attention+processing,consistent=classified<=documents,unclassified=Math.max(0,documents-classified),approvalTotal=approved+pending;
    const pct=(n,d)=>d?Math.round((n/d)*1000)/10:null;
    const distribution=[
      {key:'reconciled',label:'Conciliados',value:reconciled},
      {key:'attention',label:'Exigem atenção',value:attention},
      {key:'processing',label:'Em processamento',value:processing}
    ];
    if(unclassified)distribution.push({key:'unclassified',label:'Sem classificação no resumo',value:unclassified});
    for(const item of distribution)item.percent=pct(item.value,documents);
    return {documents,reconciled,attention,processing,approved,pending,approvalTotal,consistent,reconciliationPercent:pct(reconciled,documents),approvalPercent:pct(approved,approvalTotal),distribution};
  }
  if(typeof module==='object'&&module.exports)module.exports={state,insights};else root.escrituraDashboard={state,insights};
})(typeof window!=='undefined'?window:globalThis);
