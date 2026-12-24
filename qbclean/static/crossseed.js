'use strict';

let crossSites=null,crossSiteUniverse=new Set(),crossSelected=new Set(),crossSiteHosts=new Map();
let crossTable=null,crossTableReady=false,crossVisibleStations=[],crossStationPool=[],crossStationSort=[{field:"profile",dir:"asc"}];
let crossColumnFilters={},crossSiteColumnFilters={},crossResourceCache=null,crossResourceSource=null,crossTaskSource=null,crossSiteSource=null;
let crossRenderedResources=null,crossUiFrame=0;
let crossFilterSource=null,crossFilterSignature='';
let crossStationMarkup=null;
let resourceFilterMarkup=null;
let workbenchPreferences={columnView:'common',pickerOpen:false};
const RESOURCE_COLUMN_VIEWS={common:['pick','title','release_origin','sites','amount','uploaded','seed_days'],activity:['pick','title','release_origin','amount','uploaded','seed_days','idle_days','upload_multiple']};
function compactResourceLayout(){return typeof matchMedia==='function'&&matchMedia('(max-width:600px)').matches;}
function resourceColumnVisible(field,view,compact=compactResourceLayout()){return compact&&view==='common'?['pick','title','amount'].includes(field):view==='all'||(RESOURCE_COLUMN_VIEWS[view]||RESOURCE_COLUMN_VIEWS.common).includes(field);}
function saveWorkbenchPreferences(){try{localStorage.setItem('qbclean.workbench',JSON.stringify(workbenchPreferences));}catch{}}
function applyResourceColumns(){
 if(!crossTableReady)return;
 const compact=compactResourceLayout(),changes=[];
 for(const column of crossTable.getColumns()){
  const visible=resourceColumnVisible(column.getField(),workbenchPreferences.columnView,compact);
  if(column.isVisible()!==visible)changes.push(()=>visible?column.show():column.hide());
 }
 for(const [field,width]of [['pick',compact?34:54],['amount',compact?92:125]]){
  const column=crossTable.getColumn(field);if(column.getWidth()!==width)changes.push(()=>column.setWidth(width));
 }
 if(!changes.length)return;
 crossTable.blockRedraw();
 try{for(const change of changes)change();}finally{crossTable.restoreRedraw();}
 for(const row of crossTable.getRows('visible'))row.normalizeHeight();
}
function resourceFilterLabels(filters,query,kind,onlySelected,nameForSite){
 const labels=[],names={title:'名称',sites:'做种站点',task_count:'任务数',amount:'占用空间',uploaded:'累计上传',seed_days:'最短做种天数',idle_days:'无活动天数',upload_multiple:'上传回报',eligibility:'选择条件',tags:'标签',categories:'分类',clients:'下载器',release_origin:'官种归属',release_tags:'文件名标签'};
 const choices={'@matched':'已识别官种','@unmatched':'未识别官种','@mixed':'含多个原发布站',allowed:'可整份清理',protected:'受保护',blocked:'状态暂不支持',qb:'qBittorrent',transmission:'Transmission'};
 if(query.trim())labels.push({key:'@query',text:'搜索：'+query.trim()});
 if(normalizeResourceKind(kind)!=='all')labels.push({key:'@kind',text:({multi:'多站资源',single:'单站资源',reuse:'复用做种',anomaly:'异常 / 红种',nohl:'无外部硬链接'})[normalizeResourceKind(kind)]});
 if(onlySelected)labels.push({key:'@selected',text:'只看已选'});
 for(const [key,r]of Object.entries(filters)){
  const parts=[],format=n=>['amount','uploaded'].includes(key)?(Number(n)/1024**3).toLocaleString('zh-CN')+' GiB':String(n)+(['seed_days','idle_days'].includes(key)?' 天':key==='upload_multiple'?'×':'');
  if(r.query)parts.push(r.query);
  if(r.min!==''&&r.min!=null)parts.push('≥ '+format(r.min));
  if(r.max!==''&&r.max!=null)parts.push('≤ '+format(r.max));
  if(r.values?.length)parts.push(r.values.map(v=>(key==='sites'||key==='release_origin'&&!v.startsWith('@'))?nameForSite(v):choices[v]||v).join(' / '));
  if(parts.length)labels.push({key,text:(names[key]||key)+'：'+parts.join('，')});
 }
 return labels;
}
function renderResourceFilterChips(){
 const labels=resourceFilterLabels(crossColumnFilters,$('#cross-task-search').value,$('#cross-kind').value,$('#cross-only-selected').checked,siteName),box=$('#cross-filter-chips');
 box.classList.toggle('hidden',!labels.length);
 const html=labels.map(f=>`<button type="button" data-clear-resource-filter="${esc(f.key)}" title="${esc(f.text)}" aria-label="移除筛选 ${esc(f.text)}"><span>${esc(f.text)}</span><b aria-hidden="true">×</b></button>`).join('');
 if(resourceFilterMarkup!==html){box.innerHTML=html;resourceFilterMarkup=html;}
 $('#cross-reset-filters').disabled=!labels.length;
 const extra=labels.filter(f=>['release_origin','release_tags','clients','tags','categories'].includes(f.key)).length;
 $('#cross-extra-count').textContent=extra;
 $('#cross-extra-count').classList.toggle('hidden',!extra);
 $('#cross-more-filters').classList.toggle('has-filters',extra>0);
}
function setResourceFiltersOpen(open){
 $('#cross-extra-filters').classList.toggle('hidden',!open);
 $('#cross-more-filters').setAttribute('aria-expanded',String(open));
}
function invertChoices(universe,current){return new Set([...universe].filter(id=>!current.has(id)));}
function normalizeResourceKind(kind){return ['full','partial'].includes(kind)?'reuse':['all','multi','single','reuse','anomaly','nohl'].includes(kind)?kind:'all';}
function isReusedResource(g){return (g.task_count??g.hashes?.length??0)>1;}
function matchesResourceKind(g,kind){kind=normalizeResourceKind(kind);return kind==='all'||(kind==='multi'?g.site_count>1:kind==='single'?g.site_count<=1:kind==='anomaly'?(g.anomaly_count||0)>0:kind==='nohl'?g.retained_by_hardlinks===0&&(g.estimated_reclaim||0)>0:isReusedResource(g));}
function filterCrossResources(resources,keptSites,query='',groupId='',onlySelected=false,selection=new Set(),kind='all'){
 const text=query.trim().toLowerCase();
 return resources.filter(g=>!g.sites.some(s=>keptSites.has(s))&&(!groupId||g.id===groupId)
  &&(!onlySelected||selection.has(g.id))&&matchesResourceKind(g,kind)
  &&(!text||g.search.toLowerCase().includes(text)));
}
function canSelectCross(g){return Boolean(g&&(g.selectable??g.eligible));}
function selectCrossResources(rows,current,mode){const next=new Set(current);for(const g of rows){if(!canSelectCross(g))continue;if(mode==='invert'&&next.has(g.id))next.delete(g.id);else next.add(g.id);}return next;}
function remainingCrossSites(resources,sites,kept){
 const available=resources.filter(g=>!g.sites.some(id=>kept.has(id))),counts=new Map();
 for(const g of available)for(const id of g.sites){
  const value=counts.get(id)||{count:0,tasks:0,amount:0,unmeasured:false};
  value.count++;value.tasks+=g.task_count;value.amount+=g.allocated||0;value.unmeasured||=g.allocated==null||g.storage_coverage?.unmeasured>0;counts.set(id,value);
 }
 for(const value of counts.values())if(value.unmeasured&&value.amount===0)value.amount=null;
 return {available,sites:sites.filter(s=>!kept.has(s.id)&&counts.has(s.id)).map(s=>({...s,...counts.get(s.id),search:[s.name,...(s.aka||[]),...(s.hosts||[])].join(' ').toLowerCase()})),covered:sites.filter(s=>!kept.has(s.id)&&!counts.has(s.id)).length};
}
function matchesCrossColumns(row,filters){
 return Object.entries(filters).every(([field,rule])=>{
  const value=row[field];
  if(rule.query&&!String(field==='title'?row.search:value||'').toLowerCase().includes(rule.query.trim().toLowerCase()))return false;
  if(rule.min!==''&&rule.min!=null&&(value==null||Number(value)<Number(rule.min)))return false;
  if(rule.max!==''&&rule.max!=null&&(value==null||Number(value)>Number(rule.max)))return false;
  if(rule.values?.length&&!rule.values.some(v=>Array.isArray(value)?value.includes(v):String(value)===v))return false;
  return true;
 });
}
function resourceActivity(members,now,allocated){
 const seeds=members.map(t=>t.seeding_time),activity=members.map(t=>t.last_activity);
 const known=seeds.length&&seeds.every(n=>n!=null&&Number.isFinite(n)&&n>=0);
 const active=activity.length&&activity.every(n=>n>0);
 return {seed_days:known?Math.min(...seeds)/86400:null,seed_days_max:known?Math.max(...seeds)/86400:null,
  idle_days:active?Math.max(0,(now-Math.max(...activity))/86400):null,
  upload_multiple:allocated>0?members.reduce((n,t)=>n+(t.uploaded||0),0)/allocated:null,
  tags:[...new Set(members.flatMap(t=>t.qb_labels?.tags||[]))],categories:[...new Set(members.map(t=>t.category).filter(Boolean))],
  clients:[...new Set(members.map(t=>t.client_id||(t.hash.startsWith('tr:')?'transmission':'qb')))]};
}
function crossResources(){
 const resources=data?.cross_seed?.resources,tasksSource=data?.tasks,sitesSource=data?.sites;
 if(crossResourceSource===resources&&crossTaskSource===tasksSource&&crossSiteSource===sitesSource&&crossResourceCache)return crossResourceCache;
 const tasks=new Map((tasksSource||[]).map(t=>[t.hash,t]));
 crossResourceSource=resources;crossTaskSource=tasksSource;crossSiteSource=sitesSource;
 return crossResourceCache=(resources||[]).map(g=>{
  const members=g.hashes.map(h=>tasks.get(h)).filter(Boolean),display=members.find(t=>t.media?.title)||members[0];
  const releaseInfo=releasePresentation(g.release);
  const unsafe=members.filter(t=>!t.selectable);
  const blocked=unsafe.length?unsafe:members.filter(t=>!t.resource_eligible);
  const reason=unsafe.length
   ?`不可勾选：${unsafe.slice(0,2).map(t=>`${downloaderName(t)}「${t.name}」(${t.state||'状态异常'}${t.progress!=null&&t.progress<0.9999?' '+(t.progress*100).toFixed(1)+'%':''})`).join('；')}${unsafe.length>2?` 等 ${unsafe.length} 个任务`:''}（未完成/校验/移动/缺文件）`
   :(blocked.length?blocked[0].protected?'关联任务所属站点完全保留':blocked[0].reasons.find(r=>r.includes('保护期')||r.includes('不允许'))||'关联任务受保护':'可整份清理');
  return {...g,releaseInfo,release_origin:releaseInfo.origin,release_tags:releaseInfo.tags,...resourceActivity(members,data.captured_at,g.storage_coverage?.unmeasured?null:g.allocated),members,display,title:display?.media?.title||display?.name||'未命名资源',amount:measuredStorage(g),eligibility:g.eligible?'allowed':canSelectCross(g)?'protected':'blocked',reason,
   search:[releaseInfo.search,...members.map(t=>[t.name,t.media?.title,t.save_path,t.content_path,t.tags,t.category].join(' '))].join(' ').toLowerCase()};
 });
}
function crossRows(){
 if(crossTableReady)return crossTable.getRows('active').map(row=>row.getData());
 return filterCrossResources(crossResources(),crossSites||new Set(),$('#cross-task-search').value,'',$('#cross-only-selected').checked,crossSelected,$('#cross-kind').value).filter(g=>matchesCrossColumns(g,crossColumnFilters));
}
function crossPageRows(rows,currentPage,pageSize){return rows.slice((currentPage-1)*pageSize,currentPage*pageSize);}
function refreshCrossSelectionRows(){
 if(!crossTableReady)return;
 for(const input of $$('#cross-resource-table [data-cross-resource]')){
  const id=input.dataset.crossResource,g=crossResourceCache.find(g=>g.id===id);
  input.checked=crossSelected.has(id);input.disabled=busy||!canSelectCross(g);
  input.closest('.tabulator-row')?.classList.toggle('cross-selected-row',input.checked);input.closest('.tabulator-row')?.setAttribute('aria-selected',String(input.checked));
 }
}
function crossSelectionChanged(){activePlan=null;renderReadyPreview();renderCrossSeed();}
function resourceSelectionChanged(){
 activePlan=null;renderReadyPreview();
 if($('#cross-only-selected').checked)applyCrossTableFilters();
 refreshCrossSelectionRows();queueCrossSummary();
}
function queueCrossSummary(){cancelAnimationFrame(crossUiFrame);crossUiFrame=requestAnimationFrame(updateCrossSummary);}
function selectedBonusImpactText(chosen){
 const sites=data?.sites||[];if(!chosen.length||!sites.length)return '';
 const removedA=new Map();
 for(const g of chosen)for(const t of (g.members||[])){
  const bMap=t.bonus;if(!bMap)continue;
  for(const [sid,m]of Object.entries(bMap)){
   if(m?.active&&m.a_value>0)removedA.set(sid,(removedA.get(sid)||0)+m.a_value);
  }
 }
 if(!removedA.size)return '';
 const parts=[];
 for(const [sid,dropA]of removedA.entries()){
  const s=sites.find(x=>x.id===sid),b=s?.bonus,r=b?.rule;
  if(!b||!r||r.formula==='hdarea_v2')continue;
  const b0=Number(r.b0)||50,l=Math.max(1,Number(r.l)||300),aShift=Number(r.a_shift)||0,bOff=Number(r.b_offset)||0;
  const curA=Number(b.a_total)||0,nextA=Math.max(0,curA-dropA);
  const calc=a=>a<=0?0:Math.max(0,b0*(2/Math.PI)*Math.atan(a/l-aShift)+bOff);
  const delta=Math.max(0,calc(curA)-calc(nextA));
  parts.push({name:s.name,delta});
 }
 parts.sort((a,b)=>b.delta-a.delta);
 const shown=parts.slice(0,4).map(p=>`${p.name} -${p.delta.toFixed(2)}/h`);
 return shown.length?`预计基础魔力影响：${shown.join(' · ')}${parts.length>4?` 等 ${parts.length} 站`:''}。`:'';
}
function updateCrossSummary(){
 const groups=crossResources(),rows=crossRows(),visible=new Set(rows.map(g=>g.id));
 const hidden=[...crossSelected].filter(id=>!visible.has(id)).length,chosen=groups.filter(g=>crossSelected.has(g.id)),complete=Boolean(data?.files_complete);
 $('#cross-results').textContent=`${number(rows.length)} 份资源 · ${number(rows.reduce((n,g)=>n+g.task_count,0))} 个任务`;
 $('#cross-selected-note').textContent=`已选 ${crossSelected.size} 份资源，涉及 ${chosen.reduce((n,g)=>n+g.task_count,0)} 个任务${hidden?`；其中 ${hidden} 份在当前筛选外，仍会包含在审核清单中`:''}。`;
 $('#cross-selected-note').classList.toggle('hidden',!chosen.length);
 $('.resource-list-meta').classList.toggle('has-selection',Boolean(chosen.length));
 $('#cross-clear-hidden').classList.toggle('hidden',!hidden);
 for(const id of ['cross-clear-tasks','cross-clear-sticky','cross-clear-hidden'])$('#'+id).disabled=busy;
 for(const id of ['cross-select-page','cross-select-all','cross-invert-tasks'])$('#'+id).disabled=busy||!complete||!rows.some(canSelectCross);
 $('#cross-preview-tasks').disabled=busy||previewPending||!complete||!chosen.length||Boolean(data?.cache?.needs_refresh);
 $('#cross-preview-files').disabled=$('#cross-preview-tasks').disabled;
 $('#cross-preview-help').textContent=previewPending?'正在生成预览，顶部显示当前核对步骤…':'仅核对所选任务相关文件；未统计目录也可预览，二次确认后清理。';
 $('#cross-sites-visible').disabled=busy||!crossVisibleStations.length;
 renderCrossBenefit(chosen);
 const bonusImpact=selectedBonusImpactText(chosen);
 if(bonusImpact)$('#cross-benefit-note').textContent=bonusImpact+($('#cross-benefit-note').textContent?' ':'')+$('#cross-benefit-note').textContent;
 if(hidden)$('#cross-benefit-note').textContent=`注意：${hidden} 份已选资源在当前筛选外，仍包含在预览中。`+$('#cross-benefit-note').textContent;
 $('#cross-benefit-note').classList.toggle('warning-text',Boolean(hidden));
 $('#cross-cleanup').classList.toggle('hidden',!chosen.length);
 $('#cross-selection-empty').classList.toggle('hidden',Boolean(chosen.length));
 $('#page-crossseed').classList.toggle('has-resource-selection',Boolean(chosen.length));
 updateCleanupInset();
 if(typeof updateCrossTabBadges==='function')updateCrossTabBadges();
 const focusCtx=$('#cross-focus-context');if(focusCtx)focusCtx.textContent=crossSites?.size?'保留站点：'+[...crossSites].map(siteName).join(' · '):'尚未选择保留站点 · 当前从全部资源中筛选';
}
function updateCleanupInset(){
 const bar=$('#cross-cleanup');if(!bar||bar.classList.contains('hidden'))return;
 const rect=bar.getBoundingClientRect(),space=Math.ceil(rect.height+window.innerHeight-rect.bottom+16);
 document.documentElement.style.setProperty('--cleanup-reserve',space+'px');
 if(document.activeElement?.closest('#page-crossseed'))keepReviewFocusVisible(document.activeElement);
}
function keepReviewFocusVisible(target){
 const bar=$('#cross-cleanup');
 if(!bar||bar.classList.contains('hidden')||bar.contains(target)||!target?.getBoundingClientRect)return;
 const rect=target.getBoundingClientRect(),top=bar.getBoundingClientRect().top;
 let bottom=rect.bottom;
 if(target.closest?.('.resource-toolbar,.resource-extra-filters,.active-filter-bar,.cross-task-actions')){
  const end=$('.cross-task-actions').getBoundingClientRect().bottom;
  // Keep the nearby selection controls reachable without scrolling the focused
  // input offscreen on small phones or when the extra filters are expanded.
  if(end-rect.top<top-24)bottom=Math.max(bottom,end);
 }
 if(bottom>top-12&&rect.top<window.innerHeight)window.scrollBy({top:bottom-top+12,behavior:'instant'});
}
function filterIcon(column){
 const button=document.createElement('button');button.type='button';button.className='column-filter-button';button.setAttribute('aria-label','筛选'+column.getDefinition().title);
 button.innerHTML='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 3h12L9.5 8v4l-3 1V8z"/></svg>';
 return button;
}
function filterPopup(field,title,kind='text',stationTable=false,choices=()=>[]){
 return (event,column)=>{
  const filters=stationTable?crossSiteColumnFilters:crossColumnFilters,current=filters[field]||{},box=document.createElement('div');box.className='column-filter-popup';
  const label=document.createElement('strong');label.textContent='筛选 · '+title;box.append(label);
  if(field==='seed_days'){const hint=document.createElement('p');hint.className='muted';hint.textContent='按最短做种天数筛选；组内最长天数可能超过上限。';box.append(hint);}
  const close=document.createElement('button');close.className='text-button';close.type='button';close.textContent='清除此列筛选';
  const apply=rule=>{if(Object.values(rule).some(v=>Array.isArray(v)?v.length:v!==''&&v!=null))filters[field]=rule;else delete filters[field];applyCrossTableFilters(stationTable);};
  let readRule;
  if(kind==='number'||kind==='bytes'){
   const scale=kind==='bytes'?1073741824:1,range=document.createElement('div');range.className='filter-range';
   for(const [key,text]of [['min','最小'],['max','最大']]){const wrap=document.createElement('label');wrap.textContent=text+(kind==='bytes'?' GiB':'');const input=document.createElement('input');input.type='number';input.min='0';input.step='any';input.setAttribute('aria-label',title+text+(kind==='bytes'?' GiB':''));input.value=current[key]==null||current[key]===''?'':Number(current[key])/scale;input.dataset.bound=key;wrap.append(input);range.append(wrap);}
   readRule=()=>{const inputs=[...range.querySelectorAll('input')];if(inputs.some(i=>!i.reportValidity()))return null;return Object.fromEntries(inputs.map(i=>[i.dataset.bound,i.value===''?'':Number(i.value)*scale]));};box.append(range);
  }else if(kind==='choices'){
   const list=document.createElement('div');list.className='filter-choices';const selectedValues=new Set(current.values||[]);
   for(const [value,text]of choices()){const label=document.createElement('label'),input=document.createElement('input');input.type='checkbox';input.value=value;input.checked=selectedValues.has(value);label.append(input,document.createTextNode(text));list.append(label);}
   readRule=()=>({values:[...list.querySelectorAll('input:checked')].map(i=>i.value)});box.append(list);
  }else{
   const input=document.createElement('input');input.type='search';input.placeholder='输入关键词';input.value=current.query||'';input.setAttribute('aria-label',title+'筛选关键词');
   readRule=()=>({query:input.value.trim()});box.append(input);
  }
  // Filtering may reset the table scroll and close its popup. Apply after the
  // whole range or station selection is entered so typing is never interrupted.
  const submit=document.createElement('button');submit.type='button';submit.className='button small primary';submit.textContent='应用筛选';
  const commit=()=>{const rule=readRule();if(rule)apply(rule);};submit.addEventListener('click',commit);
  box.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.tagName==='INPUT'){e.preventDefault();commit();}});
  close.addEventListener('click',()=>{delete filters[field];box.querySelectorAll('input').forEach(i=>{if(i.type==='checkbox')i.checked=false;else i.value='';});applyCrossTableFilters(stationTable);});
  const actions=document.createElement('div');actions.className='actions';actions.append(submit,close);box.append(actions);return box;
 };
}
function filterColumn(title,field,kind='text',station=false,choices){return {title,field,headerPopup:filterPopup(field,title,kind,station,choices),headerPopupIcon:filterIcon};}
function resourceFilterSignature(query,kind,only,kept,selection,columns){
 return JSON.stringify([query,kind,only,[...kept].sort(),only?[...selection].sort():[],columns]);
}
function syncCrossFilterSelect(select,rule){
 select.querySelector('option[data-filter-summary]')?.remove();
 const values=rule?.values||[],value=values[0]||'';
 if(values.length>1||(value&&![...select.options].some(o=>o.value===value))){
  const summary=document.createElement('option');summary.dataset.filterSummary='true';summary.disabled=true;
  summary.textContent=values.length>1?`已选 ${values.length} 项（表头可调整）`:'已选项当前未在列表中';
  select.append(summary);select.selectedIndex=select.options.length-1;
  select.title=values.join(' / ');
 }else{select.value=value;select.removeAttribute('title');}
}
function applyCrossTableFilters(station=false){
 if(station){renderCrossSiteGrid(crossStationPool);queueCrossSummary();return;}
 for(const [id,field]of [['cross-tag-filter','tags'],['cross-category-filter','categories'],['cross-client-filter','clients'],['cross-release-filter','release_origin'],['cross-format-filter','release_tags']])syncCrossFilterSelect($('#'+id),crossColumnFilters[field]);
 renderResourceFilterChips();
 const table=crossTable;if(!crossTableReady)return;
 const query=$('#cross-task-search').value.trim().toLowerCase(),kind=$('#cross-kind').value,only=$('#cross-only-selected').checked,kept=crossSites||new Set();
 const signature=resourceFilterSignature(query,kind,only,kept,crossSelected,crossColumnFilters);
 if(crossFilterSource!==crossRenderedResources||crossFilterSignature!==signature){
  crossFilterSource=crossRenderedResources;crossFilterSignature=signature;
  table.setFilter(g=>!g.sites.some(s=>kept.has(s))&&(!query||g.search.includes(query))&&(!only||crossSelected.has(g.id))&&matchesResourceKind(g,kind)&&matchesCrossColumns(g,crossColumnFilters));
 }
 const filters=station?crossSiteColumnFilters:crossColumnFilters;
 for(const column of table.getColumns())column.getElement().classList.toggle('column-filter-active',Boolean(filters[column.getField()]));
 queueCrossSummary();
}
// Keep heavy task members outside the grid. Tabulator data exports clone rows.
function crossGridRows(groups){return groups.map(g=>({id:g.id,title:g.title,search:g.search,releaseInfo:g.releaseInfo,release_origin:g.release_origin,release_tags:g.release_tags,path:g.display.content_path||g.display.save_path,sites:g.sites,site_count:g.site_count,task_count:g.task_count,sharing:g.sharing,storage_coverage:g.storage_coverage,unique_files:g.unique_files,amount:g.amount,allocated:g.allocated,uploaded:g.uploaded,seed_days:g.seed_days,seed_days_max:g.seed_days_max,idle_days:g.idle_days,upload_multiple:g.upload_multiple,tags:g.tags,categories:g.categories,clients:g.clients,eligible:g.eligible,selectable:g.selectable,eligibility:g.eligibility,reason:g.reason}));}
function crossTableOptions(){return {layout:'fitColumns',index:'id',columnDefaults:{resizable:true,headerSortTristate:true,headerTooltip:true,vertAlign:'middle'},placeholder:'当前筛选下没有资源',locale:'zh-cn',langs:{'zh-cn':{pagination:{page_size:'每页',page_title:'显示页',first:'首页',first_title:'首页',last:'末页',last_title:'末页',prev:'上一页',prev_title:'上一页',next:'下一页',next_title:'下一页',all:'全部',counter:{showing:'显示',of:'/',rows:'项',pages:'页'}}}},renderVertical:'virtual'};}
function filteredStationTiles(sites,query,group,filters,sorts,profiles){
 const text=query.trim().toLowerCase();
 return sites.filter(s=>(!text||s.search.includes(text))&&(group==='all'||(profiles[s.id]?.group||'other')===group)&&matchesCrossColumns(s,filters)).sort((a,b)=>{
  for(const sort of sorts){
   if(sort.field==='profile'){const rank=profileRank(profiles[a.id])-profileRank(profiles[b.id]);if(rank)return rank;if(a.amount==null&&b.amount!=null)return 1;if(b.amount==null&&a.amount!=null)return -1;const size=(b.amount||0)-(a.amount||0)||(b.count||0)-(a.count||0);if(size)return size;continue;}
   const field=sort.field==='search'?'name':sort.field,av=a[field],bv=b[field],delta=typeof av==='string'?av.localeCompare(bv,'zh-CN'):(av||0)-(bv||0);if(delta)return (sort.dir==='asc'?1:-1)*delta;}return a.name.localeCompare(b.name,'zh-CN');
 });
}
function renderCrossSiteGrid(sites){
 crossStationPool=sites;
 crossVisibleStations=filteredStationTiles(sites,$('#cross-site-search').value,$('#cross-site-group').value,crossSiteColumnFilters,crossStationSort,stationProfiles.profiles);
 const html=crossVisibleStations.map(s=>`<button type="button" class="station-tile" data-cross-site="${esc(s.id)}" aria-label="保留 ${esc(s.name)}，${number(s.count)} 份资源，占用 ${s.amount==null?'未统计':bytes(s.amount)}" title="${esc(s.name)} · ${esc(stationProfile(s).label)} · 剩余关联占用 ${s.amount==null?'未统计':bytes(s.amount)} · ${number(s.tracker_count)} 个 Tracker 地址${s.unmeasured?' · 含未统计文件':''}" ${busy?'disabled':''}><span class="tile-head">${siteIcon(s)}<strong>${esc(s.name)}</strong><span class="tier-dot tier-${esc(profileTone(stationProfile(s)))}" aria-hidden="true"></span><span class="tile-check" aria-hidden="true">＋</span></span><span class="tile-summary"><span>${number(s.count)} 份资源</span><strong>${s.amount==null?'未统计':bytes(s.amount)+(s.unmeasured?' *':'')}</strong></span></button>`).join('')||'<p class="grid-empty">当前没有剩余站点，或没有符合筛选的站点。</p>';
 if(crossStationMarkup!==html){$('#cross-site-grid').innerHTML=html;crossStationMarkup=html;}
 $('#cross-site-visible-count').textContent=`显示 ${crossVisibleStations.length} / ${sites.length} 站`;
 const sort=crossStationSort[0]||{field:'profile',dir:'asc'};$('#cross-site-sort').value=sort.field+':'+sort.dir;
 for(const input of $$('#cross-site-numeric input')){const [field,bound]=input.dataset.siteBound.split(':');const v=crossSiteColumnFilters[field]?.[bound];input.value=v==null||v===''?'':v/(field==='amount'?1024**3:1);}
 $('#cross-sites-visible').disabled=busy||!crossVisibleStations.length;
}
function ensureCrossTables(groups){
 if(!crossTable){
  crossTable=new Tabulator('#cross-resource-table',{...crossTableOptions(),maxHeight:580,data:crossGridRows(groups),pagination:true,paginationSize:50,paginationSizeSelector:[25,50,100],paginationButtonCount:3,paginationCounter:'rows',paginationOutOfRange:'first',initialSort:[{column:'amount',dir:'desc'}],rowFormatter:row=>{const el=row.getElement(),g=row.getData();el.dataset.resourceRow=g.id;el.tabIndex=0;el.setAttribute('aria-selected',String(crossSelected.has(g.id)));el.classList.toggle('cross-selected-row',crossSelected.has(g.id));el.classList.toggle('cross-multi-row',g.site_count>1);el.classList.toggle('cross-protected-row',!g.eligible);},columns:[
   {title:'选择',field:'pick',width:compactResourceLayout()?34:54,minWidth:34,headerSort:false,resizable:false,formatter:cell=>{const g=cell.getRow().getData();return `<input type="checkbox" data-cross-resource="${esc(g.id)}" ${crossSelected.has(g.id)?'checked':''} ${canSelectCross(g)&&!busy?'':'disabled'} title="${esc(g.reason)}" aria-label="选择资源 ${esc(g.title)}">`;}},
   {...filterColumn('资源 / 保存位置','title'),minWidth:140,widthGrow:3,variableHeight:true,formatter:cell=>{const g=cell.getRow().getData();return `<div class="grid-resource-title"><div class="resource-name-line"><button class="task-name" data-cross-group="${esc(g.id)}" title="${esc(g.title)}">${esc(g.title)}</button><span class="task-count-badge ${g.eligible?'':'protected'}" title="${esc(g.reason)}">${g.task_count} 任务</span>${!canSelectCross(g)?`<span class="tag amber" title="${esc(g.reason)}">不可选</span>`:''}</div><div class="resource-reference-line">${isReusedResource(g)?'<span class="sharing-label">复用做种</span>':''}<span class="cross-path" title="${esc(g.path)}">${esc(g.path)}</span>${pathCopyButton(g.path)}</div><div class="mobile-official-origin">${resourceOriginCell(g)}</div><div class="mobile-resource-sites"><span title="${esc(g.sites.map(siteName).join(' · '))}">${esc(g.sites.map(siteName).join(' · '))}</span></div></div>`;}},
   {...filterColumn('官种归属','release_origin','choices',false,()=>releaseOriginChoices(crossResources())),minWidth:145,width:160,variableHeight:true,headerSort:false,headerTooltip:'根据任务名及文件名推断的原发布站，与当前做种站点分开。点击归属可查看依据并校对。',formatter:cell=>resourceOriginCell(cell.getRow().getData())},
   {...filterColumn('做种站点','sites','choices',false,()=>data.sites.map(s=>[s.id,s.name])),minWidth:220,widthGrow:2,headerSort:false,formatter:cell=>resourceStationChips(cell.getRow().getData().sites)},
   {...filterColumn('任务','task_count','number'),minWidth:100,width:100,sorter:'number',hozAlign:'right',formatter:cell=>`<span class="metric-tasks">${number(cell.getValue())}</span>`},
   {...filterColumn('占用空间','amount','bytes'),minWidth:84,width:compactResourceLayout()?92:125,sorter:'number',hozAlign:'right',formatter:cell=>`<div class="grid-number"><span class="${capacityClass(cell.getValue())}">${cell.getValue()==null?'未统计':bytes(cell.getValue())}</span><small>${storageNote(cell.getRow().getData())}</small></div>`},
   {...filterColumn('累计上传','uploaded','bytes'),minWidth:125,headerTooltip:'下载器报告的累计上传量；复用资源将全部关联任务上传量相加。同一任务仅计一次，不采集近期上传。',sorter:'number',hozAlign:'right',formatter:cell=>`<span class="metric-files">${bytes(cell.getValue())}</span>`},
   {...filterColumn('做种天数','seed_days','number'),minWidth:145,headerTooltip:'各关联任务的最短～最长做种天数，不相加。排序和数值筛选使用最短天数；任一任务未知则不参与范围筛选。',sorter:'number',hozAlign:'right',formatter:cell=>{const g=cell.getRow().getData();return g.seed_days==null?'未知':`<span class="metric-trackers">${g.seed_days.toFixed(1)}${Math.abs(g.seed_days_max-g.seed_days)>.05?'～'+g.seed_days_max.toFixed(1):''}</span>`;}},
   {...filterColumn('无活动天数','idle_days','number'),minWidth:135,headerTooltip:'距所有关联任务中最近一次上传或下载活动的天数。不是精确的最后上传时间；任一任务时间未知则显示未知。',sorter:'number',hozAlign:'right',formatter:cell=>cell.getValue()==null?'未知':Number(cell.getValue()).toFixed(1)},
   {...filterColumn('上传回报','upload_multiple','number'),minWidth:125,headerTooltip:'关联任务累计上传合计 ÷ 已扫描的去重占用空间，不是站内分享率。未扫描或占用为零时显示未知。',sorter:'number',hozAlign:'right',formatter:cell=>cell.getValue()==null?'未知':Number(cell.getValue()).toFixed(2)+'×'},
   {...filterColumn('选择条件','eligibility','choices',false,()=>[['allowed','可整份清理'],['protected','受保护 · 可确认清理'],['blocked','状态暂不支持']]),minWidth:145,formatter:cell=>{const g=cell.getRow().getData();return `<span class="tag ${g.eligible?'':'amber'}" title="${esc(g.reason)}">${g.eligible?'可整份清理':canSelectCross(g)?'受保护 · 可确认清理':'状态暂不支持'}</span>`;}}
  ].map(c=>({...c,visible:resourceColumnVisible(c.field,workbenchPreferences.columnView)}))});
  crossTable.on('tableBuilt',()=>{crossTableReady=true;crossRenderedResources=groups;applyPresetSort();maybeApplyDefaultPreset();applyResourceColumns();applyCrossTableFilters();refreshCrossSelectionRows();});crossTable.on('dataFiltered',queueCrossSummary);crossTable.on('dataSorted',queueCrossSummary);crossTable.on('renderComplete',refreshCrossSelectionRows);
 }
}
function renderCrossSeed(){
 const groups=crossResources(),complete=Boolean(data?.files_complete);
 crossSiteUniverse=new Set((data?.sites||[]).filter(visibleStorageSite).map(s=>s.id));
 if(crossSites===null&&policy)crossSites=new Set(policy.resource_keep_sites||[]);
 if(crossSites&&data){const next=new Set();for(const id of crossSites){const hosts=crossSiteHosts.get(id)||[],matches=data.sites.filter(s=>s.id===id||s.hosts.some(h=>hosts.includes(h)));if(matches.length)matches.forEach(s=>next.add(s.id));else next.add(id);}crossSites=next;crossSiteHosts=new Map(data.sites.map(s=>[s.id,s.hosts]));}
 const kept=crossSites||new Set(),pool=remainingCrossSites(groups,data?.sites||[],kept),available=pool.available;
 const allowed=new Set(available.filter(canSelectCross).map(g=>g.id));crossSelected=new Set([...crossSelected].filter(id=>allowed.has(id)));
 $('#cross-count').textContent=complete?number(groups.length):'';
 $('#cross-scan-details').textContent=complete?'同步列表变化':'读取资源列表';$('#cross-scan-disk').textContent=data?.disk_scanned?'核对磁盘变化':'扫描磁盘占用';
 $('#cross-readiness').textContent=data?.cache?.needs_refresh?(data.cache.refresh_reason||'数据需要更新，请同步下载器变化后继续审核。'):!complete?'先读取任务文件清单，才能按实际共用文件去重。':'勾选保留站点后立即排除其全部资源；完全被覆盖的站点自动隐藏。剩下的资源不与保留站点共用文件。';
 $('#cross-readiness').classList.toggle('hidden',complete&&!data?.cache?.needs_refresh);
 $('#cross-stats').innerHTML=[['去重资源',complete?number(groups.length):'待读取'],['其中多站资源',complete?number(groups.filter(g=>g.site_count>1).length):'—'],['已由选定站点保留',complete?number(groups.length-available.length):'—'],['剩余待筛选资源',complete?number(available.length):'—']].map(([name,value])=>`<div><span>${name}</span><strong>${value}</strong></div>`).join('');
 $('#cross-kept-sites').innerHTML=kept.size?[...kept].map(id=>{const site=data?.sites.find(s=>s.id===id);return `<button type="button" class="kept-site-chip" data-unkeep-site="${esc(id)}" title="点击取消保留 ${esc(site?.name||id)}" aria-label="撤销保留 ${esc(site?.name||id)}">${site?siteIcon(site):''}<span>${esc(site?.name||id)}</span></button>`;}).join(''):'<span class="muted">尚未选择，当前列出全部资源</span><button type="button" class="button small" data-open-site-picker>选择保留站点</button>';
 $('.cross-kept-area').classList.toggle('is-empty',!kept.size);
 $('#cross-site-count').textContent=`已保留 ${kept.size} 个站点 · ${pool.sites.length} 个站点仍有待筛选资源`;
 const pickerDetails=$('.cross-picker-options');
 if(pickerDetails&&complete&&pool.sites.length===0&&pickerDetails.open){pickerDetails.open=false;}
 const pickerSub=$('#cross-picker-subtitle');
 if(pickerSub&&complete&&pool.sites.length===0)pickerSub.textContent='全部站点已加入保留范围';
 $('#cross-site-remainder').textContent=`${complete?`已隐藏 ${pool.covered} 个已被保留站点完全覆盖的站点。`:''}关联占用随保留选择实时更新；不同站点共享部分不可相加。Tracker 为该站全部地址数。${pool.sites.some(s=>s.unmeasured)?' 未统计不等于零；* 表示部分目录未统计，仅显示已统计占用。':''}`;
 const saved=new Set(policy?.resource_keep_sites||[]),dirty=saved.size!==kept.size||[...kept].some(s=>!saved.has(s));
 $('#cross-save-sites').disabled=busy||!dirty;$('#cross-site-memory').textContent=dirty?'筛选已生效；可记住这些站点，下次自动沿用。':'已记住保留站点。';
 $('#cross-save-sites').textContent=dirty?'记住选择':'已记住';$('#cross-save-sites').title=$('#cross-site-memory').textContent;
 $('#cross-sites-none').disabled=busy||!kept.size;
 for(const id of ['cross-sites-all','cross-sites-invert'])$('#'+id).disabled=busy||!complete;
 $('#cross-scan-details').disabled=busy;$('#cross-scan-disk').disabled=busy||!complete;
 if(!$('#page-crossseed').classList.contains('hidden')){
  renderReleaseFilters(groups);renderCrossSiteGrid(pool.sites);ensureCrossTables(groups);
  if(crossTableReady){if(crossRenderedResources!==groups){crossRenderedResources=groups;crossTable.replaceData(crossGridRows(groups)).then(()=>{applyCrossTableFilters();refreshCrossSelectionRows();});}else{applyCrossTableFilters();refreshCrossSelectionRows();}}
 }
 updateCrossSummary();
 renderCrossTools();
 if(typeof renderKeepOptimizer==='function')renderKeepOptimizer();
}
function sharingDetail(g){
 const reused=isReusedResource(g);
 return `<section class="sharing-detail"><strong>${reused?'复用做种':'独立任务'}</strong><p>${reused?'关联任务共用全部或部分文件，统一作为一组展示。保留任一关联站点会隐藏整组；删除前核对所有保留任务的引用。代表名称可能无法概括组内所有内容。':'只有一个任务；同一任务也可能包含多个站点的 tracker。'}</p><div class="sharing-metrics"><span>去重占用 <b>${measuredStorage(g)==null?'未统计':bytes(measuredStorage(g))}</b></span><span>累计上传合计 <b>${bytes(g.uploaded)}</b></span><span>${number(g.unique_files)} 个种子文件</span></div><small>${storageNote(g)}。占用按扫描范围内的实际文件计一次；上传取下载器累计值，关联任务相加。文件关系来自路径及已扫描硬链接，不校验内容。</small>${g.shared_samples?.length?`<details><summary>查看共用文件示例</summary>${g.shared_samples.map(f=>`<div class="sharing-sample"><code>${esc(f.path)}</code><span>${f.task_count} 个任务</span></div>`).join('')}</details>`:''}</section>`;
}
let resourceDetailState={id:'',query:'',page:1};
function resourceMemberRows(members,query){
 const q=query.trim().toLowerCase();
 return members.filter(t=>!q||[t.name,t.media?.title,t.save_path,t.content_path,t.tags,t.sites.map(siteName).join(' ')].join(' ').toLowerCase().includes(q));
}
function openCrossGroup(id,resume=false){
 const g=crossResources().find(g=>g.id===id);if(!g)return;
 if(!resume||resourceDetailState.id!==id)resourceDetailState={id,query:'',page:1};
 const state=resourceDetailState,members=[...g.members].sort((a,b)=>(b.uploaded||0)-(a.uploaded||0));
 modal('资源关联的做种任务',`${!canSelectCross(g)?`<div class="info-box">${esc(g.reason)}</div>`:''}${releaseDetail(g.release)}${sharingDetail(g)}<p class="muted">${number(g.task_count)} 个任务 · ${number(g.site_count)} 个站点 · 按累计上传排序。上传量来自各下载器任务，多 tracker 任务无法按站点拆分。</p><input id="resource-task-search" type="search" aria-label="搜索关联任务" placeholder="搜索任务名、站点、标签或路径" value="${esc(state.query)}"><div class="table-scroll resource-members-scroll"><table class="resource-members-table"><thead><tr><th>下载器 / 站点</th><th>任务 / 保存位置</th><th>文件数</th><th>累计上传</th><th>分享率</th><th>做种天数</th></tr></thead><tbody id="resource-task-body"></tbody></table></div><div class="station-task-pages"><span id="resource-task-count"></span><button id="resource-task-prev" class="button small">上一页</button><button id="resource-task-next" class="button small">下一页</button></div>`, 'resource-tasks-dialog');
 const render=()=>{
  const rows=resourceMemberRows(members,state.query),pages=Math.max(1,Math.ceil(rows.length/50));state.page=Math.min(state.page,pages);
  $('#resource-task-body').innerHTML=rows.slice((state.page-1)*50,state.page*50).map(t=>`<tr><td><span class="client-tag">${esc(downloaderName(t))}</span><div>${esc(t.sites.map(siteName).join(' · '))}</div></td><td><button class="task-name" data-inspect="${esc(t.hash)}" data-from-group="${esc(id)}">${esc(t.media?.title||t.name)}</button>${!t.selectable?` <span class="tag amber">不可清理：${esc(t.state||'未完成/异常')}${t.progress!=null&&t.progress<0.9999?' · '+(t.progress*100).toFixed(1)+'%':''}</span> <button type="button" class="text-button" data-remove-stuck-hash="${esc(t.hash)}" data-remove-stuck-client="${esc(t.client_id||(t.hash.startsWith('tr:')?'transmission':'qb'))}" title="仅从下载器移除此未完成/异常任务，保留硬盘文件">仅移除任务</button>`:''}${officialBadge(releasePresentation(t.release))}${t.media?`<div><button class="text-button media-button" data-media="${esc(t.media.key)}">${t.media.status==='suggested'?'确认候选中文名':'匹配 / 校对中文名'} ↗</button></div>`:''}<div class="path-value">${esc(t.content_path||t.save_path)}</div></td><td>${number(g.member_file_counts?.[t.hash])}</td><td class="metric-files">${bytes(t.uploaded)}</td><td>${t.ratio==null||t.ratio<0?'未知':t.ratio>=1e12?'∞':Number(t.ratio).toFixed(2)}</td><td class="metric-trackers">${t.seeding_time==null?'未知':(t.seeding_time/86400).toFixed(1)}</td></tr>`).join('')||empty('没有匹配的关联任务。',6);
  $('#resource-task-count').textContent=`${number(rows.length)} / ${number(g.task_count)} 个任务 · ${state.page} / ${pages} 页`;
  $('#resource-task-prev').disabled=state.page<=1;$('#resource-task-next').disabled=state.page>=pages;
 };
 on('#resource-task-body','click',async e=>{
  const rmBtn=e.target.closest('[data-remove-stuck-hash]');
  if(!rmBtn||busy)return;
  const h=rmBtn.dataset.removeStuckHash,cid=rmBtn.dataset.removeStuckClient||'qb';
  rmBtn.disabled=true;rmBtn.textContent='移除中…';
  try{
   await api('client/action',{client_id:cid,hashes:[h],action:'delete_task'});
   toast('已从下载器移除该异常任务（硬盘文件已保留），正在刷新列表…');
   rmBtn.textContent='已移除';
   if(typeof reload==='function'){
    await reload();
    if(crossResources().some(item=>item.id===id))openCrossGroup(id,true);
    else $('#dialog')?.close();
   }
  }catch(err){
   rmBtn.disabled=false;rmBtn.textContent='仅移除任务';
   toast('移除失败：'+(err.message||err));
  }
 });
 on('#resource-task-search','input',e=>{state.query=e.target.value;state.page=1;render();});
 on('#resource-task-prev','click',()=>{state.page--;render();});on('#resource-task-next','click',()=>{state.page++;render();});render();
}

