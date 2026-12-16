/* Adaptação por largura CSS real de cada gráfico Plotly. */
(() => {
 'use strict';
 if(window.__painelResponsivo)return;
 window.__painelResponsivo=true;
 const state=new WeakMap(),pending=new Set();
 const mq=matchMedia('screen and (max-width:1023px)');
 let frame=0;
 const clone=v=>v==null?null:JSON.parse(JSON.stringify(v));
 const equal=(a,b)=>JSON.stringify(a??null)===JSON.stringify(b??null);
 function read(obj,key){return key.split('.').reduce((a,k)=>a==null?undefined:a[k],obj);}
 function schedule(g){
  if(!g||!g.isConnected)return;
  pending.add(g);
  if(!frame)frame=requestAnimationFrame(()=>{frame=0;const batch=[...pending];pending.clear();batch.forEach(adapt);});
 }
 const ro=typeof ResizeObserver==='function'?new ResizeObserver(entries=>{
  for(const e of entries){const g=e.target,s=state.get(g),w=Math.round(e.contentRect.width);
   if(s&&w!==s.observedWidth){s.observedWidth=w;schedule(g);}
  }
 }):null;
 function discover(){
  document.querySelectorAll('.js-plotly-plot').forEach(g=>{
   if(!g._fullLayout||!g.layout||!window.Plotly)return;
   if(!state.has(g)){
    const s={original:{},applied:{},busy:false,observedWidth:0,mobile:false};
    state.set(g,s);ro?.observe(g);
    if(typeof g.on==='function')g.on('plotly_afterplot',()=>{if(!s.busy)schedule(g);});
   }
   schedule(g);
  });
  document.querySelectorAll('.legenda-anos').forEach(el=>{
   if(el.querySelector('.painel-resp-anos'))return;
   const b=document.createElement('button');b.type='button';b.className='painel-resp-anos';
   b.textContent='Selecionar outros anos';b.setAttribute('aria-expanded','false');
   el.classList.add('painel-resp-recolhida');b.addEventListener('click',()=>{
    const closed=el.classList.toggle('painel-resp-recolhida');
    b.textContent=closed?'Selecionar outros anos':'Recolher anos não selecionados';b.setAttribute('aria-expanded',String(!closed));
   });el.append(b);
  });
 }
 function overlay(g,unit,active,full){
  let label=g.querySelector(':scope > .painel-resp-unidade');
  if(active&&unit){
   if(!label){label=document.createElement('div');label.className='painel-resp-unidade';g.append(label);}
   label.textContent=unit;label.style.color=g._fullLayout?.font?.color||'#344054';
  }else label?.remove();
  let b=g.querySelector(':scope > .painel-resp-expandir');
  if((active||full)&&document.fullscreenEnabled&&typeof g.requestFullscreen==='function'){
   if(!b){b=document.createElement('button');b.type='button';b.className='painel-resp-expandir';
    b.addEventListener('click',e=>{e.stopPropagation();try{
     const p=document.fullscreenElement===g?document.exitFullscreen():g.requestFullscreen();
     Promise.resolve(p).catch(err=>console.warn('Tela cheia indisponível',err));
    }catch(err){console.warn('Tela cheia indisponível',err);}});
    g.append(b);
   }
   b.textContent=full?'Fechar ×':'Expandir ⛶';b.setAttribute('aria-label',full?'Sair da tela cheia':'Expandir gráfico em tela cheia');
  }else b?.remove();
 }
 function sparse(axis,w){
  const vals=axis.tickvals;if(!Array.isArray(vals)||!vals.length)return null;
  const labels=Array.isArray(axis.ticktext)?axis.ticktext:vals.map(String);
  const longest=Math.max(...labels.map(v=>String(v).length));
  const max=Math.max(3,Math.floor((w-55)/(longest>7?64:42)));
  if(vals.length<=max)return {vals,labels};
  const step=Math.ceil((vals.length-1)/Math.max(1,max-1)),idx=[];
  for(let i=0;i<vals.length-1;i+=step)idx.push(i);
  // Preserva a última categoria, inclusive Ano/Dia nos gráficos consolidados.
  if(idx.length>1&&vals.length-1-idx.at(-1)<step/2)idx.pop();
  idx.push(vals.length-1);
  return {vals:idx.map(i=>vals[i]),labels:idx.map(i=>labels[i])};
 }
 function adapt(g){
  const s=state.get(g);
  if(!s||s.busy||!g.layout||!g._fullLayout||!window.Plotly)return;
  const w=Math.round(g.getBoundingClientRect().width);
  if(w<100)return; // iframe oculto ou painel ainda não ativado
  const full=document.fullscreenElement===g, mobile=mq.matches&&!full;
  const current=g.layout,fl=g._fullLayout;
  // Captura mudanças de layout feitas pelo próprio módulo (Plotly.react,
  // filtros etc.) sem capturar novamente as mudanças desta camada.
  for(const k of Object.keys(s.applied)){
   const now=read(current,k);
   if(!equal(now,s.applied[k]))s.original[k]=clone(now);
  }
  const original=k=>Object.prototype.hasOwnProperty.call(s.original,k)?s.original[k]:read(current,k);
  const desired={};
  let unit='';
  if(mobile||full){
   const xs=Object.keys(fl).filter(k=>/^xaxis\d*$/.test(k));
   const ys=Object.keys(fl).filter(k=>/^yaxis\d*$/.test(k));
   const simple=xs.length===1&&ys.length===1;
   const hasTitle=Boolean(fl.title?.text&&fl.title.text!=='Click to enter Plot title');
   const hasAxes=xs.length>0&&ys.length>0;
   const ytitle=original('yaxis.title.text')||'';
   const compact=w<=520;
   const cartesian=hasAxes&&simple;
   if(mobile&&cartesian&&!hasTitle&&ytitle){unit=String(ytitle);desired['yaxis.title.text']='';}
   const baseHeight=Number(original('height'))||fl.height||450;
   const long=baseHeight>=750||xs.length>1||ys.length>1;
   const h=full?Math.max(240,window.innerHeight-2):long?Math.max(350,Math.round(baseHeight*.78)):Math.min(baseHeight,Math.max(300,Math.min(420,Math.round(w*.85))));
   desired.height=h;
   desired.autosize=true;
   if(original('width')!=null)desired.width=null;
   if(mobile){
    const legend=fl.showlegend&&g.data?.some(t=>t.showlegend!==false&&t.visible!==false);
    desired['margin.l']=hasAxes?(simple?(unit?43:55):Math.min(Number(original('margin.l'))||80,78)):10;
    desired['margin.r']=hasAxes?(simple?12:Math.min(Number(original('margin.r'))||45,60)):10;
    desired['margin.t']=Math.max(hasTitle?64:49,Math.min(Number(original('margin.t'))||24,72));
    desired['margin.b']=Math.max(legend?85:49,Math.min(Number(original('margin.b'))||50,legend?115:80));
    desired['font.size']=compact?11:12;
    if(hasTitle)desired['title.font.size']=compact?12:14;
    if(legend){
     desired['legend.font.size']=compact?10:11;
     if(cartesian){desired['legend.orientation']='h';desired['legend.x']=.5;desired['legend.xanchor']='center';desired['legend.y']=-.20;desired['legend.yanchor']='top';}
    }
    for(const k of xs){
     const axis={...fl[k],tickvals:original(k+'.tickvals'),ticktext:original(k+'.ticktext')};
     desired[k+'.tickfont.size']=compact?10:11;desired[k+'.automargin']=true;
     desired[k+'.title.font.size']=compact?11:12;desired[k+'.title.standoff']=7;
     if(axis.type!=='log'&&axis.type!=='multicategory'){
      const ticks=sparse(axis,w);
      if(ticks){
       desired[k+'.tickmode']='array';desired[k+'.tickvals']=ticks.vals;desired[k+'.ticktext']=ticks.labels;
       desired[k+'.tickangle']=ticks.labels.some(t=>String(t).length>8)?-35:0;
      }else{
       desired[k+'.tickmode']='auto';desired[k+'.nticks']=Math.max(3,Math.floor((w-55)/52));
       desired[k+'.tickangle']=axis.type==='category'?-30:0;
      }
     }
    }
    for(const k of ys){
     desired[k+'.tickfont.size']=compact?10:11;desired[k+'.automargin']=true;
     desired[k+'.title.font.size']=compact?11:12;desired[k+'.title.standoff']=6;
     if(!Array.isArray(original(k+'.tickvals'))&&fl[k].type!=='log'){desired[k+'.nticks']=6;}
    }
   }
  }
  g.classList.toggle('painel-resp-mobile',mobile);
  g.style.setProperty('--painel-resp-bg',fl.paper_bgcolor||'#fff');
  overlay(g,unit,mobile,full);
  const patch={};
  for(const k of Object.keys(s.applied)){
   if(!(k in desired)){
    if(!equal(read(current,k),s.original[k]))patch[k]=clone(s.original[k]);
    delete s.applied[k];delete s.original[k];
   }
  }
  for(const [k,v] of Object.entries(desired)){
   if(!Object.prototype.hasOwnProperty.call(s.original,k))s.original[k]=clone(read(current,k));
   if(!equal(read(current,k),v))patch[k]=clone(v);
  }
  s.mobile=mobile;
  if(!Object.keys(patch).length)return;
  s.busy=true;
  Promise.resolve(Plotly.relayout(g,patch)).then(()=>{
   for(const k of Object.keys(desired))s.applied[k]=clone(read(g.layout,k));
  }).catch(err=>console.warn('Layout responsivo:',err)).finally(()=>{
   s.busy=false;
   if(g.isConnected){overlay(g,unit,mobile,full);}
  });
 }
 function rescan(){discover();}
 window.addEventListener('resize',rescan,{passive:true});
 window.addEventListener('orientationchange',rescan);
 window.addEventListener('load',rescan);
 document.addEventListener('fullscreenchange',rescan);
 mq.addEventListener?.('change',rescan);
 window.addEventListener('message',e=>{if(e.origin===location.origin&&e.data?.tipo==='ativar-painel-plotly')rescan();});
 // Gráficos criados após fetch ou pela troca de abas/filtros.
 let scanTimer;
 const mo=new MutationObserver(records=>{
  if(records.some(r=>Array.from(r.addedNodes).some(n=>n.nodeType===1&&(n.matches?.('.js-plotly-plot,.legenda-anos')||n.querySelector?.('.js-plotly-plot,.legenda-anos'))))){
   clearTimeout(scanTimer);scanTimer=setTimeout(rescan,80);
  }
 });
 mo.observe(document.body,{childList:true,subtree:true});
 discover();[250,800,1800,4000].forEach(ms=>setTimeout(rescan,ms));
})();
