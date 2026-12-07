const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const context=vm.createContext({Set});
vm.runInContext(fs.readFileSync('qbclean/static/releases.js','utf8'),context);
vm.runInContext(fs.readFileSync('qbclean/static/crossseed.js','utf8')+'\nglobalThis.logic={filterCrossResources,invertChoices,selectCrossResources,remainingCrossSites,matchesCrossColumns,crossPageRows,crossGridRows,resourceActivity};',context);
const {filterCrossResources,invertChoices,selectCrossResources,remainingCrossSites,matchesCrossColumns,crossPageRows,crossGridRows}=context.logic;
const resources=[
 {id:'shared',sites:['wanted','unwanted'],site_count:2,search:'电影甲',eligible:true},
 {id:'single',sites:['unwanted'],site_count:1,search:'电影乙',eligible:true},
 {id:'wanted-only',sites:['wanted'],site_count:1,search:'电影丙',eligible:true},
 {id:'protected',sites:['third'],site_count:1,search:'电影丁',eligible:false}
];
const ids=rows=>Array.from(rows,g=>g.id);
test('no selected keep sites lists every resource including single-site resources',()=>{
 assert.deepEqual(ids(filterCrossResources(resources,new Set())),['shared','single','wanted-only','protected']);
});
test('any wanted station hides the entire shared resource including other-site tasks',()=>{
 assert.deepEqual(ids(filterCrossResources(resources,new Set(['wanted']))),['single','protected']);
});
test('wanted sites combine as a union of resources to keep',()=>{
 assert.deepEqual(ids(filterCrossResources(resources,new Set(['wanted','unwanted']))),['protected']);
});
test('station inversion uses all stations',()=>{
 assert.deepEqual([...invertChoices(new Set(['wanted','unwanted','third']),new Set(['wanted']))],['unwanted','third']);
});
test('resource selection skips protected groups and inversion is limited to current rows',()=>{
 const rows=filterCrossResources(resources,new Set(['wanted']));
 assert.deepEqual([...selectCrossResources(rows,new Set(),'all')],['single']);
 assert.deepEqual([...selectCrossResources(rows,new Set(['single','shared']),'invert')],['shared']);
});
test('search, resource type, and selected-only combine without expanding task rows',()=>{
 assert.deepEqual(ids(filterCrossResources(resources,new Set(),'电影','',true,new Set(['shared','single']),'multi')),['shared']);
});

test('keeping a site removes selected and fully covered sites; remaining counts and capacity shrink',()=>{
 const groups=[
  {id:'ab',sites:['a','b'],allocated:100,task_count:2},
  {id:'ac',sites:['a','c'],allocated:200,task_count:2},
  {id:'c',sites:['c'],allocated:300,task_count:1}
 ];
 const sites=['a','b','c'].map(id=>({id,name:id}));
 const result=remainingCrossSites(groups,sites,new Set(['a']));
 assert.deepEqual(ids(result.available),['c']);
 assert.deepEqual(ids(result.sites),['c']);
 assert.equal(result.sites[0].count,1);
 assert.equal(result.sites[0].amount,300);
 assert.equal(result.covered,1);
 const restored=remainingCrossSites(groups,sites,new Set());
 assert.deepEqual(ids(restored.sites),['a','b','c']);
 assert.equal(restored.sites.find(s=>s.id==='c').amount,500);
});

test('unscanned site occupancy remains unknown instead of falling back to logical size',()=>{
 const result=remainingCrossSites([{sites:['a','b'],allocated:null,logical_size:1024,task_count:8}],[{id:'a',name:'A'},{id:'b',name:'B'}],new Set());
 assert.equal(result.sites[0].amount,null);
 assert.equal(result.sites[0].count,1);
 assert.equal(matchesCrossColumns(result.sites[0],{amount:{max:2048}}),false);
});

test('column filters combine text, inclusive ranges, station union, and protection',()=>{
 const row={title:'电影',search:'电影 original /nas/release',amount:200,uploaded:10,sites:['a','b'],eligibility:'allowed'};
 assert.equal(matchesCrossColumns(row,{title:{query:'release'},amount:{min:200,max:200},sites:{values:['b','c']},eligibility:{values:['allowed']}}),true);
 assert.equal(matchesCrossColumns(row,{amount:{min:201,max:''}}),false);
 assert.equal(matchesCrossColumns(row,{sites:{values:['c']}}),false);
 assert.equal(matchesCrossColumns(row,{uploaded:{min:'',max:0}}),false);
 assert.equal(matchesCrossColumns(row,{sites:{values:[]}}),true);
});

