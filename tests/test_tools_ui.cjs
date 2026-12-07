const {test}=require('node:test');
const assert=require('node:assert/strict');
const {layoutTreemap,readableTreeItems,wrapTreeText}=require('../qbclean/static/treemap.js');
const {preferenceDiffRows}=require('../qbclean/static/settings-tools.js');

test('treemap rectangles preserve areas and stay within bounds without overlap',()=>{
 for(const [width,height] of [[1000,400],[320,280],[20,900]]){
  const items=Array.from({length:100},(_,i)=>({name:String(i),allocated:(i+1)**2})).sort((a,b)=>b.allocated-a.allocated);
  const total=items.reduce((s,n)=>s+n.allocated,0),boxes=layoutTreemap(items,width,height);
  assert.equal(boxes.length,100);
  boxes.forEach((box,i)=>{
   assert.ok(box.x>=-1e-6&&box.y>=-1e-6&&box.x+box.w<=width+1e-6&&box.y+box.h<=height+1e-6);
   assert.ok(Math.abs(box.w*box.h/(width*height)-box.item.allocated/total)<1e-9);
   for(const other of boxes.slice(i+1))assert.ok(Math.min(box.x+box.w,other.x+other.w)-Math.max(box.x,other.x)<1e-6||Math.min(box.y+box.h,other.y+other.h)-Math.max(box.y,other.y)<1e-6);
  });
 }
});
test('treemap handles empty, zero and extremely skewed sizes',()=>{
 assert.deepEqual(layoutTreemap([{allocated:0},{allocated:NaN}],100,50),[]);
 assert.deepEqual(layoutTreemap([{allocated:1}],0,50),[]);
 for(const n of layoutTreemap([{allocated:1e15},{allocated:1}],500,300))assert.ok(Number.isFinite(n.w)&&Number.isFinite(n.h));
});
test('treemap sorts a large aggregate before small tiles to avoid thin slivers',()=>{
 const items=[{allocated:10},{allocated:8},{allocated:60,aggregate:true},{allocated:5}];
 const boxes=layoutTreemap(items,600,320);
 assert.equal(boxes[0].item,items[2]);
 assert.ok(boxes.slice(1).every(b=>Math.max(b.w/b.h,b.h/b.w)<2.5));
 assert.deepEqual(items.map(n=>n.allocated),[10,8,60,5]);
});
test('readable map groups only the small tail and preserves exact occupancy and usage',()=>{
 const items=Array.from({length:300},(_,i)=>({path:'/data/'+i,allocated:301-i,usage:{reused:301-i}}));
 items.push({name:'其余 200 项',aggregate:true,allocated:100,usage:{seeded:100},offset:300,browse_path:'/data'});
 const total=items.reduce((s,n)=>s+n.allocated,0);
 for(const [w,h] of [[1100,400],[320,330]]){
  const grouped=readableTreeItems(items,w,h,'/data'),tail=grouped.at(-1);
  assert.ok(grouped.length<items.length);
  assert.ok(tail.allocated/total<=.22);
  assert.equal(grouped.reduce((s,n)=>s+n.allocated,0),total);
  assert.equal(grouped.reduce((s,n)=>s+(n.usage?.reused||0),0),total-100);
  assert.equal(tail.aggregate_count,500-tail.offset);
  assert.equal(tail.browse_path,'/data');
  assert.deepEqual(grouped.slice(0,-1),items.slice(0,tail.offset));
 }
 assert.equal(readableTreeItems(items,320,330,'/data',true),items);
 assert.equal(readableTreeItems(items.slice(0,3),320,330,'' ).length,3);
});
test('filename wrapping fits every line and keeps full multilingual names when space permits',()=>{
 const measure=s=>Array.from(s).reduce((sum,c)=>sum+(c.charCodeAt(0)>255?12:6),0);
 for(const name of ['Long.Series.Name.S01.2160p.Blu-ray.REMUX-Group.mkv','一部很长的中文电视剧名称.第一季.第十二集.mkv','D:\\下载\\项目 with spaces.mkv','Movie.🎬.2026.mkv']){
  const wrapped=wrapTreeText(name,108,30,measure);
  assert.equal(wrapped.truncated,false);
  assert.equal(wrapped.lines.join(''),name);
  assert.ok(wrapped.lines.every(line=>measure(line)<=108));
  const narrow=wrapTreeText(name,80,2,measure);
  assert.ok(narrow.lines.length<=2);
  assert.ok(narrow.lines.every(line=>measure(line)<=80));
  if(narrow.truncated)assert.ok(narrow.lines.at(-1).endsWith('…'));
 }
 assert.deepEqual(wrapTreeText('name',0,2,measure),{lines:[],truncated:true});
 assert.deepEqual(wrapTreeText('',100,2,measure),{lines:[],truncated:false});
});
test('configuration preview shows changed settings and omits unchanged preset timestamps',()=>{
 const rows=preferenceDiffRows([{section:'stations',before:{resource_keep_sites:['old']},after:{resource_keep_sites:['new']}},{section:'presets',before:[{id:'a',name:'one',filters:{},updated_at:1}],after:[{id:'a',name:'one',filters:{},updated_at:2}]}]);
 assert.equal(rows.length,1);assert.deepEqual(rows[0].before,['old']);assert.deepEqual(rows[0].after,['new']);
});

