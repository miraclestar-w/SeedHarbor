const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const read=file=>fs.readFileSync('qbclean/static/'+file,'utf8');
function harness(){
 const elements=new Map(),handlers=new Map();
 const node=selector=>{if(!elements.has(selector))elements.set(selector,{value:'',checked:false,disabled:false,dataset:{},setAttribute(){},removeAttribute(){},querySelector(){return null},querySelectorAll(){return []},classList:{toggle(){},add(){},remove(){}},addEventListener(type,fn){handlers.set(selector+':'+type,fn);},close(){this.open=false},showModal(){this.open=true}});return elements.get(selector);};
 const c=vm.createContext({structuredClone,Set,window:{addEventListener(){}},document:{querySelector:node,querySelectorAll:()=>[],addEventListener(){}},setTimeout:()=>0,clearTimeout(){}});
 vm.runInContext(read('ui-state.js')+read('crossseed.js')+read('workspace.js')+read('directories.js'),c);
 const app=read('app.js');vm.runInContext(app.slice(0,app.indexOf("on('body'")),c);
 vm.runInContext(app.slice(app.indexOf('function protectedReviewHtml('),app.indexOf("on('#preview-button'")),c);
 vm.runInContext(`policy={sites:{},aliases:{},include_cross_seed:false};savedSitePolicy=structuredClone(policy);data={sites:[{id:'a',name:'站甲',rule:{mode:'rules',thresholds:{protect_days:30}}}]};globalThis.calls=[];api=async(path,body)=>{calls.push({path,body});return {policy:structuredClone(body),paths_changed:false}};reload=async()=>{};renderSelection=()=>{};`,c);
 return {c,node,handlers,run:code=>vm.runInContext(code,c)};
}
test('policy save clears resource, task and orphan selections only after success',async()=>{
 const h=harness();h.run("crossSelected.add('group');selected.add('task');orphans.add('/file');activePlan={id:'old'};policy.sites.a={mode:'keep',thresholds:{protect_days:30}};");
 assert.equal(h.run('siteRulesDirty()'),true);
 await h.run('savePolicy()');
 assert.equal(h.run('crossSelected.size+selected.size+orphans.size'),0);
 assert.equal(h.run('activePlan'),null);assert.equal(h.run('siteRulesDirty()'),false);
 assert.equal(h.c.calls.length,1);
});
test('cache status explains the stale reason and clears it after a successful sync',()=>{
 const h=harness();
 h.run("data={tasks:[],cache:{needs_refresh:true,refresh_reason:'同步期间任务路径发生变化'}};renderCache();");
 assert.equal(h.node('#cache-status-toggle').textContent,'数据待同步');
 assert.equal(h.node('#cache-summary').textContent,'同步期间任务路径发生变化');
 h.run('data.cache.needs_refresh=false;renderCache();');
 assert.equal(h.node('#cache-status-toggle').textContent,'本地缓存');
 assert.match(h.node('#cache-summary').textContent,/本地缓存/);
});
test('finished sync uses refreshed data before announcing success or remaining changes',async()=>{
 for(const stale of [true,false]){
  const h=harness();
  h.run(`busy=true;lastJobId='sync';setBusy=value=>{busy=value};globalThis.messages=[];globalThis.notices=[];
   toast=text=>messages.push(text);notice=text=>notices.push(text);loadHistoryStats=async()=>{};
   api=async path=>path==='job'?{id:'sync',status:'done'}:{policy:{sites:{}}};
   data.cache={needs_refresh:${!stale}};
   reload=async()=>{data.cache={needs_refresh:${stale},refresh_reason:'任务范围已变化'}};`);
  await h.run('poll()');
  assert.equal(h.run('busy'),false);
  assert.equal(h.c.messages.length,stale?0:1);
  assert.equal(h.c.notices.at(-1),stale?'任务范围已变化':'');
 }
});
test('failed policy save keeps pending choices and does not claim the rule was saved',async()=>{
 const h=harness();h.run("crossSelected.add('group');policy.sites.a={mode:'keep',thresholds:{protect_days:30}};api=async()=>{throw Error('offline')};");
 await assert.rejects(h.run('savePolicy()'),/offline/);
 assert.equal(h.run('crossSelected.size'),1);assert.equal(h.run('siteRulesDirty()'),true);
 assert.equal(h.run('policySaving'),false);
});
test('preview shows a pending state immediately, blocks repeat clicks and preserves selection',async()=>{
 const h=harness();
 h.run(`globalThis.messages=[];globalThis.resolvePreview=null;crossSelected.add('resource');
  setBusy=value=>{busy=value};notice=()=>{};previewProgress=job=>messages.push(job.message);poll=async()=>{};
  api=(path,body)=>{calls.push({path,body});return new Promise(resolve=>{resolvePreview=resolve})};`);
 const pending=h.run('previewSelection(true,{resource_ids:["resource"]})');
 assert.equal(h.run('previewPending&&busy'),true);
 assert.match(h.c.messages[0],/提交/);assert.equal(h.c.calls[0].path,'preview');
 await h.run('previewSelection(true,{resource_ids:["resource"]})');assert.equal(h.c.calls.length,1);
 h.c.resolvePreview({id:'job',status:'running',kind:'preview'});await pending;
 assert.equal(h.run('crossSelected.size'),1);assert.equal(h.run('lastJobId'),'job');
});
test('preview completion displays review and preview failure leaves choices retryable',async()=>{
 for(const failed of [false,true]){
  const h=harness();h.run(`previewPending=true;busy=true;crossSelected.add('resource');
   globalThis.titles=[];globalThis.review=null;modal=(title)=>titles.push(title);notice=()=>{};
   showPlan=plan=>{review=plan};setBusy=value=>{busy=value};api=async path=>({id:'plan',hashes:['a']});`);
  await h.run(`pollPreview({id:'job',kind:'preview',status:'${failed?'error':'done'}',message:'NAS 连接失败',result_id:'plan'})`);
  assert.equal(h.run('previewPending||busy'),false);assert.equal(h.run('crossSelected.size'),1);
  if(failed)assert.equal(h.c.titles[0],'清理预览未完成');else assert.equal(h.c.review.id,'plan');
 }
});
test('protected review names the local policy and expands reasons without prechecking consent',()=>{
 const h=harness();const html=h.run(`protectedReviewHtml({overridden_tasks:[{name:'Movie',reasons:['站甲：本工具设置了 30 天；还剩 22 天']}]})`);
 assert.match(html,/本工具/);assert.match(html,/H&amp;R/);assert.match(html,/<details open>/);
 assert.match(html,/还剩 22 天/);assert.doesNotMatch(html,/<input[^>]*checked/);
});
test('unsaved rules prevent preview and refresh from silently using/discarding drafts',async()=>{
 const h=harness();h.run("policy.sites.a={mode:'keep',thresholds:{protect_days:30}};");
 await assert.rejects(h.run('previewSelection(false,{resource_ids:["a"]})'),/尚未保存/);
 await assert.rejects(h.run('launch("refresh")'),/保存或撤销/);
 assert.equal(h.c.calls.length,0);
});
test('failed threshold save does not mutate the effective policy or original defaults',async()=>{
 const h=harness();h.run("api=async()=>{throw Error('invalid threshold')};openThreshold('a');");
 const before=h.run('JSON.stringify(policy)');
 const elements={};for(const key of ['protect_days','idle_days','seed_days','uploaded_gib','ratio','large_gib','large_ratio'])elements[key]={value:999999};
 for(const key of ['idle_enabled','cumulative_enabled','large_enabled'])elements[key]={checked:true};
 h.handlers.get('#threshold-form:submit')({preventDefault(){},target:{elements}});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(h.run('JSON.stringify(policy)'),before);
 assert.equal(h.run('data.sites[0].rule.thresholds.protect_days'),30);
});
test('switching to automatic scope preserves manual history and normalizes duplicates',()=>{
 const h=harness();const result=h.run("automaticScope({roots:[' /history/ ','/downloads//movies/','/downloads/movies'],excludes:[],extraRoots:[]},['/downloads'])");
 assert.deepEqual(Array.from(result.roots),['/downloads','/history']);
 assert.deepEqual(Array.from(result.extraRoots),['/history']);
 const retained=h.run("automaticScope({roots:['/history','/downloads'],excludes:[],extraRoots:['/history']},['/history','/downloads'])");
 assert.deepEqual(Array.from(retained.extraRoots),['/history']);
 const removed=h.run("automaticScope({roots:['/downloads'],excludes:[],extraRoots:['/history']},['/downloads'])");
 assert.deepEqual(Array.from(removed.extraRoots),[]);
});
test('importing a parent scope compacts children without losing manual directories',()=>{
 const h=harness();assert.deepEqual(Array.from(h.run("scopeCompact(['/downloads/a/','/downloads','/history'],['/downloads/b'])")),['/downloads','/history']);
 assert.deepEqual(Array.from(h.run("scopeCompact(['///','/data'])")),['/']);
});
test('only enabled downloaders require a URL in the connection form',()=>{
 const h=harness(),elements={qb_enabled:{checked:true},transmission_enabled:{checked:false},qb_url:{required:false},transmission_url:{required:true}};
 h.node('#connection-form').elements=elements;h.run('renderConnectionOptions()');
 assert.equal(elements.qb_url.required,true);assert.equal(elements.transmission_url.required,false);
 elements.qb_enabled.checked=false;elements.transmission_enabled.checked=true;h.run('renderConnectionOptions()');
 assert.equal(elements.qb_url.required,false);assert.equal(elements.transmission_url.required,true);
});

