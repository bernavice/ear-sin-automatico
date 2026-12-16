/* Responsividade v5. Redimensionamento serializado após ativação da aba. */
(function(){
 'use strict';
 const same=(a,b)=>JSON.stringify(a??null)===JSON.stringify(b??null);
 const copy=v=>v==null?null:JSON.parse(JSON.stringify(v));
 const read=(o,k)=>k.split('.').reduce((a,p)=>a==null?undefined:a[p],o);
 function ticksCompactos(vals,labels,width,margin){
  if(!Array.isArray(vals)||vals.length<2)return null;
  labels=Array.isArray(labels)&&labels.length===vals.length?labels:vals.map(String);
  const usable=Math.max(100,width-margin-15);
  const long=Math.max(...labels.map(v=>String(v).length));
  const budget=Math.max(3,Math.floor(usable/(long>9?67:long>5?50:36)));
  if(vals.length<=budget)return {vals,labels};
  const last=vals.length-1,step=Math.ceil(last/(budget-1)),idx=[];
  for(let i=0;i<last;i+=step)idx.push(i);
  if(idx.length>1&&last-idx[idx.length-1]<step*.65)idx.pop();
  idx.push(last);
  return {vals:idx.map(i=>vals[i]),labels:idx.map(i=>labels[i])};
 }
 function layoutMovel(width,full,original,data){
  if(width<100||width>767)return null;
  const axes=Object.keys(full).filter(k=>/^[xy]axis\d*$/.test(k));
  // Gráficos com subplots, eixos duplos, mapas e heatmaps mantêm seu desenho.
  if(axes.length!==2||!full.xaxis||!full.yaxis||
    data.some(t=>['heatmap','contour','surface','scattergl','table','pie','indicator','sankey','scatterpolar'].includes(t.type)))return null;
  const x=full.xaxis,y=full.yaxis;
  if(x.type==='multicategory'||y.type==='multicategory')return null;
  const baseH=Number(original('height'))||Number(full.height)||500;
  if(baseH>680)return null;
  const compact=width<420;
  const legend=full.showlegend&&data.some(t=>t.showlegend!==false&&t.visible!==false);
  const externalRight=legend&&full.legend?.orientation!=='h'&&Number(full.legend?.x)>=1;
  const title=Boolean(full.title?.text&&full.title.text!=='Click to enter Plot title');
  const left=Math.min(Number(original('margin.l'))||80,compact?68:76);
  const right=externalRight?Math.min(Number(original('margin.r'))||95,Math.round(width*.28)):Math.min(Number(original('margin.r'))||18,18);
  const legendSpace=legend?Math.max(45,(Number(original('margin.b'))||90)-60):0;
  const height=Math.min(baseH,Math.max(340,Math.min(460+legendSpace,Math.round(width*.95)+legendSpace)));
  const patch={height,autosize:true,'margin.l':left,'margin.r':right,
   'margin.t':Math.max(title?45:32,Math.min(Number(original('margin.t'))||32,70)),
   'margin.b':Math.max(legend?80:58,Math.min(Number(original('margin.b'))||58,legend?190:75)),
   'xaxis.tickfont.size':compact?10:11,'yaxis.tickfont.size':compact?10:11,
   'xaxis.title.font.size':12,'yaxis.title.font.size':12,
   'xaxis.title.standoff':8,'yaxis.title.standoff':8,
   'xaxis.automargin':true,'yaxis.automargin':true};
  if(original('width')!=null)patch.width=null;
  if(legend)patch['legend.font.size']=11;
  if(x.type!=='log'){
   const vals=original('xaxis.tickvals'),labels=original('xaxis.ticktext');
   const ticks=ticksCompactos(vals,labels,width,left+right);
   if(ticks){
    patch['xaxis.tickmode']='array';patch['xaxis.tickvals']=ticks.vals;patch['xaxis.ticktext']=ticks.labels;
    patch['xaxis.tickangle']=ticks.labels.some(v=>String(v).length>8)?-35:0;
   }else if(original('xaxis.tickmode')!=='array'){
    patch['xaxis.tickmode']='auto';patch['xaxis.nticks']=Math.max(3,Math.floor((width-left-right)/52));
    // Para categorias de texto, deixar o Plotly escolher ou conservar o ângulo original.
   }
  }
  if(y.type!=='log'&&!Array.isArray(original('yaxis.tickvals'))&&original('yaxis.tickmode')!=='array')patch['yaxis.nticks']=6;
  return patch;
 }
 // Somente títulos explicitamente configurados pelo módulo. Não atribuir
 // unidades genéricas a outros gráficos nem criar eixos que não existam.
 function titulosY(full,original){
  const patch={};
  for(const k of Object.keys(full).filter(k=>/^yaxis\d*$/.test(k))){
   const axis=full[k];
   if(axis.visible===false)continue;
   const raw=original(k+'.title');
   const title=typeof raw==='string'?raw:raw?.text;
   if(typeof title!=='string'||!title.trim())continue;
   patch[k+'.title.text']=title;
   patch[k+'.automargin']=true;
  }
  return patch;
 }
 // Funções puras também são verificadas pelo Node durante o build.
 if(typeof module!=='undefined'&&module.exports){module.exports={ticksCompactos,layoutMovel,titulosY};return;}
 if(window.__painelResponsivo)return;
 window.__painelResponsivo=true;
 const state=new WeakMap(),queue=new Set(),media=matchMedia('screen and (max-width:767px)');
 let raf=0;
 function schedule(g){
  if(!g?.isConnected)return;
  queue.add(g);
  if(!raf)raf=requestAnimationFrame(()=>{raf=0;const batch=[...queue];queue.clear();batch.forEach(apply);});
 }
 const observer=typeof ResizeObserver==='function'?new ResizeObserver(entries=>{
  for(const e of entries){const s=state.get(e.target),w=Math.round(e.contentRect.width);
   if(s&&w!==s.lastWidth){s.lastWidth=w;if(w>=100){s.refresh=true;schedule(e.target);}}
  }
 }):null;
 function wrapperPlotly(g){
  const p=g.parentElement;
  // Estrutura específica do Plotly to_html: wrapper com altura inline,
  // um único div de gráfico e scripts auxiliares.
  if(!p||!g.classList.contains('plotly-graph-div')||!p.style.height)return null;
  const children=Array.from(p.children).filter(el=>!['SCRIPT','STYLE','LINK'].includes(el.tagName));
  return children.length===1&&children[0]===g?p:null;
 }
 function ajustarWrapper(g,s,height){
  const p=height==null?null:wrapperPlotly(g);
  if(s.wrapper&&s.wrapper!==p){
   s.wrapper.classList.remove('painel-resp-wrapper');
   s.wrapper.style.removeProperty('--painel-resp-altura');
  }
  if(p){
   p.style.setProperty('--painel-resp-altura',height+'px');
   p.classList.add('painel-resp-wrapper');
  }
  s.wrapper=p;
 }
 function compactarAnos(){
  document.querySelectorAll('.legenda-anos').forEach(el=>{
   const anos=Array.from(el.querySelectorAll('button.filtro-ano'));
   if(!anos.length||el.querySelector('.painel-resp-toggle-anos'))return;
   const b=document.createElement('button');
   b.type='button';b.className='painel-resp-toggle-anos';
   b.textContent='Outros anos ▾';b.setAttribute('aria-expanded','false');
   b.addEventListener('click',()=>{
    const aberto=el.classList.toggle('painel-resp-anos-aberto');
    b.textContent=aberto?'Recolher anos ▴':'Outros anos ▾';
    b.setAttribute('aria-expanded',String(aberto));
   });
   el.append(b);el.classList.add('painel-resp-anos-pronto');
  });
 }
 function apply(g){
  const s=state.get(g);
  if(!s||!g._fullLayout||!g.layout||!window.Plotly)return;
  if(s.busy){s.pending=true;return;}
  if(window.frameElement && !window.frameElement.getClientRects().length)return;
  // A largura do contêiner, não o modelo/resolução física do celular.
  const width=Math.round(Math.min(g.getBoundingClientRect().width,g.parentElement?.clientWidth||Infinity));
  if(width<100)return;
  const cur=g.layout;
  for(const k of Object.keys(s.applied)){
   const v=read(cur,k);
   if(!same(v,s.applied[k]))s.original[k]=copy(v);
  }
  const original=k=>Object.prototype.hasOwnProperty.call(s.original,k)?s.original[k]:read(cur,k);
  const mobile=media.matches?layoutMovel(width,g._fullLayout,original,g.data||[]):null;
  const yTitles=titulosY(g._fullLayout,original);
  for(const [k,v] of Object.entries(yTitles))if(k.endsWith('.title.text'))s.titles[k]=v;
  for(const [k,v] of Object.entries(s.titles)){const axis=k.split('.')[0];if(g._fullLayout[axis]&&g._fullLayout[axis].visible!==false&&!yTitles[k]){yTitles[k]=v;yTitles[axis+'.automargin']=true;}}
  const desired={...yTitles,...(mobile||{})};
  const patch={};
  ajustarWrapper(g,s,mobile?mobile.height:null);
  if(mobile){
   g.style.setProperty('--painel-resp-altura',mobile.height+'px');
   g.classList.add('painel-resp-simples');
  }else{
   g.classList.remove('painel-resp-simples');g.style.removeProperty('--painel-resp-altura');
  }
  for(const k of Object.keys(s.applied)){
   if(!desired||!(k in desired)){
    if(!same(read(cur,k),s.original[k]))patch[k]=copy(s.original[k]);
    delete s.applied[k];delete s.original[k];
   }
  }
  for(const [k,v] of Object.entries(desired||{})){
   if(!Object.prototype.hasOwnProperty.call(s.original,k))s.original[k]=copy(read(cur,k));
   if(!same(read(cur,k),v))patch[k]=copy(v);
  }
  // Plotly pode montar o SVG enquanto o iframe está oculto. Se o título
  // configurado não está desenhado, solicitar um relayout uma vez por ativação.
  if(!s.titleRepair){
   for(const [key,title] of Object.entries(yTitles)){
    if(!key.endsWith('.title.text'))continue;
    const axis=key.split('.')[0],suffix=axis.slice(5),cls='y'+suffix+'title';
    const elements=Array.from(g.querySelectorAll('text.'+cls));
    const rendered=elements.some(el=>{const r=el.getBoundingClientRect();return r.width>0&&r.height>0&&el.textContent.trim().length>0;});
    if(!rendered){patch[key]=title;patch[axis+'.automargin']=true;s.titleRepair=true;}
   }
  }
  const refresh=s.refresh;s.refresh=false;
  if(!Object.keys(patch).length&&!refresh)return;
  s.busy=true;
  // Redimensionar e só depois reaplicar títulos; nunca em paralelo.
  Promise.resolve().then(()=>refresh?Plotly.Plots.resize(g):null).then(()=>{
   if(refresh)Object.assign(patch,yTitles);
   return Object.keys(patch).length?Plotly.relayout(g,patch):null;
  }).then(()=>{
   for(const k of Object.keys(desired||{}))s.applied[k]=copy(read(g.layout,k));
  }).catch(e=>console.warn('Responsividade:',e)).finally(()=>{s.busy=false;if(s.pending){s.pending=false;schedule(g);}});
 }
 function scan(){
  compactarAnos();
  if(!window.Plotly)return;
  document.querySelectorAll('.js-plotly-plot').forEach(g=>{
   if(!g._fullLayout||!g.layout)return;
   if(!state.has(g)){
    const s={applied:{},original:{},busy:false,lastWidth:0,wrapper:null,titleRepair:false,refresh:true,pending:false,titles:{}};state.set(g,s);
    observer?.observe(g);
    if(typeof g.on==='function')g.on('plotly_afterplot',()=>{if(!s.busy)schedule(g);});
   }
   schedule(g);
  });
 }
 let timer;
 const mo=new MutationObserver(records=>{
  if(records.some(r=>Array.from(r.addedNodes).some(n=>n.nodeType===1&&(n.matches?.('.js-plotly-plot,.legenda-anos')||n.querySelector?.('.js-plotly-plot,.legenda-anos'))))){
   clearTimeout(timer);timer=setTimeout(scan,100);
  }
 });
 mo.observe(document.body,{childList:true,subtree:true});
 window.addEventListener('load',scan);
 window.addEventListener('resize',scan,{passive:true});
 media.addEventListener?.('change',scan);
 let activationTimer;
 window.addEventListener('message',e=>{
  if(e.origin!==location.origin||e.data?.tipo!=='ativar-painel-plotly')return;
  clearTimeout(activationTimer);
  activationTimer=setTimeout(()=>requestAnimationFrame(()=>requestAnimationFrame(()=>{
   document.querySelectorAll('.js-plotly-plot').forEach(g=>{const s=state.get(g);if(s){s.titleRepair=false;s.refresh=true;}});
   scan();
  })),120);
 });
 scan();[300,1000,3000,7000].forEach(ms=>setTimeout(scan,ms));
})();
