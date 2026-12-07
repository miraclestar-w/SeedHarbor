'use strict';
let crossPresets=[],crossPresetLoaded=false,crossPresetLoading=false;
let crossInteractionRevision=0,defaultPresetPending=null,presetSortPending=null;
let defaultPresetId='';try{defaultPresetId=localStorage.getItem('seedharbor.default-preset')||'';}catch{}
let coverageSites=new Set(),coverageSort={field:'uniqueAmount',dir:-1};

function selectionBenefit(groups){
 const unique=[...new Map(groups.map(g=>[g.id,g])).values()];
 return unique.reduce((s,g)=>({count:s.count+1,tasks:s.tasks+g.task_count,
  allocated:s.allocated+(g.allocated||0),reclaim:s.reclaim+(g.estimated_reclaim||0),
  hardlinks:s.hardlinks+(g.retained_by_hardlinks||0),unknown:s.unknown+(g.estimated_reclaim==null||g.storage_coverage?.unmeasured?1:0),
  protected:s.protected+(g.eligible?0:1)}),{count:0,tasks:0,allocated:0,reclaim:0,hardlinks:0,unknown:0,protected:0});
}
function coverageComparison(resources,chosen){
 const rows=new Map([...chosen].map(id=>[id,{id,count:0,amount:0,uniqueCount:0,uniqueAmount:0,overlapCount:0,overlapAmount:0,overlapRatio:0}]));
 let count=0,amount=0,overlapCount=0,overlapAmount=0,unknown=0;
 const add=(total,size)=>total==null||size==null?null:total+size;
 for(const g of resources){
  const ids=[...new Set(g.sites)].filter(id=>rows.has(id));if(!ids.length)continue;
  const size=measuredStorage(g);count++;amount=add(amount,size);unknown+=size==null||g.storage_coverage?.unmeasured?1:0;
  if(ids.length>1){overlapCount++;overlapAmount=add(overlapAmount,size);}
  for(const id of ids){const r=rows.get(id);r.count++;r.amount=add(r.amount,size);if(ids.length===1){r.uniqueCount++;r.uniqueAmount=add(r.uniqueAmount,size);}else{r.overlapCount++;r.overlapAmount=add(r.overlapAmount,size);}}
 }
 for(const row of rows.values())row.overlapRatio=row.count?row.overlapCount/row.count:0;
 return {rows:[...rows.values()],count,amount,overlapCount,overlapAmount,unknown};
}
function resolvePresetSites(filters,sites){
 const selected=new Set(),missing=[];
 for(const id of filters.keep_sites||[]){
  const hosts=filters.site_hosts?.[id]||[],matches=sites.filter(s=>s.id===id||(s.hosts||[]).some(h=>hosts.includes(h)));
  if(matches.length)matches.forEach(s=>selected.add(s.id));else missing.push(id);
 }
 return {selected,missing};
}
function renderCrossBenefit(chosen){
 const s=selectionBenefit(chosen),ready=Boolean(data?.disk_scanned),cards=[
  ['已选资源',`${number(s.count)} 份`,`${number(s.tasks)} 个任务`],
  ['去重占用',ready&&(!s.unknown||s.allocated)?bytes(s.allocated)+(s.unknown?' + 待核对':''):'未统计','按实际文件计一次'],
  ['预计可释放',ready&&(!s.unknown||s.reclaim)?bytes(s.reclaim)+(s.unknown?' + 待核对':''):'待核对','以审核清单为准'],
  ['硬链接仍占用',ready?bytes(s.hardlinks):'待核对','其他硬链接仍在使用']];
 $('#cross-benefit').innerHTML=cards.map(([label,value,detail])=>`<div><span>${label}</span><strong>${value}</strong><small>${detail}</small></div>`).join('');
 $('#cross-benefit-note').textContent=(s.protected?`含 ${s.protected} 份受保护资源，审核时需额外确认。`:'')+(s.unknown&&ready?`${s.unknown} 份空间尚未核对。`:'')+(s.hardlinks&&ready?'其他硬链接仍占用 '+bytes(s.hardlinks)+'。':'')+(ready?'空间为缓存估算；保留任务引用的文件不会删除，以预览核对为准。':'占用未知不代表没有文件；预览时核对实际文件及保留引用。');
}
function renderCoverage(){
 if(!$('#cross-coverage-panel').open)return;
 const sites=data?.sites||[],valid=new Set(sites.map(s=>s.id));
 if($('#coverage-follow').checked)coverageSites=new Set([...(crossSites||[])].filter(id=>valid.has(id)));
 else coverageSites=new Set([...coverageSites].filter(id=>valid.has(id)));
 const query=$('#coverage-search').value.trim().toLowerCase();
 $('#coverage-options').innerHTML=sites.filter(s=>visibleStorageSite(s)||coverageSites.has(s.id)).filter(s=>[s.name,...(s.hosts||[])].join(' ').toLowerCase().includes(query)).map(s=>`<label class="coverage-option"><input type="checkbox" data-coverage-site="${esc(s.id)}" ${coverageSites.has(s.id)?'checked':''}>${siteIcon(s)}<span>${esc(s.name)}</span></label>`).join('');
 $('#coverage-count').textContent=`· ${coverageSites.size} 站`;
 const c=coverageComparison(crossResources(),coverageSites);
 $('#coverage-summary').innerHTML=[['合并覆盖',number(c.count)+' 份'],['合并占用',occupancyText(c.amount)],['多站重复资源',number(c.overlapCount)+' 份'],['复用占用（去重）',occupancyText(c.overlapAmount)]].map(([label,value])=>`<div><span>${label}</span><strong>${value}</strong></div>`).join('');
 $('#cross-coverage-hint').textContent=coverageSites.size?`${coverageSites.size} 站 · 合并覆盖 ${number(c.count)} 份${c.unknown?' · '+c.unknown+' 份占用未完整统计':''}`:'选择站点，比较各站额外保留的空间与重复覆盖';
 $('#coverage-body').innerHTML=c.rows.sort((a,b)=>coverageSort.dir*(a[coverageSort.field]-b[coverageSort.field])||a.id.localeCompare(b.id)).map(r=>`<tr><td>${esc(siteName(r.id))}</td><td>${number(r.count)}</td><td>${occupancyText(r.amount)}</td><td><span class="coverage-unique">${occupancyText(r.uniqueAmount)}</span><small>${number(r.uniqueCount)} 份</small></td><td>${occupancyText(r.overlapAmount)}<small>${number(r.overlapCount)} 份</small></td><td><span class="coverage-rate">${(r.overlapRatio*100).toFixed(0)}%</span><progress max="1" value="${r.overlapRatio}" aria-label="${esc(siteName(r.id))} 资源重复率"></progress></td></tr>`).join('')||empty('勾选至少一个对比站点。选择两个以上站点可查看重复情况。',6);
 $('#coverage-use').disabled=busy||!coverageSites.size;
}
function cleanColumnFilters(filters){
 return Object.fromEntries(Object.entries(filters).map(([field,r])=>[field,{query:r.query||'',min:r.min===''||r.min==null?null:Number(r.min),max:r.max===''||r.max==null?null:Number(r.max),values:r.values||[]}]));
}
function captureCrossFilters(){
 const sort=table=>typeof table?.getSorters==='function'?table.getSorters().map(s=>({field:s.field,dir:s.dir})):[];
 return {keep_sites:[...(crossSites||[])],site_hosts:Object.fromEntries((data?.sites||[]).map(s=>[s.id,s.hosts||[]])),resource_query:$('#cross-task-search').value,site_query:$('#cross-site-search').value,kind:$('#cross-kind').value,resource_filters:cleanColumnFilters(crossColumnFilters),site_filters:cleanColumnFilters(crossSiteColumnFilters),resource_sort:sort(crossTable),site_sort:crossStationSort,site_group:$('#cross-site-group').value};
}
function renderPresetOptions(selectedId=$('#cross-preset').value){
 $('#cross-preset').innerHTML='<option value="">未保存的筛选</option>'+crossPresets.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}${p.id===defaultPresetId?' · 默认':''}</option>`).join('');
 $('#cross-preset').value=selectedId;updatePresetButtons();
}
function updatePresetButtons(){$('#cross-preset-manage').disabled=busy||!$('#cross-preset').value;$('#cross-preset').disabled=busy;$('#cross-preset-save').disabled=busy||!data?.files_complete;$('#cross-coverage-open').disabled=busy||!data?.files_complete;}
async function loadCrossPresets(){
 if(crossPresetLoading)return;crossPresetLoading=true;
 const before=crossInteractionRevision;
 try{crossPresets=(await api('filter-presets')).presets;crossPresetLoaded=true;renderPresetOptions();
  if(defaultPresetId&&crossPresets.some(p=>p.id===defaultPresetId)){defaultPresetPending={id:defaultPresetId,revision:before};maybeApplyDefaultPreset();}
 }
 finally{crossPresetLoading=false;}
}
function renderCrossTools(){
 updatePresetButtons();renderCoverage();maybeApplyDefaultPreset();
 if(!crossPresetLoaded&&!crossPresetLoading&&data?.files_complete&&token&&!$('#page-crossseed').classList.contains('hidden'))loadCrossPresets().catch(e=>toast('筛选方案读取失败：'+e.message));
}
function openSavePreset(update=false){
 const existing=update?crossPresets.find(p=>p.id===$('#cross-preset').value):null;
 if(update&&!existing)return;
 const filters=captureCrossFilters();
 modal(update?'更新筛选方案':'保存筛选方案',`<form id="preset-save-form"><label class="preset-name">方案名称<input id="preset-name" maxlength="60" required value="${esc(existing?.name||'')}" placeholder="例如：保留主力站 · 大文件优先"></label><p class="muted">保存 ${filters.keep_sites.length} 个保留站点及当前筛选、排序；不保存待删勾选和解除保护确认。</p><div class="actions"><button class="button primary" type="submit">${update?'更新此方案':'保存方案'}</button></div></form>`);
 const revision=dialogRevision;let submitting=false;
 on('#preset-save-form','submit',async e=>{
  e.preventDefault();if(submitting)return;
  const name=$('#preset-name').value.trim();if(!name)throw Error('请填写方案名称');
  const controls=[...e.target.elements];submitting=true;controls.forEach(el=>el.disabled=true);
  try{
   const saved=await api('filter-presets',{id:existing?.id||null,name,filters});
   const current=$('#dialog').open&&dialogRevision===revision;
   crossPresets=[saved,...crossPresets.filter(p=>p.id!==saved.id)];renderPresetOptions(current?saved.id:$('#cross-preset').value);
   if(current)$('#dialog').close();toast('筛选方案已保存在本机。');
  }finally{submitting=false;controls.forEach(el=>el.disabled=false);}
 });
 $('#preset-name').focus();
}
function applyCrossPreset(){
 const p=crossPresets.find(p=>p.id===$('#cross-preset').value);if(!p)return;
 const f=p.filters,resolved=resolvePresetSites(f,data?.sites||[]);
 crossSites=resolved.selected;crossSelected.clear();activePlan=null;crossStationSort=f.site_sort?.length?f.site_sort:[{field:'profile',dir:'asc'}];$('#cross-site-group').value=f.site_group||'all';if(!$('#cross-site-group').value)$('#cross-site-group').value='all';
 crossColumnFilters=structuredClone(f.resource_filters||{});crossSiteColumnFilters=structuredClone(f.site_filters||{});
 $('#cross-task-search').value=f.resource_query||'';$('#cross-site-search').value=f.site_query||'';$('#cross-kind').value=normalizeResourceKind(f.kind);$('#cross-only-selected').checked=false;
 renderCrossSeed();
 presetSortPending=f.resource_sort||[];applyPresetSort();
 toast(`已载入“${p.name}”，待删勾选已清空。${f.kind&&f.kind!==normalizeResourceKind(f.kind)?'旧共享类型已合并为'+(normalizeResourceKind(f.kind)==='reuse'?'复用做种':'全部资源')+'。':''}${resolved.missing.length?` ${resolved.missing.length} 个旧站点当前不存在，已跳过。`:''}`);
}
function applyPresetSort(){
 if(!crossTableReady||!presetSortPending)return;
 const fields=new Set(crossTable.getColumns().map(c=>c.getField())),sorts=presetSortPending;presetSortPending=null;
 crossTable.setSort(sorts.filter(s=>fields.has(s.field)).map(s=>({column:s.field,dir:s.dir})));
}
function maybeApplyDefaultPreset(){
 if(!defaultPresetPending||!crossTableReady||busy||page!=='crossseed'||!data?.files_complete)return;
 const pending=defaultPresetPending;defaultPresetPending=null;
 if(pending.revision!==crossInteractionRevision||crossSelected.size||selected.size||orphans.size||activePlan)return;
 $('#cross-preset').value=pending.id;applyCrossPreset();
}
function bindCrossTools(){
 for(const event of ['input','change','click'])on('#page-crossseed',event,()=>{crossInteractionRevision++;});
 on('#cross-preset','change',()=>{updatePresetButtons();applyCrossPreset();});
 on('#cross-preset-save','click',()=>openSavePreset());
 on('#cross-preset-manage','click',()=>{const p=crossPresets.find(p=>p.id===$('#cross-preset').value);if(!p)return;modal('管理筛选方案',`<p><strong>${esc(p.name)}</strong></p><p class="muted">默认方案在打开资源页时载入；不覆盖已开始的选择，不保存待删勾选和保护确认。</p><div class="actions"><button id="cross-preset-update" class="button primary">用当前筛选更新</button><button id="cross-preset-default" class="text-button">${p.id===defaultPresetId?'取消默认':'设为默认'}</button><button id="cross-preset-delete" class="text-button">删除方案</button></div>`);on('#cross-preset-default','click',()=>{const next=defaultPresetId===p.id?'':p.id;try{localStorage.setItem('seedharbor.default-preset',next);}catch{throw Error('浏览器禁止本地存储，无法记住默认方案');}defaultPresetId=next;renderPresetOptions(p.id);$('#dialog').close();toast(next?'已设为此设备的默认筛选方案。':'已取消默认筛选方案。');});on('#cross-preset-update','click',()=>openSavePreset(true));on('#cross-preset-delete','click',deleteCrossPreset);});
 function deleteCrossPreset(){
  const p=crossPresets.find(p=>p.id===$('#cross-preset').value);if(!p)return;
  modal('删除筛选方案',`<p>删除“${esc(p.name)}”？当前筛选保持不变。</p><button id="preset-delete-confirm" class="button primary">删除方案</button>`);
  const revision=dialogRevision,button=$('#preset-delete-confirm');let pending=false;
  on('#preset-delete-confirm','click',async()=>{
   if(pending)return;pending=true;button.disabled=true;
   try{await api('filter-presets/'+p.id,undefined,'DELETE');crossPresets=crossPresets.filter(v=>v.id!==p.id);renderPresetOptions($('#cross-preset').value===p.id?'':$('#cross-preset').value);if(dialogRevision===revision)$('#dialog').close();}
   finally{pending=false;button.disabled=false;}
  });
 }
 on('#cross-coverage-open','click',()=>{$('#cross-coverage-panel').showModal();renderCoverage();});on('#coverage-close','click',()=>$('#cross-coverage-panel').close());on('#coverage-follow','change',renderCoverage);on('#coverage-search','input',renderCoverage);
 on('#coverage-options','change',e=>{const id=e.target.dataset.coverageSite;if(!id)return;$('#coverage-follow').checked=false;e.target.checked?coverageSites.add(id):coverageSites.delete(id);renderCoverage();});
 on('#coverage-clear','click',()=>{$('#coverage-follow').checked=false;coverageSites.clear();renderCoverage();});
 on('#coverage-use','click',()=>{crossSites=new Set(coverageSites);$('#coverage-follow').checked=true;crossSelectionChanged();$('#cross-coverage-panel').close();toast('已将对比站点设为保留，资源列表已更新。');});
 on('#cross-coverage-panel','click',e=>{const b=e.target.closest('[data-coverage-sort]');if(!b)return;const field=b.dataset.coverageSort;coverageSort={field,dir:coverageSort.field===field?-coverageSort.dir:-1};renderCoverage();});
}