test('historical directory additions remain manual extras without widening excluded ranges',()=>{
 const h=harness();h.run("scopeDraft={auto:true,roots:['/data'],extraRoots:[],excludes:['/private']};renderScopeEditor=()=>{};");
 assert.throws(()=>h.run("addHistoryScope('/private/movies')"),/排除/);
 assert.throws(()=>h.run("addHistoryScope('/')"),/根目录/);
 h.run("addHistoryScope('/old');addHistoryScope('/old');");
 assert.deepEqual(Array.from(h.run('scopeDraft.roots')),['/data','/old']);
 assert.deepEqual(Array.from(h.run('scopeDraft.extraRoots')),['/old']);
 assert.equal(h.run('scopeDraft.auto&&scopeDirty'),true);
 assert.equal(h.run("historyScopeState('/data/movie',scopeDraft)"),'included');
 assert.equal(h.run("historyScopeState('/database',scopeDraft)"),'outside');
});

test('ledger searching neither dirties nor implicitly submits directory settings',()=>{
 const h=harness();h.run('bindScopeEditor();scopeDirty=false;');
 h.handlers.get('#scope-form:input')({target:{closest:()=>true}});
 assert.equal(h.run('scopeDirty'),false);
 let prevented=false;
 h.handlers.get('#scope-history-search:keydown')({key:'Enter',preventDefault(){prevented=true;}});
 assert.equal(prevented,true);assert.equal(h.c.calls.length,0);
});

function siteDetailHarness(){
 const h=harness();h.run("Object.assign(data.sites[0],{size:999,uploaded:100,count:2,tracker_count:2,hosts:['a.pt'],recognized:true});");
 return h;
}
test('station dialog edits stay local until save and only persist the chosen site',async()=>{
 const h=siteDetailHarness();h.run("openSiteDetails('a');");h.node('#site-detail-mode').value='keep';
 assert.equal(h.run('siteRulesDirty()'),false);assert.equal(h.c.calls.length,0);
 h.handlers.get('#site-detail-policy:submit')({preventDefault(){}});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(h.c.calls.length,1);assert.equal(h.c.calls[0].body.sites.a.mode,'keep');
 assert.equal(h.c.calls[0].body.sites.a.thresholds.protect_days,30);
});
test('station dialog failed save retains the old effective policy and selection',async()=>{
 const h=siteDetailHarness();h.run("crossSelected.add('resource');api=async()=>{throw Error('offline')};openSiteDetails('a');");h.node('#site-detail-mode').value='exit';
 h.handlers.get('#site-detail-policy:submit')({preventDefault(){}});await new Promise(resolve=>setImmediate(resolve));
 assert.equal(h.run('policy.sites.a'),undefined);assert.equal(h.run('data.sites[0].rule.mode'),'rules');
 assert.equal(h.run('crossSelected.size'),1);assert.equal(h.run('policySaving'),false);
});
test('history count separates filtered results and total with zero result supported',()=>{
 const h=harness();h.run(read('history.js'));
 h.run("historyItems=[{id:'a',status:'done',started:1},{id:'b',status:'error',started:2,error:'changed'},{id:'c',status:'interrupted',started:3}];renderHistoryList();");
 assert.equal(h.node('#history-count').textContent,'共 3 条记录');
 h.run("historyState='error';renderHistoryList();");assert.equal(h.node('#history-count').textContent,'找到 2 条 / 共 3 条');
 h.run("historyQuery='missing';renderHistoryList();");assert.equal(h.node('#history-count').textContent,'找到 0 条 / 共 3 条');
 h.run("historyItems=[];historyState='all';historyQuery='';renderHistoryList();");assert.equal(h.node('#history-count').textContent,'共 0 条记录');
});

test('connection cards expose full-card state and preserve disabled connections during checks',()=>{
 const h=harness();for(const name of ['qb','transmission','nas'])h.node('#health-'+name).dataset={};
 h.run("connectionHealth={qb:{status:'online',checked_at:Date.now()/1000},transmission:{status:'disabled'},nas:{status:'offline',checked_at:Date.now()/1000}};renderConnectionHealth();");
 assert.equal(h.node('#health-qb').dataset.state,'online');assert.equal(h.node('#health-nas').dataset.state,'offline');
 h.run('connectionCheckPending=true;renderConnectionHealth();');
 assert.equal(h.node('#health-qb').dataset.state,'checking');assert.match(h.node('#health-qb').innerHTML,/检查中/);
 assert.equal(h.node('#health-transmission').dataset.state,'disabled');
 h.run('connectionCheckPending=false;connectionHealth.qb.checked_at-=200;renderConnectionHealth();');
 assert.equal(h.node('#health-qb').dataset.state,'stale');
});

