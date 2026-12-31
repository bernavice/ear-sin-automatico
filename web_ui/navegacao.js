/* Carrega somente a aba visível. Cada troca cria um novo documento no iframe. */
(function(){
 'use strict';
 const sections=[...document.querySelectorAll('main .aba[id^="aba-"]')];
 const frames=new Map(sections.map(s=>[s.id.slice(4),s.querySelector('iframe[data-src]')]).filter(([,f])=>f));
 let active=null,generation=0,observer=null;
 const activeFrame=f=>f&&frames.get(active)===f&&f.closest('.aba')?.classList.contains('ativa');
 function sameDocument(f){
  try{return f.contentWindow.location.pathname===new URL(f.dataset.src,location.href).pathname;}
  catch(_){return false;}
 }
 function height(f){
  if(!activeFrame(f)||!sameDocument(f))return;
  try{
   const d=f.contentDocument,m=d.querySelector('main');
   const h=m?Math.max(m.offsetHeight,m.scrollHeight)+16:d.body.scrollHeight+16;
   if(Number.isFinite(h)&&h>0){
    const value=Math.max(700,Math.ceil(h))+'px';
    if(f.style.height!==value)f.style.height=value;
   }
  }catch(_){}
 }
 function unload(f){
  if(f.hasAttribute('src'))f.removeAttribute('src'); // about:blank, cancela o documento anterior
  f.dataset.estado='inativo';
 }
 for(const [kind,f] of frames){
  f.addEventListener('load',()=>{
   if(!activeFrame(f)||!sameDocument(f))return; // ignora about:blank e cargas antigas
   const token=generation;
   f.dataset.estado='pronto';
   f.closest('.aba').setAttribute('aria-busy','false');
   observer?.disconnect();
   const d=f.contentDocument;
   if(window.ResizeObserver){
    observer=new ResizeObserver(()=>{if(token===generation)height(f);});
    observer.observe(d.querySelector('main')||d.body);
   }
   height(f);
   // Somente a camada compartilhada do iframe controla o Plotly.
   f.contentWindow.postMessage({tipo:'ativar-painel-plotly'},location.origin);
   d.fonts?.ready.then(()=>{if(token===generation)height(f);});
  });
 }
 window.selecionar=function(kind){
  const f=frames.get(kind);if(!f)return;
  if(active===kind&&f.dataset.estado!=='inativo')return;
  const token=++generation;
  observer?.disconnect();observer=null;
  active=kind;
  for(const s of sections){
   const k=s.id.slice(4),selected=k===kind;
   s.classList.toggle('ativa',selected);
   s.setAttribute('aria-busy',String(selected));
   document.getElementById('botao-'+k)?.setAttribute('aria-selected',String(selected));
   if(!selected&&frames.has(k))unload(frames.get(k));
  }
  f.dataset.estado='carregando';
  f.style.height=f.dataset.alturaInicial||'700px';
  try{const url=new URL(location.href);url.searchParams.set('visao',kind);history.replaceState(null,'',url.href);localStorage.setItem('painel-ons:ultima-aba:v1',kind);}catch(_){}
  // A aba precisa estar visível antes de iniciar o documento do gráfico.
  requestAnimationFrame(()=>requestAnimationFrame(()=>{
   if(token!==generation||!activeFrame(f))return;
   f.src=new URL(f.dataset.src,location.href).href;
  }));
 };
 window.addEventListener('message',e=>{
  if(e.origin!==location.origin||e.data?.tipo!=='altura-painel-ons')return;
  const f=frames.get(active);
  if(!activeFrame(f)||e.source!==f.contentWindow||!sameDocument(f))return;
  height(f);
 });
 window.addEventListener('resize',()=>{const f=frames.get(active);if(f)height(f);},{passive:true});
 let initial=new URLSearchParams(location.search).get('visao');
 if(!frames.has(initial)){try{initial=localStorage.getItem('painel-ons:ultima-aba:v1')}catch(_){}}
 window.selecionar(frames.has(initial)?initial:(sections.find(s=>s.classList.contains('ativa'))?.id.slice(4)||frames.keys().next().value));
})();

