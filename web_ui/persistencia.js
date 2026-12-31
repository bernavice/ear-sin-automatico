/* Preferências de visualização locais, independentes da versão do HTML. */
(()=>{'use strict';
 if(window.top===window&&location.pathname.endsWith('/index.html'))return;
 const storageKey='painel-ons:filtros:v1:'+location.pathname;let saved={};try{saved=JSON.parse(localStorage.getItem(storageKey)||'{}')||{}}catch(_){}
 const selector='select,input[type=date],input[type=month],input[type=range],input[type=checkbox],input[type=radio],input[type=search]';
 const seen=new WeakMap();let applying=false,timer;
 function persist(){try{localStorage.setItem(storageKey,JSON.stringify(saved))}catch(_){}}
 function key(e){
  if(e.closest('[data-no-persist]')||e.id?.startsWith('mtm-')||e.closest('form'))return null;
  let k=e.id?'id:'+e.id:e.getAttribute('aria-label')?'label:'+e.getAttribute('aria-label'):null;
  if(!k){for(const a of e.attributes)if(a.name.startsWith('data-')&&a.name!=='data-no-persist'&&a.value){k=a.name+':'+a.value;break}}
  if(!k&&e.name)k='name:'+e.name+(e.type==='radio'?':'+e.value:'');
  if(!k)return null;
  // Radio individual; IDs/labels/dados permanecem estáveis após recarregar.
  return e.tagName+':'+k+(e.type==='radio'&&!k.includes(e.value)?':'+e.value:'');
 }
 const check=e=>e.type==='checkbox'||e.type==='radio';
 function value(e){return check(e)?e.checked:e.multiple?[...e.selectedOptions].map(x=>x.value):e.value}
 function signature(e){return e.tagName==='SELECT'?[...e.options].map(o=>o.value).join('\0'):'fixed'}
 function apply(e,v){if(e.tagName==='SELECT'){let allowed=[...e.options].map(o=>o.value);if(e.multiple){if(!Array.isArray(v)||v.some(x=>!allowed.includes(x)))return false;for(const o of e.options)o.selected=v.includes(o.value)}else{if(!allowed.includes(v))return false;e.value=v}}
  else if(check(e)){if(typeof v!=='boolean')return false;e.checked=v}else{if(typeof v!=='string'||v.length>300)return false;e.value=v;if(e.value!==v)return false}
  return true
 }
 function restore(){applying=true;try{for(const e of document.querySelectorAll(selector)){const k=key(e),sig=signature(e);if(!k||!Object.hasOwn(saved,k)||seen.get(e)===sig)continue;if(!apply(e,saved[k]))continue;seen.set(e,sig);e.dispatchEvent(new Event('input',{bubbles:true}));e.dispatchEvent(new Event('change',{bubbles:true}))}}finally{applying=false}}
 function capture(e){if(applying||!e.isTrusted)return;const t=e.target;if(!t?.matches?.(selector))return;const k=key(t);if(!k)return;saved[k]=value(t);seen.set(t,signature(t));persist()}
 document.addEventListener('change',capture,true);document.addEventListener('input',capture,true);
 function schedule(){clearTimeout(timer);timer=setTimeout(restore,80)}
 new MutationObserver(records=>{if(records.some(r=>r.target.matches?.('select,option')||[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches?.(selector)||n.querySelector?.(selector)))))schedule()}).observe(document.body,{subtree:true,childList:true});
 window.addEventListener('load',schedule);window.addEventListener('pageshow',schedule);schedule();
})();