test('tier editor escapes user labels and disables removal of assigned tiers',()=>{
 const h=harness();
 const html=h.run(`profileGroupRows([{id:'custom:main',label:'<img onerror=x>',color:'gold',custom:true}],['custom:main'])`);
 assert.ok(html.includes('&lt;img onerror=x&gt;'));assert.ok(!html.includes('<img'));
 assert.match(html,/data-group-remove[^>]+disabled/);
});

test('validation toast formats messages without serializing input or context',()=>{
 const h=harness();
 const message=h.run(`validationMessage([{loc:['body'],msg:'请至少启用一个下载器',input:{ssh_password:'SECRET'},ctx:{secret:'SECRET'}}])`);
 assert.equal(message,'请至少启用一个下载器');
 assert.equal(h.run(`validationMessage({input:'SECRET'})`),'请求未完成，请检查输入或连接');
});

test('uncertain cleanup appears in history error filters and exposes read-only reconciliation',()=>{
 const h=harness();vm.runInContext(read('history.js'),h.c);
 const rows=h.run(`filterHistoryRows([{status:'unknown',started:1,error:'',pending:1},{status:'done',started:1,error:''}],'error','')`);
 assert.equal(rows.length,1);assert.equal(rows[0].status,'unknown');
 assert.match(read('history.js'),/核对结果/);assert.match(read('history.js'),/不再执行删除/);
});

test('unchanged response keeps large data objects and selections without parsing JSON',async()=>{
 const h=harness(),source=read('app.js');
 h.run(source.slice(source.indexOf('async function reload('),source.indexOf('function renderSettingsSummary(')));
 h.run(`data={etag:'"current"',revision:'v1',tasks:[{hash:'a',selectable:true}],disk_files:[{path:'/orphan',orphan:true}],sites:[]};globalThis.priorData=data;selected.add('a');orphans.add('/orphan');
  loadStationProfiles=async()=>false;render=()=>{throw Error('unchanged data must not rebuild tables')};renderSettingsSummary=()=>{};renderCache=()=>{};loadStorage=async()=>{};api=async(path,body,method,headers)=>{calls.push({path,headers});return path==='scope'?{}:{unchanged:true}};`);
 await h.run('reload()');
 assert.equal(h.run('data===priorData'),true);assert.equal(h.run('selected.has("a")&&orphans.has("/orphan")'),true);
 assert.equal(h.c.calls[0].headers['If-None-Match'],'"current"');
});
test('HTTP 304 never attempts JSON parsing',async()=>{
 const h=harness(),source=read('app.js');h.run(source.slice(source.indexOf('async function api('),source.indexOf('function toast(')));
 h.run(`fetch=async()=>({status:304,json(){throw Error('empty response must not be parsed')}});`);
 assert.equal((await h.run('api("data")')).unchanged,true);
});
test('resource-only selection leaves the station grid alone and refilters selected-only view',()=>{
 const h=harness();h.run(`globalThis.events=[];renderCrossSeed=()=>events.push('full');applyCrossTableFilters=()=>events.push('filter');refreshCrossSelectionRows=()=>events.push('rows');queueCrossSummary=()=>events.push('summary');activePlan={id:'old'};`);
 h.run('resourceSelectionChanged()');assert.deepEqual(Array.from(h.c.events),['rows','summary']);assert.equal(h.run('activePlan'),null);
 h.node('#cross-only-selected').checked=true;h.run('events=[];resourceSelectionChanged()');assert.deepEqual(Array.from(h.c.events),['filter','rows','summary']);
});
test('repeated running-job polls do not rebuild the resource table',()=>{
 const h=harness();h.run(`globalThis.renders=0;busy=true;renderCrossSeed=()=>renders++;setBusy(true);setBusy(true);`);assert.equal(h.c.renders,0);
});
test('result panel distinguishes signed filesystem change from estimated reclaim',()=>{
 const h=harness();vm.runInContext(read('history.js'),h.c);
 const html=h.run("historySpace({summary:{},planned:{files:2},planned_reclaim:1000,estimated_reclaim:500,space:{net_change:-1024,volumes:[]}})");
 assert.match(html,/−1.0 KiB/);assert.match(html,/磁盘可用空间净变化/);assert.match(html,/不等于本次删除释放量/);
 assert.equal(h.run('signedSpace(null)'),'无法比较');assert.equal(h.run('signedSpace(0)'),'0 B');
});
test('Windows drive and UNC directory inputs keep their meaning',()=>{
 const h=harness();
 assert.equal(h.run('scopePath("D:\\\\Downloads\\\\Movie")'),'d:/downloads/movie');
 assert.equal(h.run('scopePath("\\\\\\\\NAS\\\\Share\\\\Downloads")'),'//nas/share/downloads');
 assert.equal(h.run('scopePath("/Volumes/Media")'),'/Volumes/Media');
});
test('multiple disks render separate capacities and escape directory names',()=>{
 const h=harness();
 h.run(`storageInfo={volumes:[{path:'/disk1',total:1000,free:300,available:200,directories:['/disk1/<script>']},{path:'/disk2',total:2000,free:1000,available:900,directories:['/disk2/data']}],stale:false};renderStorage();`);
 const html=h.node('#storage-volumes').innerHTML;
 assert.equal((html.match(/class="storage-volume"/g)||[]).length,2);
 assert.match(html,/磁盘 \/ 卷 1/);assert.match(html,/磁盘 \/ 卷 2/);
 assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/<script>/);
 assert.match(html,/value="70"/);assert.match(html,/value="50"/);
});
test('cleanup and verification completion automatically opens the relevant result',async()=>{
 for(const kind of ['execute','verify']){
  const h=harness();
  h.run(`busy=true;lastJobId='job';setBusy=value=>{busy=value};notice=()=>{};toast=()=>{};loadHistoryStats=async()=>{};refreshStorage=()=>{};globalThis.opened=[];openHistoryDetail=async id=>opened.push(id);api=async path=>path==='job'?{id:'job',status:'done',kind:'${kind}',plan_id:'reviewed'}:{policy:{sites:{}}};reload=async()=>{};`);
  await h.run('poll()');assert.deepEqual(Array.from(h.c.opened),['reviewed']);
 }
});