function resourceSelection(){return {resource_ids:[...crossSelected],keep_sites:[...(crossSites||[])],hashes:[],orphan_paths:[],allow_protected:true};}
function toggleResourceRow(id){if(busy||!canSelectCross(crossResources().find(g=>g.id===id)))return;crossSelected.has(id)?crossSelected.delete(id):crossSelected.add(id);resourceSelectionChanged();}
function bindCrossSeed(){
 if(typeof ResizeObserver==='function')new ResizeObserver(updateCleanupInset).observe($('#cross-cleanup'));
 window.addEventListener('resize',updateCleanupInset);
 on('#page-crossseed','focusin',e=>keepReviewFocusVisible(e.target));
 if(typeof matchMedia==='function')matchMedia('(max-width:600px)').addEventListener('change',applyResourceColumns);
 bindCrossTools();
 on('#cross-more-filters','click',()=>setResourceFiltersOpen($('#cross-more-filters').getAttribute('aria-expanded')!=='true'));
 on('#cross-extra-filters','keydown',e=>{if(e.key==='Escape'){e.preventDefault();setResourceFiltersOpen(false);$('#cross-more-filters').focus();}});
 try{const saved=JSON.parse(localStorage.getItem('qbclean.workbench')||'{}');if(['common','activity','all'].includes(saved.columnView))workbenchPreferences.columnView=saved.columnView;workbenchPreferences.pickerOpen=saved.pickerOpen===true;}catch{}
 $('.cross-picker-options').open=workbenchPreferences.pickerOpen;
 on('.cross-picker-options','toggle',e=>{workbenchPreferences.pickerOpen=e.target.open;saveWorkbenchPreferences();});
 $('#cross-column-view').value=workbenchPreferences.columnView;
 on('#cross-column-view','change',e=>{workbenchPreferences.columnView=e.target.value;saveWorkbenchPreferences();applyResourceColumns();});
 on('#cross-filter-chips','click',e=>{const b=e.target.closest('[data-clear-resource-filter]');if(!b)return;const key=b.dataset.clearResourceFilter;if(key==='@query')$('#cross-task-search').value='';else if(key==='@kind')$('#cross-kind').value='all';else if(key==='@selected')$('#cross-only-selected').checked=false;else delete crossColumnFilters[key];applyCrossTableFilters();});
 if($('#cross-focus'))on('#cross-focus','click',()=>{const focused=$('#page-crossseed').classList.toggle('focus-resources');$('#cross-focus').textContent=focused?'返回站点选择':'专注列表';$('#cross-focus').setAttribute('aria-pressed',String(focused));if(crossTableReady)crossTable.redraw(true);$('#cross-focus').scrollIntoView({block:'start'});});
 for(const [id,field]of [['cross-tag-filter','tags'],['cross-category-filter','categories'],['cross-client-filter','clients'],['cross-release-filter','release_origin'],['cross-format-filter','release_tags']])on('#'+id,'change',e=>{if(e.target.value)crossColumnFilters[field]={values:[e.target.value]};else delete crossColumnFilters[field];applyCrossTableFilters();});
 on('#cross-site-search','input',()=>applyCrossTableFilters(true));
 on('#cross-reset-site-filters','click',()=>{crossSiteColumnFilters={};$('#cross-site-search').value='';$('#cross-site-group').value='all';applyCrossTableFilters(true);});
 on('#cross-site-grid','click',e=>{const b=e.target.closest('[data-cross-site]');if(!b||busy)return;crossSites.add(b.dataset.crossSite);crossSelectionChanged();});
 on('#cross-site-group','change',()=>applyCrossTableFilters(true));
 on('#cross-site-sort','change',e=>{const [field,dir]=e.target.value.split(':');crossStationSort=[{field,dir}];applyCrossTableFilters(true);});
 on('#cross-site-numeric','input',e=>{const input=e.target;if(!input.dataset.siteBound||!input.validity.valid)return;const [field,bound]=input.dataset.siteBound.split(':');crossSiteColumnFilters[field]={...crossSiteColumnFilters[field],[bound]:input.value===''?null:Number(input.value)*(field==='amount'?1024**3:1)};const focus=input.dataset.siteBound;applyCrossTableFilters(true);document.querySelector(`[data-site-bound="${focus}"]`)?.focus();});
 on('#cross-kept-sites','click',e=>{if(e.target.closest('[data-open-site-picker]')){$('.cross-picker-options').open=true;$('#cross-site-search').focus();return;}const b=e.target.closest('[data-unkeep-site]');if(!b||busy)return;crossSites.delete(b.dataset.unkeepSite);crossSelectionChanged();});
 for(const [id,mode]of [['cross-sites-all','all'],['cross-sites-none','none'],['cross-sites-invert','invert']])on('#'+id,'click',()=>{if(busy)return;crossSites=mode==='all'?new Set(crossSiteUniverse):mode==='none'?new Set():invertChoices(crossSiteUniverse,crossSites);crossSelectionChanged();});
 on('#cross-sites-visible','click',()=>{if(busy)return;crossVisibleStations.forEach(s=>crossSites.add(s.id));crossSelectionChanged();});
 on('#cross-save-sites','click',async()=>{const value=await api('resource-sites',{sites:[...crossSites]});policy.resource_keep_sites=value.sites;activePlan=null;renderCrossSeed();toast('已记住想保留的站点。');});
 for(const id of ['cross-task-search','cross-only-selected','cross-kind'])on('#'+id,id==='cross-task-search'?'input':'change',()=>applyCrossTableFilters());
 on('#cross-reset-filters','click',()=>{crossColumnFilters={};$('#cross-task-search').value='';$('#cross-kind').value='all';$('#cross-only-selected').checked=false;applyCrossTableFilters();});
 on('#cross-scan-details','click',()=>launch('details'));on('#cross-scan-disk','click',()=>launch('disk'));
 on('#cross-resource-table','change',e=>{const id=e.target.dataset.crossResource;if(!id||busy)return;const g=crossRows().find(g=>g.id===id);if(!canSelectCross(g))return;e.target.checked?crossSelected.add(id):crossSelected.delete(id);resourceSelectionChanged();});
 on('#cross-resource-table','click',e=>{const origin=e.target.closest('[data-resource-origin]');if(origin){openResourceOrigin(origin.dataset.resourceOrigin);return;}const b=e.target.closest('[data-cross-group]');if(b){openCrossGroup(b.dataset.crossGroup);return;}if(e.target.closest('input,button,a,select')||String(window.getSelection()).trim())return;const row=e.target.closest('[data-resource-row]');if(row)toggleResourceRow(row.dataset.resourceRow);});
 on('#cross-resource-table','keydown',e=>{if((e.key===' '||e.key==='Enter')&&e.target.matches('[data-resource-row]')){e.preventDefault();toggleResourceRow(e.target.dataset.resourceRow);}});
 for(const [id,mode]of [['cross-select-page','page'],['cross-select-all','all'],['cross-invert-tasks','invert']])on('#'+id,'click',()=>{if(busy||!data?.files_complete)return;const rows=mode==='page'&&crossTableReady?crossPageRows(crossRows(),crossTable.getPage(),crossTable.getPageSize()):crossRows();crossSelected=selectCrossResources(rows,crossSelected,mode);resourceSelectionChanged();});
 on('#cross-clear-tasks','click',()=>{if(busy)return;crossSelected.clear();resourceSelectionChanged();});
 on('#cross-clear-sticky','click',()=>{if(busy)return;crossSelected.clear();resourceSelectionChanged();});
 on('#cross-clear-hidden','click',()=>{if(busy)return;const visible=new Set(crossRows().map(g=>g.id));crossSelected=new Set([...crossSelected].filter(id=>visible.has(id)));resourceSelectionChanged();});
 on('#cross-preview-tasks','click',()=>previewSelection(false,resourceSelection()));on('#cross-preview-files','click',()=>previewSelection(true,resourceSelection()));
 document.addEventListener('click',e=>{for(const m of $$('details.action-menu[open],#cross-site-numeric[open]')){if(!m.contains(e.target)||e.target.closest('.action-menu-list button'))m.open=false;}});
 if(typeof initKeepOptimizerEvents==='function')initKeepOptimizerEvents();
}
