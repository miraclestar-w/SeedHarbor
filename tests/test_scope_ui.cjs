const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const read=file=>fs.readFileSync('qbclean/static/'+file,'utf8');
const plain=value=>JSON.parse(JSON.stringify(value));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve,reject;const promise=new Promise((yes,no)=>{resolve=yes;reject=no});return {promise,resolve,reject};}

function scopeHarness({unchanged=false,pathsChanged=true,scopeJob=false}={}){
 const elements=new Map(),inputs=new Map(),handlers=new Map(),writes=[],reads=[],heldScopes=[];
 const decode=text=>text.replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&amp;/g,'&');
 const node=selector=>{
  if(!elements.has(selector)){
   const element={value:'',checked:false,disabled:false,dataset:{},closest:()=>null,focus(){},setAttribute(){},removeAttribute(){},querySelector:()=>null,querySelectorAll:()=>[],classList:{toggle(){},add(){},remove(){}},addEventListener(type,fn){handlers.set(selector+':'+type,fn);}};
   let html='';
   Object.defineProperty(element,'innerHTML',{get:()=>html,set:value=>{
    html=value;
    const key=selector==='#scope-root-list'?'roots':selector==='#scope-exclude-list'?'excludes':null;
    if(!key)return;
    for(const id of inputs.keys())if(id.startsWith(key+':'))inputs.delete(id);
    for(const match of value.matchAll(/<input\b([^>]*)>/g)){
     const attributes=match[1],index=attributes.match(/data-scope-index="(\d+)"/)[1];
     inputs.set(key+':'+index,{value:decode(attributes.match(/value="([^"]*)"/)[1]),dataset:{scopeKey:key,scopeIndex:index},closest:()=>null});
    }
   }});
   elements.set(selector,element);
  }
  return elements.get(selector);
 };
 const c=vm.createContext({structuredClone,Set,window:{addEventListener(){}},document:{querySelector:node,querySelectorAll:()=>[],addEventListener(){}},setTimeout:()=>0,clearTimeout(){},registerHandler:(selector,event,fn)=>handlers.set(selector+':'+event,fn)});
 const run=code=>vm.runInContext(code,c),app=read('app.js');
 run(read('ui-state.js')+read('crossseed.js')+read('workspace.js')+read('directories.js'));
 run(app.slice(0,app.indexOf("on('body'")));
 run(app.slice(app.indexOf('function protectedReviewHtml('),app.indexOf("on('#preview-button'")));
 // Keep savePolicy -> reload -> render -> renderSettingsSummary -> renderScopeEditor
 // intact. Unrelated panels and external reads have no role in these races.
 run(`on=registerHandler;
  renderReadyPreview=renderCache=renderOverview=renderSites=renderDisk=renderSelection=renderCrossSeed=()=>{};
  loadStationProfiles=async()=>false;loadStorage=async()=>{};maybeRefreshStorage=()=>{};
  globalThis.messages=[];globalThis.notices=[];toast=text=>messages.push(text);notice=text=>notices.push(text);
  policy={scan_roots:['/saved'],extra_roots:[],exclude_paths:['/saved/excluded'],path_maps:[{from:'/downloads',to:'/saved'}],aliases:{'saved.pt':'Saved'},sites:{},include_cross_seed:false};
  savedSitePolicy=structuredClone(policy);
  data={roots:['/saved'],discovered_roots:['/discovered'],tasks:[],disk_files:[],sites:[],cache:{}};
  resetScopeDraft();bindScopeEditor();`);
 const scope=()=>({roots:plain(run('policy.scan_roots||data.discovered_roots')),discovered:['/discovered'],history:[]});
 c.mockApi=(path,body)=>{
  if(path==='policy'||path==='policy?scan_scope=true'){
   const request={...deferred(),path,body,snapshot:plain(body)};writes.push(request);return request.promise;
  }
  reads.push(path);
  if(path==='job')return Promise.resolve({id:'scope-job',kind:'scope',status:'running',message:'统计中',done:0,total:1});
  if(path==='scope')return heldScopes.length?heldScopes.shift().promise:Promise.resolve(scope());
  if(path==='data'||path.startsWith('data?'))return Promise.resolve(unchanged?{unchanged:true}:{...plain(run('data')),roots:scope().roots});
  throw Error('Unexpected API call: '+path);
 };
 run('api=mockApi;');
 const fire=(selector,event,target=node(selector))=>handlers.get(selector+':'+event)({target,preventDefault(){}});
 const edit=(field,value)=>{
  const target=['roots','excludes'].includes(field)?inputs.get(field+':0'):node(field);
  target.value=value;fire('#scope-form','input',target);
 };
 const holdScope=()=>{const request=deferred();heldScopes.push(request);return request;};
 const acceptWrite=(index=0)=>writes[index].resolve({policy:plain(writes[index].snapshot),paths_changed:pathsChanged,scope_job:scopeJob?{id:'scope-job'}:null});
 return {run,c,node,inputs,writes,reads,fire,edit,holdScope,acceptWrite,scope,submit:()=>fire('#scope-form','submit')};
}

const edits={roots:'/draft',excludes:'/draft/excluded','#path-maps':'/downloads = /draft','#site-aliases':'draft.pt = Draft'};
const later={roots:'/new',excludes:'/new/excluded','#path-maps':'/new-downloads = /new','#site-aliases':'new.pt = New'};
function editAll(h,values=edits){for(const [field,value]of Object.entries(values))h.edit(field,value);}
function visible(h,field){return ['roots','excludes'].includes(field)?h.inputs.get(field+':0')?.value:h.node(field).value;}
function assertVisible(h,values){for(const [field,value]of Object.entries(values))assert.equal(visible(h,field),value,field);}
function assertSnapshot(h,index=0,values=edits){
 const body=h.writes[index].body;
 assert.deepEqual(plain(body.scan_roots),[values.roots]);
 assert.deepEqual(plain(body.exclude_paths),[values.excludes]);
 const [from,to]=values['#path-maps'].split(' = '),[alias,name]=values['#site-aliases'].split(' = ');
 assert.deepEqual(plain(body.path_maps),[{from,to}]);assert.deepEqual(plain(body.aliases),{[alias]:name});
}

for(const stage of ['write','scope'])for(const field of [...Object.keys(edits),'all']){
 test(`${field} edits during ${stage} stay visible and unsaved through the real reload/render chain`,async()=>{
  const h=scopeHarness();editAll(h);
  const scope=h.holdScope(),pending=h.submit();
  assert.equal(h.writes.length,1);assert.equal(h.writes[0].path,'policy?scan_scope=true');
  assert.equal(h.node('#scope-form button[type="submit"]').disabled,true);
  if(stage==='scope'){
   h.acceptWrite();await tick();assert.equal(h.reads.filter(p=>p==='scope').length,1);
   assert.equal(h.run('scopeDirty'),false);
  }
  const changed=field==='all'?later:{[field]:later[field]};
  for(const [key,value]of Object.entries(changed))h.edit(key,value);
  await h.submit();assert.equal(h.writes.length,1);
  assertSnapshot(h);
  if(stage==='write'){h.acceptWrite();await tick();}
  assertVisible(h,{...edits,...changed});assert.equal(h.run('scopeDirty'),true);
  scope.resolve(h.scope());await pending;
  assertVisible(h,{...edits,...changed});assert.equal(h.run('scopeDirty'),true);
  assert.match(h.node('#scope-save-hint').textContent,/尚未保存/);
  assert.match(h.c.messages.at(-1),/当前修改尚未保存/);
  assertSnapshot(h);assert.deepEqual(plain(h.run('policy')),h.writes[0].snapshot);
  assert.equal(h.reads.filter(p=>p==='scope').length,1);
  assert.equal(h.node('#scope-form button[type="submit"]').disabled,false);
 });
}

for(const unchanged of [false,true])test(`successful save without further edits becomes saved (${unchanged?'unchanged':'changed'} data)`,async()=>{
 const h=scopeHarness({unchanged,pathsChanged:!unchanged});editAll(h);
 h.edit('roots',' /draft// ');h.edit('#site-aliases',' draft.pt  =  Draft ');
 const scope=h.holdScope(),pending=h.submit();
 await h.submit();assert.equal(h.writes.length,1);
 h.acceptWrite();await tick();
 assert.equal(h.run('scopeDirty'),false);assertVisible(h,edits);
 await h.submit();assert.equal(h.writes.length,1);
 scope.resolve(h.scope());await pending;
 assert.equal(h.run('scopeDirty||scopeSaving||policySaving'),false);
 assert.match(h.node('#scope-save-hint').textContent,/^已保存/);
 assert.equal(h.node('#scope-form button[type="submit"]').disabled,false);
 assertSnapshot(h);assert.equal(h.reads.filter(p=>p==='scope').length,1);
});

test('editing a field back to the submitted value still leaves the later revision unsaved',async()=>{
 const h=scopeHarness();editAll(h);const pending=h.submit();
 h.edit('#site-aliases',later['#site-aliases']);h.edit('#site-aliases',edits['#site-aliases']);
 h.acceptWrite();await pending;
 assertVisible(h,edits);assert.equal(h.run('scopeDirty'),true);
 assert.match(h.node('#scope-save-hint').textContent,/尚未保存/);
});

const structuralEdits={
 'add root':h=>h.fire('#scope-add','click'),
 'add exclusion':h=>h.fire('#scope-exclude-add','click'),
 'remove root':h=>h.fire('#scope-form','click',{closest:()=>({dataset:{scopeRemove:'roots',scopeIndex:'0'}})}),
 'remove exclusion':h=>h.fire('#scope-form','click',{closest:()=>({dataset:{scopeRemove:'excludes',scopeIndex:'0'}})}),
 'import directories':h=>h.fire('#scope-import','click'),
 'automatic mode':h=>h.fire('#scope-auto','change',{checked:true}),
 'history directory':h=>h.run("addHistoryScope('/history')"),
 'reset to previous policy':h=>h.fire('#scope-reset','click')
};
for(const [name,edit]of Object.entries(structuralEdits))test(`${name} during a write is preserved as a newer draft`,async()=>{
 const h=scopeHarness();editAll(h);const pending=h.submit();edit(h);
 const draft=plain(h.run('scopeDraft')),maps=h.node('#path-maps').value,aliases=h.node('#site-aliases').value;
 h.acceptWrite();await pending;
 assert.deepEqual(plain(h.run('scopeDraft')),draft);
 assert.equal(h.node('#path-maps').value,maps);assert.equal(h.node('#site-aliases').value,aliases);
 assert.equal(h.run('scopeDirty'),true);assertSnapshot(h);
 assert.match(h.node('#scope-save-hint').textContent,/尚未保存/);
});

test('write failure preserves the latest draft and cleanup selection, then allows a fresh retry',async()=>{
 const h=scopeHarness();editAll(h);h.run("selected.add('task');orphans.add('/orphan');crossSelected.add('resource');activePlan={id:'plan'};");
 const pending=h.submit();editAll(h,later);
 const rejected=assert.rejects(pending,/write offline/);h.writes[0].reject(Error('write offline'));await rejected;
 assertVisible(h,later);assert.equal(h.run('scopeDirty'),true);
 assert.equal(h.run('scopeSaving||policySaving'),false);assert.equal(h.reads.length,0);
 assert.equal(h.run('selected.size+orphans.size+crossSelected.size'),3);assert.equal(h.run('activePlan.id'),'plan');
 assert.equal(h.run('policy.scan_roots[0]'),'/saved');assert.equal(h.node('#scope-form button[type="submit"]').disabled,false);
 assert.doesNotMatch(h.c.messages.join('\n'),/已保存/);
 const retry=h.submit();assert.equal(h.writes.length,2);assertSnapshot(h,1,later);
 h.acceptWrite(1);await retry;
 assertVisible(h,later);assert.equal(h.run('scopeDirty'),false);
 assert.equal(h.run('selected.size+orphans.size+crossSelected.size'),0);assert.equal(h.run('activePlan'),null);
});

for(const stage of ['none','write','scope'])test(`scope read failure after a successful write distinguishes saved settings from ${stage} edits`,async()=>{
 const h=scopeHarness();editAll(h);const scope=h.holdScope(),pending=h.submit();
 if(stage==='write')editAll(h,later);
 h.acceptWrite();await tick();
 if(stage==='scope')editAll(h,later);
 scope.reject(Error('scope offline'));await pending;
 assertVisible(h,stage==='none'?edits:later);assertSnapshot(h);
 assert.equal(h.run('policy.scan_roots[0]'),'/draft');assert.equal(h.run('scopeDirty'),stage!=='none');
 assert.equal(h.run('scopeSaving||policySaving'),false);
 assert.match(h.node('#scope-save-hint').textContent,/已保存.*统计读取失败.*scope offline/);
 assert.match(h.c.messages.at(-1),/已保存.*统计读取失败.*scope offline/);
 if(stage!=='none')assert.match(h.node('#scope-save-hint').textContent,/尚未保存/);
 assert.equal(h.writes.length,1);assert.equal(h.node('#scope-form button[type="submit"]').disabled,false);
 const retry=h.submit();
 if(stage==='none')assert.equal(h.writes.length,1);
 else {assert.equal(h.writes.length,2);assertSnapshot(h,1,later);h.acceptWrite(1);}
 await retry;
 assert.equal(h.run('scopeDirty'),false);assert.doesNotMatch(h.node('#scope-save-hint').textContent,/读取失败/);
});

test('read-only retry never resends a saved policy and preserves edits made during that retry',async()=>{
 const h=scopeHarness();editAll(h);const scope=h.holdScope(),pending=h.submit();
 h.acceptWrite();await tick();scope.reject(Error('scope offline'));await pending;
 assert.equal(h.node('#scope-form button[type="submit"]').textContent,'重试读取统计');
 const retryScope=h.holdScope(),retry=h.submit();await tick();
 editAll(h,later);await h.submit();assert.equal(h.writes.length,1);
 retryScope.resolve(h.scope());await retry;
 assertVisible(h,later);assert.equal(h.run('scopeDirty'),true);
 assert.match(h.node('#scope-save-hint').textContent,/尚未保存/);
 assert.doesNotMatch(h.node('#scope-save-hint').textContent,/读取失败/);
 assert.equal(h.writes.length,1);
});

test('a successful regular refresh clears a previous scope read error without resaving or losing edits',async()=>{
 const h=scopeHarness();editAll(h);const scope=h.holdScope(),pending=h.submit();
 h.acceptWrite();await tick();scope.reject(Error('scope offline'));await pending;
 editAll(h,later);
 await h.run('reload()');
 assertVisible(h,later);assert.equal(h.run('scopeDirty'),true);
 assert.doesNotMatch(h.node('#scope-save-hint').textContent,/读取失败/);
 assert.equal(h.writes.length,1);
});

test('saving site rules cannot overwrite unsaved scope aliases during its reload',async()=>{
 const h=scopeHarness();editAll(h);const pending=h.run('savePolicy()');
 assert.equal(h.node('#scope-form button[type="submit"]').disabled,true);
 h.edit('#site-aliases',later['#site-aliases']);h.acceptWrite();await pending;
 assertVisible(h,{...edits,'#site-aliases':later['#site-aliases']});assert.equal(h.run('scopeDirty'),true);
 assert.equal(h.node('#scope-form button[type="submit"]').disabled,false);
});

test('invalid mappings keep the draft retryable without starting a write',async()=>{
 const h=scopeHarness();editAll(h);h.edit('#path-maps','invalid');
 await assert.rejects(h.submit(),/来源 = 目标/);
 assert.equal(h.writes.length,0);assert.equal(h.run('scopeSaving||policySaving'),false);
 assert.equal(h.run('scopeDirty'),true);assert.equal(h.node('#path-maps').value,'invalid');
 h.edit('#path-maps',edits['#path-maps']);const pending=h.submit();h.acceptWrite();await pending;
 assert.equal(h.run('scopeDirty'),false);
});

for(const failRead of [false,true])test(`a saved scope job keeps polling and preserves newer inputs when the scope read ${failRead?'fails':'succeeds'}`,async()=>{
 const h=scopeHarness({scopeJob:true});editAll(h);const scope=h.holdScope(),pending=h.submit();
 h.acceptWrite();await tick();editAll(h,later);
 if(failRead)scope.reject(Error('scope offline'));else scope.resolve(h.scope());
 await pending;
 assertVisible(h,later);assert.equal(h.run('scopeDirty'),true);assertSnapshot(h);
 assert.equal(h.reads.filter(p=>p==='job').length,1);
 assert.equal(h.run('busy'),true);assert.equal(h.run('lastJobId'),'scope-job');
 assert.equal(h.run('scopeSaving||policySaving'),false);
 assert.equal(h.node('#scope-form button[type="submit"]').disabled,true);
 if(failRead)assert.match(h.node('#scope-save-hint').textContent,/已保存.*统计读取失败/);
 await h.submit();assert.equal(h.writes.length,1);
});