test('capacity failure retains last readings, backs off automatic retries, and allows manual retry',async()=>{
 const h=harness();h.run(`storageInfo={volumes:[{path:'/disk',total:100,available:40}],checked_at:1,stale:false};api=async()=>{calls.push('refresh');throw Error('offline')};`);
 await h.run('refreshStorage()');
 assert.equal(h.run('storageInfo.volumes[0].available'),40);
 assert.equal(h.run('storageRefreshDue()'),false);assert.equal(h.run('storageFailures'),1);
 assert.match(h.node('#storage-note').textContent,/更新失败.*上次成功/);
 await h.run('refreshStorage()');assert.equal(h.c.calls.length,1);
 await h.run('refreshStorage(true)');assert.equal(h.c.calls.length,2);
 assert.equal(h.run('storageFailures'),2);
});
test('capacity request from old scope cannot replace new scope cache',async()=>{
 const h=harness();h.run(`globalThis.finishCapacity=null;api=(path,body)=>body?new Promise(r=>finishCapacity=r):Promise.resolve({scope:['new',['/new']],volumes:[{path:'/new',total:20,available:10}],stale:false});`);
 const pending=h.run('refreshStorage(true)');await h.run('loadStorage()');
 h.c.finishCapacity({scope:['old',['/old']],volumes:[{path:'/old'}]});await pending;
 assert.equal(h.run('storageInfo.volumes[0].path'),'/new');assert.equal(h.run('storageReading'),false);
});
test('read-only history verification never reloads tasks or capacity and preserves the plan',async()=>{
 const h=harness();h.run(`busy=true;lastJobId='verify';activePlan={id:'reviewed'};globalThis.opened=[];setBusy=v=>busy=v;notice=()=>{};toast=()=>{};
 api=async path=>{calls.push(path);return {id:'verify',kind:'verify',status:'done',plan_id:'old'}};
 reload=async()=>{throw Error('unnecessary reload')};loadHistoryStats=async()=>{throw Error('unnecessary stats')};refreshStorage=()=>{throw Error('unnecessary SSH')};openHistoryDetail=async id=>opened.push(id);`);
 await h.run('poll()');assert.deepEqual(Array.from(h.c.calls),['job']);assert.deepEqual(Array.from(h.c.opened),['old']);assert.equal(h.run('activePlan.id'),'reviewed');assert.equal(h.run('busy'),false);
});
test('transient progress errors keep actions locked and schedule recovery',async()=>{
 const h=harness();h.run(`busy=true;lastJobId='running';previewPending=true;globalThis.retries=[];setTimeout=(fn,ms)=>{retries.push(ms);return 1};api=async()=>{throw Error('network')};`);
 await h.run('poll()');assert.equal(h.run('busy&&previewPending'),true);assert.deepEqual(Array.from(h.c.retries),[3500]);assert.match(h.node('#notice').textContent,/自动重试/);
});
test('launch locks immediately before the request so a second click cannot submit twice',async()=>{
 const h=harness();h.run(`globalThis.finishLaunch=null;setBusy=v=>busy=v;poll=async()=>{};api=(path)=>{calls.push(path);return new Promise(r=>finishLaunch=r)};`);
 const pending=h.run("launch('details')");assert.equal(h.run('busy'),true);await h.run("launch('details')");assert.deepEqual(Array.from(h.c.calls),['details']);h.c.finishLaunch({id:'new'});await pending;
});
test('unchanged resource filters preserve table page and changed selection refilters selected view',()=>{
 const h=harness();h.run(`crossTableReady=true;crossRenderedResources=[];crossSites=new Set();renderResourceFilterChips=()=>{};queueCrossSummary=()=>{};crossTable={setFilter(){calls.push('filter')},getColumns(){return []}};`);
 h.node('#cross-kind').value='all';h.run('applyCrossTableFilters();applyCrossTableFilters();crossSelected.add("r");applyCrossTableFilters();');assert.equal(h.c.calls.length,1);
 h.node('#cross-only-selected').checked=true;h.run('applyCrossTableFilters();crossSelected.add("r2");applyCrossTableFilters();');assert.equal(h.c.calls.length,3);
 h.run('crossRenderedResources=[];applyCrossTableFilters();');assert.equal(h.c.calls.length,4);
});
test('late history responses cannot reopen a closed dialog or replace a newer detail',async()=>{
 const h=harness();h.run(read('history.js'));h.run(`globalThis.finishHistory=null;api=()=>new Promise(r=>finishHistory=r);`);
 const pending=h.run("openHistoryDetail('old')");h.node('#dialog').close();h.c.finishHistory({summary:{}});await pending;assert.equal(h.node('#dialog').open,false);
 const another=h.run("openHistoryDetail('old')");h.run("modal('newer','new content')");h.c.finishHistory({summary:{}});await another;assert.equal(h.node('#dialog-title').textContent,'newer');assert.equal(h.node('#dialog-body').innerHTML,'new content');
});

test('large resource dialog pages related tasks and preserves search and page on return',()=>{
 const h=harness();h.run(`releaseDetail=()=>'';sharingDetail=()=>'';officialBadge=()=>'';releasePresentation=()=>({});
 const members=Array.from({length:123},(_,i)=>({hash:'t'+i,name:'Movie '+i,uploaded:i,sites:['a'],save_path:'/data',ratio:1,seeding_time:86400}));
 crossResources=()=>[{id:'large',members,task_count:123,site_count:1}];openCrossGroup('large');`);
 assert.equal((h.node('#resource-task-body').innerHTML.match(/<tr>/g)||[]).length,50);assert.match(h.node('#resource-task-count').textContent,/1 \/ 3/);
 h.handlers.get('#resource-task-next:click')({});assert.match(h.node('#resource-task-count').textContent,/2 \/ 3/);
 h.run("modal('task','details');openCrossGroup('large',true)");assert.match(h.node('#resource-task-count').textContent,/2 \/ 3/);
 h.handlers.get('#resource-task-search:input')({target:{value:'Movie 122'}});assert.equal((h.node('#resource-task-body').innerHTML.match(/<tr>/g)||[]).length,1);assert.match(h.node('#resource-task-count').textContent,/1 \/ 123/);
});
test('task reference responses cannot overwrite a later dialog',async()=>{
 const h=harness();h.run(`releaseDetail=()=>'';data={files_complete:true,tasks:[{hash:'a',name:'Movie',sites:[],reasons:[],anomalies:[]}]};globalThis.finishTask=null;api=()=>new Promise(r=>finishTask=r);`);
 const pending=h.run("inspectTask('a')");h.run("modal('another','new detail')");h.c.finishTask({files:[],related:[]});await pending;
 assert.equal(h.node('#dialog-title').textContent,'another');assert.equal(h.node('#dialog-body').innerHTML,'new detail');
});

