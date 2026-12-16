// Isolated JS runtime test: a minimal DOM and fake MCP host, not a browser/Codex render.
const fs=require('node:fs'), path=require('node:path'), vm=require('node:vm'), assert=require('node:assert/strict');
const code=fs.readFileSync(path.join(__dirname,'../plugins/astra-lean/studio/band.html'),'utf8').match(/<script>([\s\S]*?)<\/script>/)[1];
class Element { constructor(){this.attrs={};this.children=[];this.style={};this.dataset={};this.value='';this.textContent='';this.disabled=false;this.open=false;this.hidden=false} setAttribute(k,v){this.attrs[k]=v} replaceChildren(...x){this.children=x} append(...x){this.children.push(...x)} select(){} }
const flush=()=>new Promise(resolve=>setImmediate(resolve));
function harness(initial){
 const els=new Map(), el=s=>{if(!els.has(s))els.set(s,new Element());return els.get(s)}, listeners={}, calls=[], ticks=new Map();let next=0, response=initial, hold=null, mode='economy';
 const snapshot=(n)=>({usage:{input_tokens:n,total_tokens:n,output_tokens:20},cache_percent:80,limits:null});
 const parent={postMessage(m){if(!m.id)return;let r={};if(m.method==='tools/call'){const {name,arguments:a}=m.params;calls.push(name);let data;if(name==='astra_profile')data={mode};else if(name==='astra_set_profile'){mode=a.mode;data={mode}}else if(name==='astra_current')data=response;else if(name==='astra_sessions')data=[{id:'manual-a',modified:1,label:'Manual A'}];else if(name==='astra_snapshot')data=snapshot(300);else throw Error(name);r={structuredContent:{data}}}const reply=()=>listeners.message({source:parent,data:{jsonrpc:'2.0',id:m.id,result:r}});if(m.params?.name==='astra_current'&&hold)hold.push(reply);else queueMicrotask(reply)}};
 const window={parent,addEventListener:(name,fn)=>listeners[name]=fn};const buttons=['off','economy','balanced','unrestricted'].map(m=>Object.assign(new Element(),{dataset:{mode:m}}));
 const document={body:{dataset:{view:'band'}},hidden:false,querySelector:el,querySelectorAll:s=>s==='[data-mode]'?buttons:[],createElement:()=>new Element(),addEventListener:(name,fn)=>listeners[name]=fn};
 const ctx={window,document,Option:function(text,value){return {text,value}},navigator:{clipboard:{writeText:async()=>{}}},setTimeout,clearTimeout,setInterval:fn=>{ticks.set(++next,fn);return next},clearInterval:i=>ticks.delete(i),console};vm.createContext(ctx);vm.runInContext(code,ctx);
 return {el,calls,ticks,buttons,setResponse:r=>response=r,holdNext:()=>{hold=[]},release:()=>{let q=hold;hold=null;q.forEach(f=>f())},snapshot};
}
const matched=(label,n)=>({state:'matched',label,session_suffix:'abcdef12',mode:'economy',snapshot:{usage:{input_tokens:n,total_tokens:n,output_tokens:20},cache_percent:80,limits:null}});
(async()=>{
 const h=harness(matched('Conversa A',100));await flush();await flush();assert.match(h.el('#autoLabel').textContent,/Conversa A/);assert.equal(h.ticks.size,1);assert(!h.calls.includes('astra_sessions'));assert.match(h.el('#status').textContent,/ao vivo/);console.log('PASS automatic binding and live start');
 h.setResponse(matched('Conversa B',200));[...h.ticks.values()][0]();await flush();assert.match(h.el('#autoLabel').textContent,/Conversa B/);console.log('PASS rebind on next poll');
 h.setResponse({state:'no_host_id'});[...h.ticks.values()][0]();await flush();assert.equal(h.ticks.size,0);assert.equal(h.el('#manual').open,true);assert.match(h.el('#autoLabel').textContent,/não identificada/);console.log('PASS missing metadata clears data and stops');
 await h.el('#discover').onclick();h.el('#session').value='manual-a';h.el('#session').onchange();await flush();await flush();assert(h.calls.includes('astra_snapshot'));assert.equal(h.el('#autoLabel').textContent,'Seleção manual');assert.equal(h.ticks.size,1);console.log('PASS explicit manual fallback');
 h.setResponse(matched('Conversa C',400));h.el('#auto').onclick();await flush();assert.match(h.el('#autoLabel').textContent,/Conversa C/);assert.equal(h.ticks.size,1);console.log('PASS return to current thread');
 h.setResponse(matched('Obsolete',500));h.holdNext();[...h.ticks.values()][0]();await flush();await h.el('#discover').onclick();h.el('#session').value='manual-a';h.el('#session').onchange();h.release();await flush();await flush();assert.equal(h.el('#autoLabel').textContent,'Seleção manual');assert.match(h.el('#status').textContent,/Manual/);console.log('PASS delayed automatic response cannot replace manual selection');
})().catch(e=>{console.error(e);process.exitCode=1});