test('select page covers the whole page, not just currently rendered virtual rows',()=>{
 const rows=Array.from({length:140},(_,i)=>({id:String(i),eligible:true}));
 const page=crossPageRows(rows,2,50);
 assert.equal(page.length,50);
 assert.equal(page[0].id,'50');
 assert.equal(page.at(-1).id,'99');
 assert.equal(selectCrossResources(page,new Set(),'page').size,50);
});

test('resource grid rows exclude heavy task trees to prevent costly recursive copies',()=>{
 const group={id:'a',title:'Movie',search:'movie',members:[{files:[{name:'movie.mkv'}]}],display:{save_path:'/data'},sites:['one'],task_count:1,eligible:true};
 const row=crossGridRows([group])[0];
 assert.equal(row.path,'/data');
 assert.equal(row.task_count,1);
 assert.equal(row.members,undefined);
 assert.equal(row.display,undefined);
});

vm.runInContext(fs.readFileSync('qbclean/static/cross-tools.js','utf8')+'\nglobalThis.reviewLogic={selectionBenefit,coverageComparison,resolvePresetSites,cleanColumnFilters};',context);
const {selectionBenefit,coverageComparison,resolvePresetSites,cleanColumnFilters}=context.reviewLogic;
test('protected resources can be selected but busy resources cannot',()=>{
 const rows=[{id:'protected',eligible:false,selectable:true},{id:'busy',eligible:false,selectable:false}];
 assert.deepEqual([...selectCrossResources(rows,new Set(),'all')],['protected']);
});
test('selection benefit deduplicates resources and separates unfreed hardlinks',()=>{
 const g={id:'a',task_count:8,allocated:100,estimated_reclaim:60,retained_by_hardlinks:40,eligible:false};
 const s=selectionBenefit([g,g,{id:'b',task_count:1,allocated:null,estimated_reclaim:null,eligible:true}]);
 assert.equal(s.count,2);assert.equal(s.tasks,9);assert.equal(s.reclaim,60);assert.equal(s.hardlinks,40);assert.equal(s.unknown,1);assert.equal(s.protected,1);
});
test('coverage uses union and per-site marginal coverage, counting shared capacity once',()=>{
 const groups=[{sites:['a','b'],allocated:100},{sites:['a'],allocated:40},{sites:['b','c'],allocated:60}];
 const c=coverageComparison(groups,new Set(['a','b']));
 assert.equal(c.amount,200);assert.equal(c.overlapAmount,100);assert.equal(c.count,3);
 assert.equal(c.rows.find(r=>r.id==='a').uniqueAmount,40);assert.equal(c.rows.find(r=>r.id==='b').uniqueAmount,60);
 assert.equal(c.rows[0].overlapRatio,.5);
 assert.equal(coverageComparison(groups,new Set(['a'])).overlapAmount,0);
 assert.equal(coverageComparison(groups,new Set()).count,0);
});
test('saved station domains preserve conservative matches after split or rename',()=>{
 const r=resolvePresetSites({keep_sites:['old','gone'],site_hosts:{old:['x','y']}},[{id:'new-a',hosts:['x']},{id:'new-b',hosts:['y']}]);
 assert.deepEqual([...r.selected],['new-a','new-b']);assert.deepEqual(Array.from(r.missing),['gone']);
 const f=cleanColumnFilters({amount:{min:'',max:100},title:{query:'中文'}});
 assert.equal(f.amount.min,null);assert.equal(f.amount.max,100);assert.equal(f.title.query,'中文');
});
const appText=fs.readFileSync('qbclean/static/app.js','utf8');
vm.runInContext(appText.slice(appText.indexOf('function canConfirmCleanup('),appText.indexOf('async function previewSelection('))+'\nglobalThis.confirmCleanup=canConfirmCleanup;',context);
test('final action needs both typed confirmation and separate protected acknowledgement',()=>{
 const p={hashes:['a'],files:[],overridden_tasks:[{hash:'a'}]};
 assert.equal(context.confirmCleanup(p,'确认清理',false),false);
 assert.equal(context.confirmCleanup(p,'',true),false);
 assert.equal(context.confirmCleanup(p,'确认清理',true),true);
 assert.equal(context.confirmCleanup({...p,overridden_tasks:[]},'确认清理',false),true);
});

