'use strict';
const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const read=name=>fs.readFileSync('qbclean/static/'+name,'utf8');
function random(seed){let state=seed;return n=>{state=(Math.imul(state,1664525)+1013904223)>>>0;return (state>>>8)%n;};}
function context(){
 const dialog={open:true,close(){this.open=false;}};
 const c=vm.createContext({Set,Map,dialogRevision:1,page:'crossseed',pageRevision:1,busy:false,$:()=>dialog});
 vm.runInContext(read('ui-state.js')+read('crossseed.js')+read('cross-tools.js')+read('workspace.js'),c);
 return {c,dialog,run:code=>vm.runInContext(code,c)};
}
test('generated selection: keeping more sites only removes resources; inversion is involutive',()=>{
 const h=context();
 for(let seed=1;seed<=500;seed++){
  const rng=random(seed),groups=Array.from({length:1+rng(80)},(_,i)=>({id:String(i),sites:['a','b','c','d'].filter(()=>rng(2)),site_count:2,search:'film',selectable:!!rng(2)}));
  const keep=new Set(['a','b','c','d'].filter(()=>rng(2))),more=new Set([...keep,'d']);
  Object.assign(h.c,{groups,keep,more});
  const actual=Array.from(h.run('filterCrossResources(groups,keep)'),g=>g.id);
  assert.deepEqual(actual,groups.filter(g=>g.sites.every(s=>!keep.has(s))).map(g=>g.id),`seed ${seed}`);
  assert.ok(Array.from(h.run('filterCrossResources(groups,more)'),g=>g.id).every(id=>actual.includes(id)));
  h.c.universe=new Set(groups.filter(g=>g.selectable).map(g=>g.id));h.c.selected=new Set([...h.c.universe].filter(()=>rng(2)));
  assert.deepEqual([...h.run('invertChoices(universe,invertChoices(universe,selected))')].sort(),[...h.c.selected].sort());
 }
});
test('generated space summaries count each resource once and partition known bytes',()=>{
 const h=context();
 for(let seed=1;seed<=500;seed++){
  const rng=random(seed),groups=Array.from({length:1+rng(50)},(_,i)=>{
   const known=!!rng(4),freed=rng(100000),held=rng(100000);
   return {id:String(i),sites:['a','b','c'].filter(()=>rng(2)),allocated:known?freed+held:null,
    estimated_reclaim:known?freed:null,retained_by_hardlinks:known?held:null,task_count:1+rng(8),eligible:!!rng(2)};
  });
  h.c.groups=groups;h.c.keep=new Set(['a','b']);
  const once=h.run('selectionBenefit(groups)'),twice=h.run('selectionBenefit([...groups,...groups])');
  assert.equal(JSON.stringify(once),JSON.stringify(twice));
  assert.equal(once.reclaim+once.hardlinks,groups.reduce((n,g)=>n+(g.allocated||0),0));
  const coverage=h.run('coverageComparison(groups,keep)');
  const covered=groups.filter(g=>g.sites.some(s=>h.c.keep.has(s)));
  assert.equal(coverage.amount,covered.some(g=>g.allocated==null)?null:covered.reduce((n,g)=>n+g.allocated,0));
 }
});
test('generated request interleavings never give a stale response current authority',()=>{
 for(let seed=1;seed<=100;seed++){
  const h=context(),rng=random(seed),latest=new Map(),handles=[];
  for(let step=0;step<100;step++){
   const key='resource-'+rng(4);h.c.key=key;
   const handle=h.run('latestRequest(key)');latest.set(key,handles.length);handles.push({key,handle});
   // Completion order is independent from request order.
   for(let i=0;i<5;i++){
    const index=rng(handles.length),entry=handles[index];
    assert.equal(entry.handle.current(),latest.get(entry.key)===index,`seed ${seed}, step ${step}`);
   }
  }
 }
});
test('generated dialog sessions cannot close a later dialog or double-submit a pending mutation',async()=>{
 for(let seed=1;seed<=100;seed++){
  const h=context(),rng=random(seed);let writes=0,resolve;
  h.c.action=()=>{writes++;return new Promise(done=>{resolve=done;});};
  const session=h.run('dialogSession()'),submit=h.run("dialogAction('#dialog',action,'write')"),pending=submit();
  for(let i=0;i<1+rng(15);i++)await submit();
  assert.equal(writes,1);
  h.c.dialogRevision+=1+rng(5);h.dialog.open=true;session.close();
  assert.equal(h.dialog.open,true);assert.equal(session.current(),false);
  resolve();await pending;await submit();assert.equal(writes,1);
 }
});