test('display columns skip unchanged visibility and batch responsive changes',()=>{
 const h=harness();h.run(`globalThis.events=[];
 const fields=['pick','title','release_origin','sites','amount','uploaded','seed_days','idle_days'];
 globalThis.columns=fields.map(field=>({visible:field!=='idle_days',width:field==='pick'?54:125,getField(){return field},isVisible(){return this.visible},getWidth(){return this.width},show(){this.visible=true;events.push('show:'+field)},hide(){this.visible=false;events.push('hide:'+field)},setWidth(n){this.width=n;events.push('width:'+field)}}));
 crossTableReady=true;crossTable={getColumns:()=>columns,getColumn:field=>columns.find(c=>c.getField()===field),blockRedraw:()=>events.push('block'),restoreRedraw:()=>events.push('restore'),getRows:()=>[{normalizeHeight:()=>events.push('height')}]};
 applyResourceColumns();`);
 assert.deepEqual(Array.from(h.c.events),[]);
 h.run("compactResourceLayout=()=>true;applyResourceColumns()");
 assert.deepEqual(Array.from(h.c.events),['block','hide:release_origin','hide:sites','hide:uploaded','hide:seed_days','width:pick','width:amount','restore','height']);
 h.run('events=[];applyResourceColumns()');assert.deepEqual(Array.from(h.c.events),[]);
});
test('multi-value filter controls show all selections and retain missing saved choices',()=>{
 const h=harness();
 const select={options:[{value:'',textContent:'全部标签'},{value:'a',textContent:'A'},{value:'b',textContent:'B'}],querySelector(){return this.options.find(o=>o.dataset?.filterSummary)},append(option){option.remove=()=>this.options.splice(this.options.indexOf(option),1);this.options.push(option)},removeAttribute(key){delete this[key]}};
 h.c.document.createElement=()=>({dataset:{}});h.c.filterSelect=select;
 h.run('syncCrossFilterSelect(filterSelect,{values:["a","b"]})');
 assert.equal(select.options.at(-1).disabled,true);assert.match(select.options.at(-1).textContent,/2 项/);assert.equal(select.selectedIndex,3);
 assert.equal(select.title,'a / b');
 h.run('syncCrossFilterSelect(filterSelect,{values:["a"]})');assert.equal(select.options.length,3);assert.equal(select.value,'a');
 h.run('syncCrossFilterSelect(filterSelect,{values:["gone"]})');assert.match(select.options.at(-1).textContent,/未在列表/);assert.equal(select.title,'gone');
 h.run('syncCrossFilterSelect(filterSelect)');assert.equal(select.options.length,3);assert.equal(select.value,'');assert.equal(select.title,undefined);
});
test('directory grouping understands Windows drive roots, UNC and POSIX backslashes',()=>{
 const h=harness();const cases=[
  ['D:\\Downloads\\Movie\\video.mkv','D:\\Downloads\\Movie'],['D:\\video.mkv','D:\\'],
  ['D:/video.mkv','D:/'],['\\\\NAS\\Media\\video.mkv','\\\\NAS\\Media'],
  ['//NAS/Media/video.mkv','//NAS/Media'],['/video.mkv','/'],['/data/dir\\name/video.mkv','/data/dir\\name']
 ];
 for(const [path,parent]of cases){h.c.inputPath=path;assert.equal(h.run('fileDirectory(inputPath)'),parent);}
 h.c.files=[{path:'D:\\Downloads\\a.mkv',size:100},{path:'d:/downloads/b.mkv',size:200},{path:'D:\\Downloads\\sub\\c.mkv',size:50}];
 const groups=h.run('groupFileDirectories(files)');assert.equal(groups.length,2);assert.equal(groups[0].count,2);assert.equal(groups[0].size,300);assert.equal(groups[0].path,'D:\\Downloads');
 h.c.files=[{path:'/data/A/a.mkv',size:1},{path:'/data/a/b.mkv',size:1}];assert.equal(h.run('groupFileDirectories(files).length'),2);
 h.c.files=[{path:'/data/movie/a.mkv',size:1},{path:'/data/movie /b.mkv',size:1}];assert.equal(h.run('groupFileDirectories(files).length'),2);
});
test('unmeasured Windows review displays directories once without truncating filenames',()=>{
 const h=harness();h.c.paths=['D:\\Media\\one.mkv','d:/media/two.mkv','\\\\NAS\\Share\\three.mkv'];
 const html=h.run('unmeasuredReviewHtml({unmeasured_files:paths})');
 assert.equal((html.match(/<code>/g)||[]).length,2);assert.match(html,/D:\\Media/);assert.match(html,/\\\\NAS\\Share/);assert.doesNotMatch(html,/one\.mk/);
});
test('preset saves submit once and never close a newer dialog',async()=>{
 const h=harness();h.run(read('cross-tools.js'));
 h.node('#preset-name').focus=()=>{};h.run(`captureCrossFilters=()=>({keep_sites:[]});renderPresetOptions=id=>$('#cross-preset').value=id;toast=()=>{};globalThis.finishPreset=null;api=(path,body)=>{calls.push(path);return new Promise(r=>finishPreset=r)};openSavePreset();`);
 h.node('#preset-name').value='主力';const button={disabled:false},event={preventDefault(){},target:{elements:[button]}},submit=h.handlers.get('#preset-save-form:submit');
 await submit(event);await submit(event);assert.equal(h.c.calls.length,1);assert.equal(button.disabled,true);
 h.run("modal('其他详情','新内容')");h.node('#cross-preset').value='another';h.c.finishPreset({id:'saved',name:'主力',filters:{keep_sites:[]}});
 await new Promise(resolve=>setImmediate(resolve));
 assert.equal(h.node('#dialog').open,true);assert.equal(h.node('#dialog-title').textContent,'其他详情');assert.equal(button.disabled,false);assert.equal(h.run('crossPresets.length'),1);
 assert.equal(h.node('#cross-preset').value,'another');
});
test('failed preset save reenables the form and can be retried',async()=>{
 const h=harness();h.run(read('cross-tools.js'));h.node('#preset-name').focus=()=>{};
 h.run(`captureCrossFilters=()=>({keep_sites:[]});toast=()=>{};api=async()=>{calls.push('save');throw Error('offline')};openSavePreset();`);
 h.node('#preset-name').value='主力';const button={disabled:false},submit=h.handlers.get('#preset-save-form:submit'),event={preventDefault(){},target:{elements:[button]}};
 submit(event);await new Promise(resolve=>setImmediate(resolve));assert.equal(button.disabled,false);assert.equal(h.node('#dialog').open,true);
 submit(event);await new Promise(resolve=>setImmediate(resolve));assert.equal(h.c.calls.length,2);
});
test('keyboard focus scrolls covered resource controls above the review bar',()=>{
 const h=harness(),bar=h.node('#cross-cleanup');bar.classList.contains=()=>false;bar.contains=()=>false;bar.getBoundingClientRect=()=>({top:400});h.c.window.innerHeight=600;h.c.window.scrollBy=options=>h.c.calls.push(options);
 h.c.target={getBoundingClientRect:()=>({top:450,bottom:480})};h.run('keepReviewFocusVisible(target)');assert.equal(h.c.calls[0].top,92);
 bar.contains=()=>true;h.run('keepReviewFocusVisible(target)');assert.equal(h.c.calls.length,1);
 bar.contains=()=>false;bar.classList.contains=()=>true;h.run('keepReviewFocusVisible(target)');assert.equal(h.c.calls.length,1);
});
test('search keeps nearby batch controls visible without hiding the input on short screens',()=>{
 const h=harness(),bar=h.node('#cross-cleanup');bar.classList.contains=()=>false;bar.contains=()=>false;bar.getBoundingClientRect=()=>({top:400});h.c.window.innerHeight=600;h.c.window.scrollBy=options=>h.c.calls.push(options);
 h.node('.cross-task-actions').getBoundingClientRect=()=>({bottom:480});
 h.c.target={closest:()=>true,getBoundingClientRect:()=>({top:300,bottom:330})};h.run('keepReviewFocusVisible(target)');assert.equal(h.c.calls[0].top,92);
 h.node('.cross-task-actions').getBoundingClientRect=()=>({bottom:750});h.run('keepReviewFocusVisible(target)');assert.equal(h.c.calls.length,1);
});
test('preset deletion submits once and leaves a later dialog open',async()=>{
 const h=harness();h.run(read('cross-tools.js'));h.run(`crossPresets=[{id:'p',name:'计划'}];renderPresetOptions=()=>{};toast=()=>{};globalThis.finishDelete=null;api=()=>{calls.push('delete');return new Promise(r=>finishDelete=r)};bindCrossTools();`);
 h.node('#cross-preset').value='p';h.handlers.get('#cross-preset-manage:click')({});h.handlers.get('#cross-preset-delete:click')({});
 h.handlers.get('#preset-delete-confirm:click')({});h.handlers.get('#preset-delete-confirm:click')({});assert.equal(h.c.calls.length,1);
 h.run("modal('其他详情','保留')");h.c.finishDelete({});await new Promise(resolve=>setImmediate(resolve));
 assert.equal(h.node('#dialog').open,true);assert.equal(h.node('#dialog-title').textContent,'其他详情');assert.equal(h.run('crossPresets.length'),0);
});