test('station tile filters combine tiers and legacy column filters and sort numerically',()=>{
 const c=context;
 const sites=[{id:'a',name:'甲',search:'甲 alpha',amount:10,count:2},{id:'b',name:'乙',search:'乙 beta',amount:20,count:3},{id:'c',name:'丙',search:'丙 alpha',amount:30,count:1}];
 const result=c.filteredStationTiles(sites,'alpha','head',{count:{min:2}},[{field:'amount',dir:'desc'}],{a:{group:'head'},c:{group:'head'}});
 assert.deepEqual(Array.from(result,r=>r.id),['a']);
});

vm.runInContext(fs.readFileSync('qbclean/static/workspace.js','utf8'),context);
test('connection badges distinguish stale checks from a live success',()=>{
 assert.equal(context.connectionDisplay({status:'online',checked_at:100},120).state,'online');
 assert.equal(context.connectionDisplay({status:'online',checked_at:100},300).state,'stale');
 assert.equal(context.connectionDisplay(null,300).label,'未检查');
});

test('resource activity uses shortest seeding time and latest activity, never sums days',()=>{
 const result=context.logic.resourceActivity([{hash:'a',seeding_time:86400*10,last_activity:86400*80,uploaded:100,qb_labels:{tags:['保种']},category:'电影'},{hash:'tr:b',seeding_time:86400*30,last_activity:86400*95,uploaded:200}],86400*100,100);
 assert.equal(result.seed_days,10);assert.equal(result.seed_days_max,30);assert.equal(result.idle_days,5);assert.equal(result.upload_multiple,3);
 assert.deepEqual(Array.from(result.clients),['qb','transmission']);
 assert.equal(matchesCrossColumns(result,{tags:{values:['保种']}}),true);
 assert.equal(matchesCrossColumns(result,{seed_days:{min:15}}),false);
});
test('unknown member activity cannot be treated as old or zero',()=>{
 const result=context.logic.resourceActivity([{hash:'a',seeding_time:86400,last_activity:86400},{hash:'b',last_activity:0}],86400*10,0);
 assert.equal(result.seed_days,null);assert.equal(result.seed_days_max,null);assert.equal(result.idle_days,null);assert.equal(result.upload_multiple,null);
 assert.equal(matchesCrossColumns(result,{idle_days:{min:0}}),false);
});

test('compact column views keep resource identity and seeding time, with all metrics available',()=>{
 for(const view of ['common','activity','all']){
  assert.equal(context.resourceColumnVisible('title',view),true);
  assert.equal(context.resourceColumnVisible('seed_days',view),true);
 }
 assert.equal(context.resourceColumnVisible('idle_days','common'),false);
 assert.equal(context.resourceColumnVisible('idle_days','activity'),true);
 assert.equal(context.resourceColumnVisible('amount','activity'),true);
 assert.equal(context.resourceColumnVisible('eligibility','all'),true);
 assert.equal(context.resourceColumnVisible('title','invalid'),true);
});
test('active filter labels preserve zero bounds, units and site names even for hidden columns',()=>{
 const labels=context.resourceFilterLabels({amount:{min:0,max:2*1024**3},seed_days:{min:90},sites:{values:['a','b']},clients:{values:['qb','transmission']}},'  movie  ','multi',true,id=>({a:'站甲',b:'站乙'})[id]);
 const byKey=Object.fromEntries(Array.from(labels,l=>[l.key,l.text]));
 assert.equal(byKey['@query'],'搜索：movie');
 assert.equal(byKey.amount,'占用空间：≥ 0 GiB，≤ 2 GiB');
 assert.equal(byKey.seed_days,'最短做种天数：≥ 90 天');
 assert.equal(byKey.sites,'做种站点：站甲 / 站乙');
 assert.equal(byKey.clients,'下载器：qBittorrent / Transmission');
 assert.equal(byKey['@selected'],'只看已选');
 assert.equal(context.resourceFilterLabels({amount:{min:'',max:null},sites:{values:[]}},'','all',false,id=>id).length,0);
});
test('overview storage uses deduplicated resource occupancy and never presents unscanned totals as zero',()=>{
 const resources=[{allocated:100,task_count:8},{allocated:200,task_count:4}];
 assert.equal(context.resourceStorageSummary(resources,true,true).allocated,300);
 assert.equal(context.resourceStorageSummary(resources,true,true).count,2);
 assert.equal(context.resourceStorageSummary(resources,false,true).allocated,null);
 assert.equal(context.resourceStorageSummary(resources,true,false).allocated,null);
 assert.equal(context.resourceStorageSummary([{allocated:null}],true,true).allocated,null);
});

