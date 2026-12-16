const assert=require('node:assert/strict');
const {ticksCompactos,layoutMovel,titulosY}=require('./responsive.js');
const months=['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez','Ano'];
const vals=[1,2,3,4,5,6,7,8,9,10,11,12,13.3];
const fields={'height':520,'margin.l':146,'margin.r':34,'margin.b':78,'xaxis.tickmode':'array','xaxis.tickvals':vals,'xaxis.ticktext':months,'yaxis.title.text':'Preço (R$/MWh)'};
const full={height:520,xaxis:{type:'linear'},yaxis:{type:'linear'},showlegend:false};
for(const width of [320,360,390,430,600,767]){
 const p=layoutMovel(width,full,k=>fields[k],[{type:'scatter'}]);
 assert.ok(p.height>=340&&p.height<=460);
 assert.ok(p['margin.l']<146);
 assert.equal(p['xaxis.ticktext'][0],'Jan');
 assert.equal(p['xaxis.ticktext'].at(-1),'Ano');
 assert.equal(p['xaxis.tickvals'].at(-1),13.3);
 assert.ok(p['xaxis.tickvals'].length<=vals.length);
 assert.ok(!('yaxis.title.text' in p));
 assert.ok(!('xaxis.range' in p));
}
assert.equal(layoutMovel(1024,full,k=>fields[k],[]),null);
assert.equal(layoutMovel(390,{...full,yaxis2:{}},k=>fields[k],[]),null);
assert.equal(layoutMovel(390,full,k=>fields[k],[{type:'heatmap'}]),null);
const horas=[...Array.from({length:24},(_,i)=>i),24.5];
const h=ticksCompactos(horas,[...horas.slice(0,24).map(String),'Dia'],320,85);
assert.equal(h.vals.at(-1),24.5);assert.equal(h.labels.at(-1),'Dia');
assert.deepEqual(fields['xaxis.tickvals'],vals);
console.log('Testes responsivos: seis larguras móveis, desktop, eixos múltiplos, heatmap e consolidado horário.');

const titleFields={'yaxis.title':{text:'Preço (R$/MWh)'},'yaxis2.title':'Energia (MWm)','yaxis3.title':'Oculto'};
assert.deepEqual(titulosY({yaxis:{},yaxis2:{},yaxis3:{visible:false},yaxis4:{}},k=>titleFields[k]),{'yaxis.title.text':'Preço (R$/MWh)','yaxis.automargin':true,'yaxis2.title.text':'Energia (MWm)','yaxis2.automargin':true});
assert.deepEqual(titulosY({yaxis:{}},()=>undefined),{});
console.log('Títulos Y explícitos preservados, inclusive em eixos duplos; eixos ocultos não alterados.');