test('late data reads cannot replace a newer snapshot or clear its selection',async()=>{
 const h=harness(),source=read('app.js');
 h.run(source.slice(source.indexOf('async function reload('),source.indexOf('function renderSettingsSummary(')));
 h.run(`globalThis.reads=[];api=path=>path==='data'?new Promise(resolve=>reads.push(resolve)):Promise.resolve({});loadStationProfiles=async()=>false;loadStorage=async()=>{};render=()=>{};data={tasks:[],etag:''};`);
 const older=h.run('reload()'),newer=h.run('reload()');
 h.c.reads[1]({revision:'new',tasks:[{hash:'new',selectable:true}],disk_files:[]});await newer;
 h.run("selected.add('new');activePlan={id:'current'}");
 h.c.reads[0]({revision:'old',tasks:[],disk_files:[]});await older;
 assert.equal(h.run('data.revision'),'new');assert.equal(h.run('selected.has("new")'),true);assert.equal(h.run('activePlan.id'),'current');
});

test('site policy completion does not close a different dialog',async()=>{
 const h=siteDetailHarness();h.run(`globalThis.finishPolicy=null;savePolicy=()=>new Promise(r=>finishPolicy=r);openSiteDetails('a');`);
 h.handlers.get('#site-detail-policy:submit')({preventDefault(){}});
 h.run("modal('另一项详情','保留输入')");h.c.finishPolicy();await new Promise(r=>setImmediate(r));
 assert.equal(h.node('#dialog-title').textContent,'另一项详情');assert.equal(h.node('#dialog').open,true);
});

test('release mapping sends once and never closes a newer dialog',async()=>{
 const h=harness();h.run(read('releases.js'));h.run(`data={tasks:[{release:{groups:[{group:'Group',site_id:'a'}]}}],site_catalog:{definitions:[{id:'a',name:'站甲'}]}};globalThis.finishMapping=null;api=()=>{calls.push('mapping');return new Promise(r=>finishMapping=r)};openReleaseMapping('Group');`);
 const submit=h.handlers.get('#release-mapping-form:submit');submit({preventDefault(){}});submit({preventDefault(){}});
 assert.equal(h.c.calls.length,1);h.run("modal('新的窗口','不能被关闭')");h.c.finishMapping({});await new Promise(r=>setImmediate(r));
 assert.equal(h.node('#dialog-title').textContent,'新的窗口');assert.equal(h.node('#dialog').open,true);
});