test('reuse includes full and partial references but excludes single tasks with multiple trackers',()=>{
 const groups=resources.map((g,i)=>({...g,task_count:[2,3,1,1][i],site_count:[2,1,2,1][i],sharing:['full','partial','single','unknown'][i]}));
 for(const kind of ['reuse','full','partial'])assert.deepEqual(ids(filterCrossResources(groups,new Set(),'','',false,new Set(),kind)),['shared','single']);
 assert.deepEqual(ids(filterCrossResources(groups,new Set(['unwanted']),'','',false,new Set(),'reuse')),[]);
 assert.equal(context.normalizeResourceKind('unknown'),'all');
 assert.equal(context.resourceFilterLabels({},'','partial',false,x=>x)[0].text,'复用做种');
});
test('coverage occupancy does not use logical sizes when even one resource is unscanned',()=>{
 const result=coverageComparison([{sites:['a'],allocated:40},{sites:['a','b'],allocated:null,logical_size:10000}],new Set(['a','b']));
 assert.equal(result.amount,null);assert.equal(result.overlapAmount,null);assert.equal(result.unknown,1);
 assert.equal(result.rows[0].uniqueAmount,40);assert.equal(result.rows[0].amount,null);assert.equal(result.rows[1].overlapAmount,null);
});
test('resource occupancy and return use scanned blocks with summed cumulative upload',()=>{
 vm.runInContext(`globalThis.data={captured_at:100,sites:[],tasks:[{hash:'a',uploaded:200,resource_eligible:true},{hash:'b',uploaded:100,resource_eligible:true}],cross_seed:{resources:[{id:'r',hashes:['a','b'],allocated:50,logical_size:999,uploaded:300}]}};`,context);
 let resource=context.crossResources()[0];assert.equal(resource.amount,50);assert.equal(resource.uploaded,300);assert.equal(resource.upload_multiple,6);
 vm.runInContext(`data.cross_seed.resources=[{...data.cross_seed.resources[0],allocated:null}];`,context);
 resource=context.crossResources()[0];assert.equal(resource.amount,null);assert.equal(resource.upload_multiple,null);
 assert.equal(context.resourceActivity([{uploaded:100,hash:'a'}],100,0).upload_multiple,null);
});

test('station visibility follows tasks independently of directory occupancy',()=>{
 assert.equal(context.visibleStorageSite({count:0,storage:{allocated:10}}),false);
 assert.equal(context.visibleStorageSite({count:1,storage:{allocated:0}}),true);
 assert.equal(context.visibleStorageSite({count:1,storage:null}),true);
 const excluded={count:1,storage:{allocated:0},storage_coverage:{unmeasured:2,covered:0,reasons:['excluded']}};
 assert.equal(context.visibleStorageSite(excluded),true);assert.equal(context.measuredStorage(excluded),null);
 assert.equal(context.storageNote(excluded),'目录未统计');
 assert.equal(context.storageNote({...excluded,storage_coverage:{unmeasured:1,covered:1}}),'部分目录未统计');
});
test('keep grid follows task resources even when their measured occupancy is zero',()=>{
 const groups=[{id:'zero',sites:['zero'],allocated:0,task_count:1},{id:'excluded',sites:['excluded'],allocated:0,task_count:1,storage_coverage:{unmeasured:1}}];
 const result=remainingCrossSites(groups,[{id:'zero',name:'Zero',storage:{allocated:0}},{id:'excluded',name:'Excluded',storage:{allocated:0},storage_coverage:{unmeasured:1}}],new Set());
 assert.deepEqual(ids(result.sites),['zero','excluded']);assert.equal(result.sites[0].amount,0);assert.equal(result.sites[1].amount,null);
 assert.deepEqual(ids(result.available),['zero','excluded']);assert.equal(result.covered,0);
});
test('unmeasured groups cannot claim zero coverage or calculate upload return',()=>{
 const g={id:'out',sites:['a'],allocated:0,storage_coverage:{unmeasured:1},estimated_reclaim:0,task_count:1};
 assert.equal(coverageComparison([g],new Set(['a'])).amount,null);
 assert.equal(selectionBenefit([g]).unknown,1);
 vm.runInContext(`data.cross_seed.resources=[{...data.cross_seed.resources[0],allocated:50,storage_coverage:{unmeasured:1}}];`,context);
 assert.equal(context.crossResources()[0].upload_multiple,null);
});