const vm=require('node:vm');
const fs=require('node:fs');
const path=require('node:path');
function transferHarness(){
 const nodes=new Map(),handlers=new Map();
 const node=key=>{if(!nodes.has(key))nodes.set(key,{innerHTML:'',textContent:'',value:'',disabled:false,open:true,close(){this.open=false;}});return nodes.get(key);};
 const context=vm.createContext({structuredClone,busy:false,policy:null,savedSitePolicy:null,scopeDraft:null,scopeDirty:false,dialogRevision:0,$:node,$$:()=>[{dataset:{transferSection:'stations'}}],on:(selector,event,fn)=>handlers.set(selector+':'+event,fn),modal:()=>{},esc:String});
 context.modal=(title,html)=>{context.dialogRevision++;node('#dialog').open=true;node('#dialog-title').textContent=title;node('#dialog-body').innerHTML=html;};
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../qbclean/static/ui-state.js'),'utf8'),context);
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../qbclean/static/settings-tools.js'),'utf8'),context);
 return {context,node,event:(selector,event,arg)=>handlers.get(selector+':'+event)(arg)};
}
test('changed import sections invalidate an in-flight preview',async()=>{
 const {context,node,event}=transferHarness();let finish;
 context.api=()=>new Promise(resolve=>finish=resolve);
 await context.openSettingsTransfer();
 await event('#transfer-file','change',{target:{files:[{size:10,text:async()=>JSON.stringify({format:'seedharbor-settings',version:1,sections:{stations:{}}})}]}});
 const pending=event('#transfer-preview','click');
 event('#transfer-sections','change');
 finish({id:'obsolete',changes:[{section:'stations',before:{resource_keep_sites:[]},after:{resource_keep_sites:['wrong']}}]});
 await pending;
 assert.equal(node('#transfer-review').innerHTML,'');
 assert.equal(node('#transfer-preview').disabled,false);
});
test('an older uploaded file cannot replace the newest import choice',async()=>{
 const {context,node,event}=transferHarness();let finish;
 await context.openSettingsTransfer();
 const pending=event('#transfer-file','change',{target:{files:[{size:10,text:()=>new Promise(resolve=>finish=resolve)}]}});
 await event('#transfer-file','change',{target:{files:[{size:10,text:async()=>'{broken json'}]}});
 finish(JSON.stringify({format:'seedharbor-settings',version:1,sections:{stations:{}}}));await pending;
 assert.equal(node('#transfer-preview').disabled,true);
 assert.equal(node('#transfer-sections').innerHTML,'');
 assert.ok(node('#transfer-error').textContent);
});
test('treemap detail response cannot open over a later dialog or another page',async()=>{
 for(const change of [context=>context.page='overview',context=>context.dialogRevision++]){
  let finish,opened=false;
  const context=vm.createContext({page:'disk',dialogRevision:0,URLSearchParams,api:()=>new Promise(resolve=>finish=resolve),modal:()=>opened=true});
  vm.runInContext(fs.readFileSync(path.join(__dirname,'../qbclean/static/treemap.js'),'utf8'),context);
  const pending=context.openTreeItem('/data/a');change(context);finish({node:{directory:false}});await pending;
  assert.equal(opened,false);
 }
});