test('connection states keep errors and unconfigured entries distinct when checks age',()=>{
 const h=harness();
 for(const status of ['offline','unconfigured','disabled','unknown'])assert.equal(h.run(`connectionDisplay({status:'${status}',checked_at:1},999).state`),status);
 assert.equal(h.run("connectionDisplay({status:'online',checked_at:1},999).state"),'stale');
 const css=read('workbench.css')+read('appearance.css');assert.doesNotMatch(css,/data-state=unconfigured[^\n]*--health-bg:#(?:392e1c|fcf1dc)/);
});

test('first-run guide never hides an existing cached or empty downloader snapshot',()=>{
 const h=harness();assert.equal(h.run('setupState(null,{}).visible'),true);
 assert.equal(h.run("setupState(null,{qb_enabled:true,qb_url:'http://local'}).configured"),true);
 assert.equal(h.run('setupState({tasks:[]},{}).visible'),false);
 assert.equal(h.run("setupState(null,{qb_enabled:false,qb_url:'http://old'}).configured"),false);
});

function executionHarness(){
 const h=harness();h.run(`previewHtml=()=>'';setBusy=v=>busy=v;renderSelection=()=>{};renderReadyPreview=()=>{};
 globalThis.plan={id:'reviewed',hashes:['a'],files:[],overridden_tasks:[]};activePlan=plan;showPlan(plan);`);
 h.node('#execute-text').value='确认清理';return h;
}
test('execution locks immediately, rejects duplicate clicks, and preserves newer dialogs',async()=>{
 const h=executionHarness();h.run(`globalThis.finishExecute=null;poll=async()=>{};api=()=>{calls.push('execute');return new Promise(r=>finishExecute=r)};`);
 const click=h.handlers.get('#execute-button:click');click({});click({});
 assert.equal(h.c.calls.length,1);assert.equal(h.run('busy'),true);assert.equal(h.run('activePlan'),null);
 h.run("modal('其他详情','保留')");h.c.finishExecute({id:'running'});await new Promise(r=>setImmediate(r));
 assert.equal(h.node('#dialog-title').textContent,'其他详情');assert.equal(h.node('#dialog').open,true);
});
test('an invalidated preview cannot submit even if its confirmation text is still filled',async()=>{
 const h=executionHarness();h.run('activePlan=null');h.handlers.get('#execute-button:click')({});await new Promise(r=>setImmediate(r));assert.equal(h.c.calls.length,0);
});
test('lost execute acknowledgement queries state and never replays the deletion',async()=>{
 const h=executionHarness();h.run(`globalThis.polls=0;poll=async()=>polls++;api=async()=>{calls.push('execute');throw Error('connection lost')};`);
 h.handlers.get('#execute-button:click')({});await new Promise(r=>setImmediate(r));h.handlers.get('#execute-button:click')({});await new Promise(r=>setImmediate(r));
 assert.equal(h.c.calls.length,1);assert.equal(h.run('pendingExecution'),'reviewed');assert.equal(h.run('busy'),true);assert.equal(h.c.polls,1);assert.match(h.node('#notice').textContent,/不会重复提交/);
});
test('explicit execute rejection unlocks actions but never reuses the old plan',async()=>{
 const h=executionHarness();h.run(`api=async()=>{const e=Error('预览失效');e.status=400;throw e};`);
 h.handlers.get('#execute-button:click')({});await new Promise(r=>setImmediate(r));
 assert.equal(h.run('busy'),false);assert.equal(h.run('activePlan'),null);assert.equal(h.run('pendingExecution'),'');assert.match(h.node('#notice').textContent,/重新预览/);
});
test('closed preview completion does not replace a newer dialog or lose the reviewed plan',async()=>{
 const h=harness();h.run(`setBusy=v=>busy=v;previewPending=true;busy=true;modal('预览进度','等待');previewSession=dialogSession();modal('其他详情','保留');api=async()=>({id:'ready',hashes:['a']});`);
 await h.run("pollPreview({id:'job',kind:'preview',status:'done',result_id:'ready'})");
 assert.equal(h.node('#dialog-title').textContent,'其他详情');assert.equal(h.node('#dialog-body').innerHTML,'保留');assert.equal(h.run('activePlan.id'),'ready');assert.equal(h.run('busy'),false);
});

test('search shortcut respects typing, IME, modifiers and open dialogs',()=>{
 const h=harness();let focused=0,prevented=0;const input=h.node('#cross-task-search');input.focus=()=>focused++;input.select=()=>{};input.getClientRects=()=>[{}];
 h.c.document.querySelector=selector=>selector==='dialog[open]'?null:h.node(selector);h.run("page='crossseed'");
 h.c.event={key:'/',target:{closest:()=>null},preventDefault(){prevented++;}};h.run('searchShortcut(event)');assert.equal(focused,1);assert.equal(prevented,1);
 for(const extra of [{ctrlKey:true},{isComposing:true},{target:{closest:()=>({})}}]){h.c.event={key:'/',target:{closest:()=>null},preventDefault(){prevented++;},...extra};h.run('searchShortcut(event)');}
 assert.equal(focused,1);h.c.document.querySelector=selector=>selector==='dialog[open]'?{}:h.node(selector);h.c.event={key:'/',target:{closest:()=>null}};h.run('searchShortcut(event)');assert.equal(focused,1);
});

test('clipboard fallback selects the exact path without interpreting it as markup',async()=>{
 const h=harness();h.c.navigator={clipboard:{writeText:async()=>{throw Error('unavailable')}}};const field=h.node('#copy-path-value');let selected=false;field.focus=()=>{};field.select=()=>selected=true;
 h.c.copyValue='\\\\NAS\\Media\\<movie>.mkv';await h.run('copyPath(copyValue)');assert.equal(field.value,h.c.copyValue);assert.equal(selected,true);assert.doesNotMatch(h.node('#dialog-body').innerHTML,/<movie>/);
});

test('late default preset loading never overrides choices made during the request',async()=>{
 const h=harness();h.run(read('cross-tools.js'));h.run(`page='crossseed';crossTableReady=true;data.files_complete=true;globalThis.filter='initial';captureCrossFilters=()=>({query:filter});defaultPresetId='default';globalThis.finishPresets=null;api=()=>new Promise(r=>finishPresets=r);renderPresetOptions=()=>{};globalThis.applied=0;applyCrossPreset=()=>applied++;`);
 const pending=h.run('loadCrossPresets()');h.run("filter='typed by user';crossInteractionRevision++");h.c.finishPresets({presets:[{id:'default'}]});await pending;assert.equal(h.c.applied,0);
});

test('default preset waits for table initialization and is applied only once',async()=>{
 const h=harness();h.run(read('cross-tools.js'));h.run(`page='crossseed';data.files_complete=true;crossTableReady=false;defaultPresetId='default';api=async()=>({presets:[{id:'default'}]});renderPresetOptions=()=>{};globalThis.applied=0;applyCrossPreset=()=>applied++;`);
 await h.run('loadCrossPresets()');assert.equal(h.c.applied,0);
 h.run('crossTableReady=true;maybeApplyDefaultPreset();maybeApplyDefaultPreset()');assert.equal(h.c.applied,1);assert.equal(h.node('#cross-preset').value,'default');
});
test('a save lock survives closing and reopening the same editor',async()=>{
 const h=harness();h.run(`globalThis.finishSave=null;modal('编辑一','');globalThis.firstSave=dialogAction('#editor',()=>{calls.push('first');return new Promise(r=>finishSave=r)},'same-resource');`);
 const pending=h.run('firstSave()');h.run(`modal('编辑二','');globalThis.secondSave=dialogAction('#other-editor',()=>calls.push('second'),'same-resource');`);
 await assert.rejects(h.run('secondSave()'),/上一项保存/);assert.equal(h.c.calls.length,1);
 h.c.finishSave();await pending;await h.run('secondSave()');assert.deepEqual(Array.from(h.c.calls),['first','second']);
});
test('uncertain execution adopts only its matching job before normal result processing',async()=>{
 const h=harness();h.run(`pendingExecution='reviewed';busy=true;setBusy=v=>busy=v;api=async()=>({id:'exec',plan_id:'reviewed',kind:'execute',status:'running',message:'processing'});`);
 await h.run('poll()');assert.equal(h.run('pendingExecution'),'');assert.equal(h.run('lastJobId'),'exec');assert.equal(h.run('busy'),true);
});
test('unknown execution receipt does not reopen an unrelated old preview or retry execute',async()=>{
 const h=harness();h.run(`pendingExecution='reviewed';busy=true;globalThis.scheduled=[];setTimeout=(fn,ms)=>scheduled.push(ms);api=async path=>{calls.push(path);if(path==='job')return {id:'old',kind:'preview',status:'done'};const error=Error('missing');error.status=404;throw error};`);
 await h.run('poll()');assert.deepEqual(Array.from(h.c.calls),['job','history/reviewed']);assert.equal(h.run('busy'),true);assert.equal(h.run('activePlan'),null);assert.deepEqual(Array.from(h.c.scheduled),[3500]);
});


test('automatic preset never invalidates an existing orphan-file review',()=>{
 const h=harness();h.run(read('cross-tools.js'));h.run(`page='crossseed';data.files_complete=true;crossTableReady=true;defaultPresetPending={id:'default',revision:0};activePlan={id:'orphan-review'};globalThis.applied=0;applyCrossPreset=()=>applied++;maybeApplyDefaultPreset();`);
 assert.equal(h.c.applied,0);assert.equal(h.run('activePlan.id'),'orphan-review');
});
test('capturing filters before table construction does not call unavailable table methods',()=>{
 const h=harness();h.run(read('cross-tools.js'));h.run('crossTable={}');assert.deepEqual(Array.from(h.run('captureCrossFilters().resource_sort')),[]);
});

test('completed jobs leave newer dialogs and navigation alone but keep a result entry',async()=>{
 for(const change of ["modal('正在编辑','保留');", "page='settings';", "pageRevision+=2;"]){
  for(const kind of ['execute','verify','reconcile','diagnostics']){
   const h=harness();h.run(`busy=true;lastJobId='job';jobResultView=backgroundView();${change}
    setBusy=v=>busy=v;globalThis.opened=[];loadHistoryStats=async()=>{};refreshStorage=()=>{};
    openHistoryDetail=async id=>opened.push(id);showDiagnostics=async()=>opened.push('diagnostics');
    api=async path=>path==='job'?{id:'job',status:'done',kind:'${kind}',plan_id:'record'}:{policy:{sites:{}}};`);
   await h.run('poll()');assert.equal(h.c.opened.length,0);assert.equal(h.run('readyResult.kind'),kind);
   await h.run('openReadyResult()');assert.deepEqual(Array.from(h.c.opened),[kind==='diagnostics'?'diagnostics':'record']);assert.equal(h.run('readyResult'),null);
  }
 }
});
test('completion keeps the busy guard until refreshed state is available',async()=>{
 const h=harness();h.run(`busy=true;lastJobId='job';setBusy=v=>busy=v;globalThis.finishReload=null;
  api=async path=>path==='job'?{id:'job',status:'done'}:{policy:{sites:{}}};
  loadHistoryStats=async()=>{};reload=()=>new Promise(r=>finishReload=r);`);
 const pending=h.run('poll()');await new Promise(r=>setImmediate(r));assert.equal(h.run('busy'),true);
 await h.run("launch('refresh')");assert.equal(h.c.calls.length,0);
 h.c.finishReload();await pending;assert.equal(h.run('busy'),false);
});
test('concurrent polls share a single request and a late older poll cannot finish a new job',async()=>{
 const h=harness();h.run(`globalThis.finishPoll=null;globalThis.retries=[];setTimeout=(fn,ms)=>retries.push(ms);
  api=path=>{calls.push(path);return new Promise(r=>finishPoll=r)};`);
 const first=h.run('poll()'),second=h.run('poll()');assert.equal(h.c.calls.length,1);
 h.run("jobGeneration++;busy=true;lastJobId='new';");h.c.finishPoll({id:'old',status:'done'});
 await Promise.all([first,second]);assert.equal(h.run('busy'),true);assert.equal(h.run('lastJobId'),'new');assert.deepEqual(Array.from(h.c.retries),[0]);
});
test('history job admission locks before HTTP response and only closes its source dialog',async()=>{
 const h=harness();h.run(`modal('清理详情','');globalThis.source=dialogSession();globalThis.finishJob=null;
  setBusy=v=>busy=v;poll=async()=>{};api=path=>{calls.push(path);return new Promise(r=>finishJob=r)};`);
 const pending=h.run("launch('history/old/verify',source,true)");await h.run("launch('history/old/verify',source,true)");assert.equal(h.c.calls.length,1);
 h.run("modal('新窗口','输入中')");h.c.finishJob({id:'verify'});await pending;
 assert.equal(h.node('#dialog').open,true);assert.equal(h.node('#dialog-body').innerHTML,'输入中');assert.equal(h.run('lastJobId'),'verify');
});
test('explicit job rejection preserves the source dialog and does not reopen old results',async()=>{
 const h=harness();h.run(`modal('清理详情','');globalThis.source=dialogSession();setBusy=v=>busy=v;
  api=async()=>{const error=Error('待核对');error.status=409;throw error};`);
 await assert.rejects(h.run("launch('history/old/verify',source,true)"),/待核对/);
 assert.equal(h.run('busy'),false);assert.equal(h.node('#dialog').open,true);assert.equal(h.run('readyResult'),null);
});
test('an older lifetime statistics response cannot replace more recent totals',async()=>{
 const h=harness();h.run(read('history.js'));h.run(`globalThis.finishStats=null;api=()=>new Promise(r=>finishStats=r);`);
 const old=h.run('loadHistoryStats()');const finish=h.c.finishStats;
 const current=h.run('loadHistoryStats()');h.c.finishStats({estimated_reclaim:20,removed_tasks:2,deleted_files:2});await current;
 const html=h.node('#lifetime-stats').innerHTML;finish({estimated_reclaim:10,removed_tasks:1,deleted_files:1});await old;
 assert.equal(h.node('#lifetime-stats').innerHTML,html);
});
function historyMutationHarness(){
 const h=harness();h.run(read('history.js'));h.run(`globalThis.report={summary:{status:'done',started:1,removed_tasks:1,deleted_files:1},planned:{tasks:1,files:1},raw:{},removed_tasks:[],deleted_files:[],removed_directories:[],skipped:[],kept_directories:[]};api=async()=>report;`);return h;
}
test('staged recovery paths stay visible, escaped and block deletion of their history',async()=>{
 const h=historyMutationHarness();h.run(`report.summary.pending=1;report.recovery_paths={'/data/<original>':'/data/<staged>'};`);
 await h.run("openHistoryDetail('record')");const html=h.node('#dialog-body').innerHTML;
 assert.match(html,/暂存文件需要检查，未计为释放空间/);assert.match(html,/原路径已有内容时不要覆盖/);
 assert.match(html,/&lt;original&gt;/);assert.match(html,/&lt;staged&gt;/);assert.doesNotMatch(html,/<staged>/);
 assert.equal(h.node('#history-delete').disabled,true);
});
test('history deletion is submitted once, updates totals, and preserves a newer editor',async()=>{
 const h=historyMutationHarness();await h.run("openHistoryDetail('record')");h.handlers.get('#history-delete:click')({});
 h.run(`globalThis.finishDelete=null;globalThis.stats=0;globalThis.historyOpened=0;
  loadHistoryStats=async()=>stats++;openHistory=async()=>historyOpened++;
  api=(path,body,method)=>{calls.push({path,method});return new Promise(r=>finishDelete=r)};`);
 const click=h.handlers.get('#history-delete-confirm:click');click({});click({});assert.equal(h.c.calls.length,1);assert.equal(h.c.calls[0].method,'DELETE');
 h.run("modal('编辑站点','未保存')");h.c.finishDelete({ok:true});await new Promise(r=>setImmediate(r));
 assert.equal(h.c.stats,1);assert.equal(h.c.historyOpened,0);assert.equal(h.node('#dialog-body').innerHTML,'未保存');
});
test('failed refresh after recovering a lost execute receipt keeps reconciliation active',async()=>{
 const h=harness();h.run(`pendingExecution='record';busy=true;setBusy=v=>busy=v;
  api=async path=>path==='job'?{id:'old',kind:'preview',status:'done'}:{summary:{status:'done'}};
  reload=async()=>{throw Error('offline')};`);
 await h.run('poll()');assert.equal(h.run('pendingExecution'),'record');assert.equal(h.run('busy'),true);
});

test('polling cannot mistake a previous job for completion while a new request is still submitting',async()=>{
 const h=harness();h.run(`globalThis.finishSubmit=null;globalThis.retries=[];setTimeout=(fn,ms)=>retries.push(ms);setBusy=v=>busy=v;
  api=path=>{calls.push(path);if(path==='details')return new Promise(r=>finishSubmit=r);return Promise.resolve({id:'new',kind:'details',status:'running',message:'processing'})};`);
 const submission=h.run("launch('details')");await h.run('poll()');await h.run('poll()');
 assert.deepEqual(Array.from(h.c.calls),['details']);assert.equal(h.run('busy'),true);assert.deepEqual(Array.from(h.c.retries),[250,250]);
 h.c.finishSubmit({id:'new'});await submission;assert.deepEqual(Array.from(h.c.calls),['details','job']);assert.equal(h.run('lastJobId'),'new');assert.equal(h.run('busy'),true);
});