test('unmeasured files require their own acknowledgement in addition to typed confirmation',()=>{
 const p={hashes:['a'],files:[{}],unmeasured_files:['/music/a']};
 assert.equal(context.confirmCleanup(p,'确认清理',true),false);
 assert.equal(context.confirmCleanup(p,'确认清理',false,true),true);
 assert.equal(context.confirmCleanup({...p,overridden_tasks:[{}]},'确认清理',false,true),false);
 assert.equal(context.confirmCleanup({...p,overridden_tasks:[{}]},'确认清理',true,true),true);
});
test('phone default columns fit essential information while all metrics remain available',()=>{
 assert.equal(context.resourceColumnVisible('title','common',true),true);
 assert.equal(context.resourceColumnVisible('amount','common',true),true);
 assert.equal(context.resourceColumnVisible('uploaded','common',true),false);
 assert.equal(context.resourceColumnVisible('uploaded','all',true),true);
 assert.equal(context.resourceColumnVisible('uploaded','common',false),true);
});
test('default station sort puts head and potential before higher occupancy ordinary sites',()=>{
 vm.runInContext(`stationProfiles.profiles={head:{group:'head'},potential:{group:'potential'},other:{group:'other'},head2:{group:'head'}}`,context);
 const rows=[{id:'other',name:'大占用',allocated:999},{id:'head',name:'头部',allocated:10},{id:'potential',name:'潜力',allocated:99},{id:'head2',name:'另一头部',allocated:20}];
 assert.deepEqual(ids([...rows].sort((a,b)=>context.compareStations(a,b))),['head2','head','potential','other']);
 assert.deepEqual(ids([...rows].sort((a,b)=>context.compareStations(a,b,'allocated'))),['other','potential','head2','head']);
});
test('station tasks only contain own site tasks and rank by downloader upload',()=>{
 const rows=[{hash:'own',sites:['a'],uploaded:10},{hash:'cross-seed',sites:['b'],uploaded:999},{hash:'multi-tracker',sites:['a','b'],uploaded:20}];
 const own=context.stationTasks('a',rows);
 assert.deepEqual(Array.from(own,t=>t.hash),['multi-tracker','own']);
 assert.equal(own.reduce((n,t)=>n+t.uploaded,0),30);
});

test('retention picker prioritizes station tier then remaining occupancy',()=>{
 const sites=[{id:'other',name:'Other',amount:999,count:9},{id:'head-small',name:'Small',amount:10,count:1},{id:'potential',name:'Potential',amount:100,count:2},{id:'head-big',name:'Big',amount:20,count:2},{id:'new',name:'New',amount:500,count:4}].map(s=>({...s,search:s.name.toLowerCase()}));
 const profiles={'head-small':{group:'head'},'head-big':{group:'head'},potential:{group:'potential'},new:{group:'new'}};
 const order=context.filteredStationTiles(sites,'','all',{},[{field:'profile',dir:'asc'}],profiles);
 assert.deepEqual(Array.from(order,s=>s.id),['head-big','head-small','potential','new','other']);
 const bySize=context.filteredStationTiles(sites,'','all',{},[{field:'amount',dir:'desc'}],profiles);
 assert.equal(bySize[0].id,'other');
 assert.equal(context.resourceColumnVisible('release_origin','common',false),true);
 assert.equal(context.resourceColumnVisible('release_origin','activity',false),true);
 assert.equal(context.resourceColumnVisible('release_origin','common',true),false);
});

test('personal tier order applies to both station cards and retention picker',()=>{
 const profiles={custom:{group:'custom:main',rank:0,color:'gold'},head:{group:'head',rank:2},potential:{group:'potential',rank:1}};
 context.customProfiles=profiles;vm.runInContext('stationProfiles.profiles=customProfiles',context);
 const sites=[{id:'head',name:'Head',allocated:100,amount:100},{id:'custom',name:'Main',allocated:1,amount:1},{id:'potential',name:'Potential',allocated:50,amount:50}].map(s=>({...s,search:s.name.toLowerCase()}));
 assert.deepEqual(ids([...sites].sort((a,b)=>context.compareStations(a,b))),['custom','potential','head']);
 assert.deepEqual(ids(context.filteredStationTiles(sites,'','all',{},[{field:'profile',dir:'asc'}],profiles)),['custom','potential','head']);
 assert.deepEqual(ids(context.filteredStationTiles(sites,'','custom:main',{},[],profiles)),['custom']);
 const moved=context.moveProfileGroup([{id:'a'},{id:'b'}],1,-1);assert.deepEqual(ids(moved),['b','a']);
 assert.deepEqual(ids(context.moveProfileGroup(moved,0,-1)),['b','a']);
});