test('map click pins the full name without navigating; hover reuses the drawing and keeps the selection',()=>{
 const nodes=new Map(),handlers=new Map(),opened=[];
 const node=key=>{if(!nodes.has(key))nodes.set(key,{textContent:'',disabled:false,style:{},classList:{toggle(){},add(){}},setAttribute(){},getBoundingClientRect:()=>({left:0,top:0,width:200,height:100})});return nodes.get(key);};
 const context=vm.createContext({page:'disk',document:{addEventListener(){},documentElement:{}},ResizeObserver:class{observe(){}},MutationObserver:class{observe(){}},$:node,$$:()=>[],on:(selector,event,fn)=>handlers.set(selector+':'+event,fn),bytes:n=>n+' bytes'});
 vm.runInContext(fs.readFileSync(path.join(__dirname,'../qbclean/static/treemap.js'),'utf8'),context);
 let paints=0,layouts=0;
 context.paintTreeFocus=()=>paints++;context.drawTree=()=>layouts++;context.activateTreeItem=item=>opened.push(item.path);
 context.bindDiskMap();
 vm.runInContext(`treeBoxes=[{x:0,y:0,w:100,h:100,item:{path:'/data/长文件名称.Full.Name.mkv',name:'长文件名称.Full.Name.mkv',allocated:10}},{x:100,y:0,w:100,h:100,item:{path:'/data/other',name:'other',allocated:20}}];`,context);
 const event=(type,x)=>handlers.get('#disk-treemap:'+type)({clientX:x,clientY:30,pointerType:'mouse'});
 event('click',30);
 assert.equal(node('#treemap-selection-name').textContent,'长文件名称.Full.Name.mkv');
 assert.equal(node('#treemap-selection-path').textContent,'/data/长文件名称.Full.Name.mkv');
 assert.equal(node('#treemap-open').disabled,false);
 assert.equal(opened.length,0);
 event('pointermove',130);
 assert.equal(node('#treemap-selection-name').textContent,'长文件名称.Full.Name.mkv');
 assert.equal(layouts,0);assert.equal(paints,2);
 event('click',130);assert.equal(node('#treemap-selection-name').textContent,'other');
 event('dblclick',130);assert.deepEqual(opened,['/data/other']);
 vm.runInContext('treeBusy=true',context);event('click',30);
 assert.equal(node('#treemap-selection-name').textContent,'other');
});

async function preparedImport(){
 const h=transferHarness(),{context,node,event}=h;
 context.api=async()=>({id:'preview',changes:[{section:'stations',before:{sites:[]},after:{sites:['new']}}]});
 context.setBusy=value=>context.busy=value;
 await context.openSettingsTransfer();
 await event('#transfer-file','change',{target:{files:[{size:10,text:async()=>JSON.stringify({format:'seedharbor-settings',version:1,sections:{stations:{}}})}]}});
 await event('#transfer-preview','click');node('#transfer-confirm').value='确认导入';return h;
}
test('closing an import does not skip effective settings and preset refresh or close a newer dialog',async()=>{
 for(const replace of [false,true]){
  const {context,node,event}=await preparedImport();const calls=[];let finish;
  context.api=async endpoint=>{calls.push(endpoint);if(endpoint==='settings/import/apply')return new Promise(r=>finish=r);return {policy:{sites:{new:{}},path_maps:[{from:'/one',to:'/two'}],aliases:{host:'new'}}};};
  context.clearCleanupSelection=()=>calls.push('clear');context.reload=async()=>calls.push('reload');context.loadCrossPresets=async()=>calls.push('presets');context.toast=()=>{};context.fillSettings=()=>assert.fail('connection form must remain untouched');
  const pending=event('#transfer-apply','click');assert.equal(context.busy,true);
  await event('#transfer-apply','click');assert.equal(calls.length,1);
  node('#dialog').close();if(replace)context.modal('其他详情','编辑中');
  finish({message:'已导入'});await pending;
  assert.deepEqual(calls,['settings/import/apply','clear','bootstrap','reload','presets']);assert.equal(context.busy,false);
  assert.equal(node('#path-maps').value,'/one = /two');assert.equal(context.policy.sites.new!=null,true);
  assert.equal(node('#dialog').open,replace);if(replace)assert.equal(node('#dialog-body').innerHTML,'编辑中');
 }
});
test('a committed import with failed refresh cannot resubmit its consumed preview',async()=>{
 const {context,node,event}=await preparedImport();let writes=0;
 context.api=async endpoint=>{if(endpoint==='settings/import/apply'){writes++;return {message:'ok'}}throw Error('连接中断');};
 context.clearCleanupSelection=()=>{};
 await event('#transfer-apply','click');assert.match(node('#transfer-error').textContent,/配置已导入.*刷新失败/);assert.equal(node('#transfer-apply').disabled,true);
 await event('#transfer-apply','click');assert.equal(writes,1);assert.equal(context.busy,false);
});
test('late diagnostic responses cannot reopen or replace a newer dialog',async()=>{
 for(const failed of [false,true]){
  const {context,node}=transferHarness();let finish;
  context.api=()=>new Promise((resolve,reject)=>finish=failed?reject:resolve);
  const pending=context.showDiagnostics();assert.match(node('#dialog-body').innerHTML,/正在读取/);
  context.modal('正在编辑','保留输入');finish(failed?Error('offline'):{checks:[],directories:[]});await pending;
  assert.equal(node('#dialog-body').innerHTML,'保留输入');
 }
});
