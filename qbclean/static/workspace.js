'use strict';
let stationProfiles={groups:[],profiles:{},sources:{}},connectionHealth=null,connectionCheckPending=false,connectionTimer;
function resourceStorageSummary(resources,scanned,complete){
 return {count:resources.length,allocated:scanned&&complete&&resources.every(g=>g.allocated!=null)?resources.reduce((sum,g)=>sum+g.allocated,0):null};
}
function stationProfile(site){return stationProfiles.profiles[site.id]||{group:'other',label:'待核实',manual:false,note:'尚无足够公开依据，可手动指定分级。',sources:[]};}
function profileRank(p){return p?.rank??({head:0,potential:1,new:2,general:3,specialty:4,education:5,overseas:6,other:7}[p?.group]??7);}
function profileTone(p){return p.color||p.group;}
function compareStations(a,b,sort='profile'){
 if(sort==='profile'){const rank=profileRank(stationProfile(a))-profileRank(stationProfile(b));if(rank)return rank;}
 const value=s=>sort==='profile'||sort==='allocated'?measuredStorage(s):sort==='exclusive'?s.storage?.exclusive:s[sort];
 const av=value(a),bv=value(b);if(av==null&&bv!=null)return 1;if(bv==null&&av!=null)return -1;
 return (bv||0)-(av||0)||(b.count||0)-(a.count||0)||a.name.localeCompare(b.name,'zh-CN');
}
function stationTasks(id,tasks){return (tasks||[]).filter(t=>t.sites.includes(id)).sort((a,b)=>(b.uploaded||0)-(a.uploaded||0));}
function profileBadge(site,interactive=false){const p=stationProfile(site);return interactive?`<button type="button" class="site-tier tier-${esc(profileTone(p))}" data-site-profile="${esc(site.id)}" title="${esc(p.note)} · 点击修改分级">${esc(p.label)}${p.manual?' · 我的':''} · 修改 ↗</button>`:`<span class="site-tier tier-${esc(profileTone(p))}" title="${esc(p.note)}">${esc(p.label)}</span>`;}
function occupancyText(value){return value==null?'未统计':bytes(value);}
function measuredStorage(row){const amount=row.storage?row.storage.allocated:row.allocated;return amount===0&&row.storage_coverage?.unmeasured>0?null:amount??null;}
function storageNote(row){const c=row.storage_coverage;if(!c?.unmeasured)return '占用已去重';if(c.covered)return '部分目录未统计';return c.reasons?.includes('details')?'文件明细待补充':'目录未统计';}
function visibleStorageSite(site){return site.count>0;}
function capacityClass(){return 'capacity-value';}
function downloaderName(task){return task.downloader||(task.hash?.startsWith('tr:')?'Transmission':'qBittorrent');}
function resourceStationChips(ids){return `<div class="station-scroll" tabindex="0" title="${esc(ids.map(siteName).join(' · '))}；所有站名均已列出，可左右滚动"><div class="station-chip-track">${ids.map(id=>`<span class="resource-station">${esc(siteName(id))}</span>`).join('')}</div></div>`;}
function isServiceAdded(name){
 const form=$('#connection-form');
 const field=name==='nas'?'ssh_enabled':name+'_enabled';
 if(form?.elements?.[field])return Boolean(form.elements[field].checked);
 return Boolean(connectionConfig?.[field]);
}
function renderSshFingerprint(){
 const form=$('#connection-form');if(!form)return;
 const fp=(form.elements.ssh_fingerprint?.value||connectionConfig?.ssh_fingerprint||'').trim();
 const text=$('#ssh-fingerprint-text'),reset=$('#reset-ssh-fingerprint');
 if(text)text.textContent=fp?'已信任主机指纹：'+fp:'首次连接时自动记录主机指纹';
 if(reset)reset.classList.toggle('hidden',!fp);
}
function serviceDisplayName(key){
 const form=$('#connection-form');
 const field=key==='nas'?'ssh_name':key+'_name';
 const def=key==='qb'?'qBittorrent':key==='transmission'?'Transmission':'NAS';
 const v=(form?.elements?.[field]?.value||connectionConfig?.[field]||'').trim();
 return v||def;
}
function configuredDownloaders(){
 const list=[];
 if(isServiceAdded('qb')){
  list.push({key:'qb',kind:'qb',icon:'dl-qb',label:serviceDisplayName('qb'),url:typeof downloaderWebUiUrl==='function'?downloaderWebUiUrl('qb'):''});
 }
 if(isServiceAdded('transmission')){
  list.push({key:'transmission',kind:'transmission',icon:'dl-tr',label:serviceDisplayName('transmission'),url:typeof downloaderWebUiUrl==='function'?downloaderWebUiUrl('transmission'):''});
 }
 const extras=(typeof extraDlDraft!=='undefined'&&Array.isArray(extraDlDraft)&&extraDlDraft.length)?extraDlDraft:(connectionConfig?.extra_downloaders||[]);
 for(const d of extras){
  if(!d||!d.enabled||!String(d.url||'').trim())continue;
  const kind=d.kind==='transmission'?'transmission':'qb';
  const def=kind==='transmission'?'Transmission':'qBittorrent';
  list.push({key:d.id,kind,icon:kind==='transmission'?'dl-tr':'dl-qb',label:String(d.name||'').trim()||`${def} · ${d.id}`,url:String(d.url||'').trim()});
 }
 return list;
}
function syncConnectionCardTitles(){
 for(const key of ['qb','transmission','nas']){
  const h2=$('#settings-'+key+'-title');
  if(h2)h2.textContent=serviceDisplayName(key);
 }
}
function renderConnectionOptions(){
 const form=$('#connection-form');if(!form)return;
 let any=false;
 for(const [key,field]of [['qb','qb_enabled'],['transmission','transmission_enabled'],['nas','ssh_enabled']]){
  const enabled=Boolean(form.elements[field]?.checked);
  any||=enabled;
  const card=document.querySelector(`[data-connection-card="${key}"]`);
  if(card){card.classList.toggle('hidden',!enabled);card.classList.toggle('connection-disabled',!enabled);}
  const add=document.querySelector(`[data-add-connection="${key}"]`);
  if(add)add.classList.toggle('hidden',enabled);
  if(key!=='nas'&&form.elements[key+'_url'])form.elements[key+'_url'].required=enabled;
  if(key==='nas'){
   if(form.elements.ssh_host)form.elements.ssh_host.required=enabled;
   if(form.elements.ssh_port)form.elements.ssh_port.required=enabled;
   if(form.elements.ssh_username)form.elements.ssh_username.required=enabled;
  }
 }
 $('#connection-empty')?.classList.toggle('hidden',any);
 syncConnectionCardTitles();
 renderSshFingerprint();
 renderConnectionHealth();
}

function updateStationProfileFilters(){
 for(const id of ['cross-site-group','site-group']){const el=$('#'+id),value=el.value;el.innerHTML='<option value="all">全部分级</option>'+stationProfiles.groups.map(g=>`<option value="${esc(g.id)}">${esc(g.label)}</option>`).join('');el.value=[...el.options].some(o=>o.value===value)?value:'all';}
 const customOrder=stationProfiles.groups.some(g=>g.custom)||stationProfiles.groups[0]?.id!=='head';
 for(const selector of ['#site-sort option[value="profile"]','#cross-site-sort option[value="profile:asc"]']){const el=$(selector);if(el)el.textContent=customOrder?'按我的分级顺序':'十二大 / 潜力优先';}
}
async function loadStationProfiles(){const request=latestRequest('profiles'),next=await api('site-profiles');if(!request.current())return false;const changed=JSON.stringify(next)!==JSON.stringify(stationProfiles);stationProfiles=next;if(changed)updateStationProfileFilters();return changed;}
function applyStationProfiles(value){latestRequest('profiles');stationProfiles=value;updateStationProfileFilters();renderSites();renderCrossSeed();}
function openSiteProfile(id){
 const site=data?.sites.find(s=>s.id===id);if(!site)return;const p=stationProfile(site),ref=stationProfiles.references?.[id]||p;
 const sources=ref.sources.map(k=>stationProfiles.sources[k]).filter(Boolean);
 modal('站点分级 · '+site.name,`<p class="muted">你的选择优先于参考分级，并用于两处站点列表的筛选与排序。</p><div class="profile-evidence"><strong>参考：${esc(ref.label)}</strong><p>${esc(ref.note)}</p><small>资料核对：${esc(ref.checked_at||'未收录')}</small>${sources.map(s=>`<p><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.name)} ↗</a></p>`).join('')}</div><form id="profile-form"><label>我的分级<select id="profile-group"><option value="auto">自动参考 · ${esc(ref.label)}</option>${stationProfiles.groups.map(g=>`<option value="${esc(g.id)}" ${p.manual&&p.group===g.id?'selected':''}>${esc(g.label)}</option>`).join('')}</select></label><label>备注<input id="profile-note" maxlength="500" value="${esc(p.manual?p.note:'')}" placeholder="例如：我的主力站"></label><p id="profile-error" class="form-error" role="alert"></p><div class="actions"><button class="button primary" type="submit">保存分级</button><button type="button" class="text-button" data-profile-groups="${esc(id)}">新建分级 / 调整排序 ↗</button></div></form>`, 'profile-dialog');
 const save=dialogAction('#profile-form',async session=>{try{const value=await api('site-profiles',{site_id:id,group:$('#profile-group').value,note:$('#profile-note').value});applyStationProfiles(value);session.close();toast('分级已保存');}catch(error){if(session.current())$('#profile-error').textContent=error.message;else toast('分级保存未完成：'+error.message);}},'profiles');
 on('#profile-form','submit',e=>{e.preventDefault();return save();});
}
function openProfileGuide(){modal('站点分级依据',`<p>${esc(stationProfiles.description||'正在读取资料')}</p><div class="profile-guide">${stationProfiles.groups.map(g=>`<span class="site-tier tier-${esc(g.color||g.id)}">${esc(g.label)}</span>`).join('')}</div><p class="muted">头部、潜力在默认排序中优先；手动指定后以你的分级为准。常规站已核对资源定位；待核实表示尚无充分依据。具体来源见站点详情中的“修改分级”。</p>${Object.entries(stationProfiles.sources).filter(([k])=>!k.startsWith('ptd-')).map(([,s])=>`<p><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.name)} ↗</a></p>`).join('')}<button type="button" class="button" data-profile-groups="">管理我的分级与排序</button>`);}
const profileColors=[['gold','钛金'],['green','松绿'],['blue','雾蓝'],['purple','淡紫'],['rose','玫瑰'],['cyan','青色'],['slate','银灰']];
function moveProfileGroup(groups,index,step){const target=index+step;if(target<0||target>=groups.length)return groups;const result=[...groups];[result[index],result[target]]=[result[target],result[index]];return result;}
function profileGroupRows(groups,used=[]){return groups.map((g,i)=>`<div class="profile-group-row" data-group-id="${esc(g.id)}"><span class="profile-rank">${i+1}</span><input data-group-label maxlength="20" aria-label="分级名称 ${i+1}" value="${esc(g.label)}" ${g.custom?'':'readonly'}><select data-group-color class="tier-${esc(g.color)}" aria-label="分级颜色 ${i+1}" ${g.custom?'':'disabled'}>${profileColors.map(([k,v])=>`<option value="${k}" ${g.color===k?'selected':''}>${v}</option>`).join('')}</select><span class="profile-group-move"><button type="button" data-group-move="-1" aria-label="上移 ${esc(g.label)}" ${i===0?'disabled':''}>↑</button><button type="button" data-group-move="1" aria-label="下移 ${esc(g.label)}" ${i===groups.length-1?'disabled':''}>↓</button><button type="button" data-group-remove aria-label="删除分级 ${esc(g.label)}" title="${used.includes(g.id)?'仍有站点使用，请先修改站点分级':g.custom?'删除此分级':'内置分级不可删除'}" ${!g.custom||used.includes(g.id)?'disabled':''}>×</button></span></div>`).join('');}
function openProfileGroups(returnSite=''){
 let draft=stationProfiles.groups.map(g=>({...g}));
 modal('我的分级与排序',`<p class="muted">靠上的分级优先展示。可新建自己的级别，并为站点指定；内置分级可调整顺序。</p><form id="profile-groups-form"><div id="profile-groups-list"></div><button type="button" id="profile-group-add" class="text-button">＋ 新建分级</button><p id="profile-groups-error" class="form-error" role="alert"></p><div class="actions"><button type="submit" class="button primary">保存分级与排序</button>${returnSite?'<button type="button" id="profile-groups-back" class="text-button">返回站点分级</button>':''}</div></form>`, 'profile-groups-dialog');
 const readDraft=()=>{for(const row of $$('#profile-groups-list [data-group-id]')){const g=draft.find(g=>g.id===row.dataset.groupId);if(g.custom){g.label=row.querySelector('[data-group-label]').value.trim();g.color=row.querySelector('[data-group-color]').value;}}};
 const render=()=>{$('#profile-groups-list').innerHTML=profileGroupRows(draft,stationProfiles.used_groups||[]);};render();
 on('#profile-groups-list','click',e=>{const b=e.target.closest('button');if(!b||b.disabled)return;readDraft();const index=draft.findIndex(g=>g.id===b.closest('[data-group-id]').dataset.groupId);if(b.hasAttribute('data-group-remove'))draft.splice(index,1);else draft=moveProfileGroup(draft,index,Number(b.dataset.groupMove));render();});
 on('#profile-groups-list','change',e=>{if(e.target.matches('[data-group-color]'))e.target.className='tier-'+e.target.value;});
 on('#profile-groups-list','input',e=>{if(!e.target.matches('[data-group-label]'))return;const row=e.target.closest('[data-group-id]'),name=e.target.value.trim()||'新分级';row.querySelector('[data-group-move="-1"]').setAttribute('aria-label','上移 '+name);row.querySelector('[data-group-move="1"]').setAttribute('aria-label','下移 '+name);row.querySelector('[data-group-remove]').setAttribute('aria-label','删除分级 '+name);});
 on('#profile-group-add','click',()=>{readDraft();if(draft.filter(g=>g.custom).length>=20){toast('最多创建 20 个自定义分级');return;}draft.unshift({id:'custom:'+crypto.randomUUID().replaceAll('-','').slice(0,16),label:'',color:'gold',custom:true});render();$('#profile-groups-list input').focus();});
 if(returnSite)on('#profile-groups-back','click',()=>openSiteProfile(returnSite));
 const save=dialogAction('#profile-groups-form',async session=>{readDraft();try{applyStationProfiles(await api('profile-groups',{groups:draft.map(({id,label,color})=>({id,label,color}))}));if(session.current()){if(returnSite)openSiteProfile(returnSite);else session.close();}toast('分级与排序已保存');}catch(error){if(session.current())$('#profile-groups-error').textContent=error.message;else toast('分级保存未完成：'+error.message);}},'profiles');
 on('#profile-groups-form','submit',e=>{e.preventDefault();return save();});
}
function connectionDisplay(value,now=Date.now()/1000){
 const v=value||{},stale=v.status==='online'&&v.checked_at&&now-v.checked_at>150;
 return {state:stale?'stale':v.status||'unknown',label:stale?'待检查':({online:'已连接',offline:'连接失败',unconfigured:'未配置',disabled:'未启用',unknown:'未检查'})[v.status]||'未检查'};
}
function renderConnectionHealth(){
 let any=false;
 for(const name of ['qb','transmission','nas']){
  const added=isServiceAdded(name);any||=added;
  const v=connectionHealth?.[name],d=connectionDisplay(v),time=v?.checked_at?new Date(v.checked_at*1000).toLocaleTimeString('zh-CN',{hour12:false}):'—';
  if(connectionCheckPending&&!['disabled','unconfigured'].includes(d.state)){d.state='checking';d.label='检查中';}
  const displayName=serviceDisplayName(name);
  const html=`<strong>${esc(displayName)}</strong><span>${d.label}</span>`;
  const details=[`${displayName} · ${d.label}`,v?.detail];
  if(v?.checked_at&&v.status!=='disabled')details.push('检查于 '+new Date(v.checked_at*1000).toLocaleString('zh-CN')+(v.latency_ms!=null?' · 耗时 '+number(v.latency_ms)+' ms':''));
  if(v?.last_success&&d.state!=='online')details.push('最近连通 '+new Date(v.last_success*1000).toLocaleString('zh-CN'));
  details.push('连接状态不代表缓存已同步；点击重新检查');
  const el=$('#health-'+name);
  if(el){el.classList.toggle('hidden',!added);el.innerHTML=html;el.title=details.filter(Boolean).join('\n');el.dataset.state=d.state;el.disabled=connectionCheckPending||busy;}
  const status=$('#settings-'+name+'-status');if(status){status.textContent=d.label+(v?.checked_at&&v.status!=='disabled'?' · '+time:'');status.className='settings-status '+d.state;}
 }
 $('#health-empty')?.classList.toggle('hidden',any);
 const cap=$('#connection-capsule-summary');
 if(cap){
  const addedList=['qb','transmission','nas'].filter(isServiceAdded);
  const states=addedList.map(k=>connectionDisplay(connectionHealth?.[k]).state);
  if(!addedList.length){cap.textContent='未添加连接 ▾';cap.dataset.state='unchecked';}
  else if(connectionCheckPending){cap.textContent='检查中… ▾';cap.dataset.state='checking';}
  else if(states.some(s=>s==='offline')){cap.textContent='连接异常 ▾';cap.dataset.state='offline';}
  else if(states.every(s=>s==='online')){cap.textContent=`${addedList.length} 台在线 ▾`;cap.dataset.state='online';}
  else{cap.textContent=`连接状态 (${addedList.length}) ▾`;cap.dataset.state='stale';}
 }
 const hasDownloader=(typeof downloaderWebUiUrl==='function')&&(Boolean(downloaderWebUiUrl('qb'))||Boolean(downloaderWebUiUrl('transmission')));
 const addBtn=$('#add-torrent-button');if(addBtn){addBtn.classList.toggle('hidden',!hasDownloader);addBtn.disabled=busy;}
 for(const key of ['qb','transmission']){
  const link=$('#open-'+key+'-webui');if(!link)continue;
  const href=typeof downloaderWebUiUrl==='function'?downloaderWebUiUrl(key):'';
  link.classList.toggle('hidden',!href);
  if(href)link.href=href;
 }
 const recheck=$('#connection-recheck');if(recheck){recheck.disabled=connectionCheckPending||busy;recheck.textContent=connectionCheckPending?'检查中…':'检查连接';}
 const instWrap=$('#sidebar-instances');
 if(instWrap){
  const downloaders=configuredDownloaders();
  if(!downloaders.length){
   instWrap.innerHTML='<button type="button" class="sidebar-instance-empty" data-go="settings">＋ 添加下载器</button>';
  }else{
   let html='';
   if(downloaders.length>1){
    html+=`<div class="sidebar-instance-row"><button type="button" class="sidebar-instance-btn" data-instance-open="all" title="查看全部下载器实时任务"><span class="instance-mark"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#layers"></use></svg></span><span class="instance-meta"><span class="instance-name">全部下载器</span></span></button></div>`;
   }
   for(const item of downloaders){
    const href=item.url||'';
    const jump=href?`<a class="sidebar-instance-jump" href="${esc(href)}" target="_blank" rel="noopener noreferrer" title="打开 ${esc(item.label)} 原生 WebUI" aria-label="打开 ${esc(item.label)} WebUI">↗</a>`:'';
    html+=`<div class="sidebar-instance-row"><button type="button" class="sidebar-instance-btn" data-instance-open="${esc(item.key)}" title="管理 ${esc(item.label)} 实时任务"><span class="instance-mark"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${esc(item.icon)}"></use></svg></span><span class="instance-meta"><span class="instance-name">${esc(item.label)}</span></span></button>${jump}</div>`;
   }
   instWrap.innerHTML=html;
   if(typeof syncSidebarInstanceActive==='function')syncSidebarInstanceActive();
  }
 }
}
async function checkConnections(force=false,service=''){
 if(connectionCheckPending||busy||(!force&&document.hidden))return;
 if(!service&&!['qb','transmission','nas'].some(isServiceAdded))return;
 connectionCheckPending=true;renderConnectionHealth();
 const request=latestRequest('connection-health');
 const params=new URLSearchParams();
 if(force)params.set('force','true');
 if(service)params.set('service',service);
 const query=params.toString();
 try{
  const next=await api('connection/check'+(query?'?'+query:''),{});
  if(request.current()){
   connectionHealth=next;
   if(next?.ssh_fingerprint&&connectionConfig){
    connectionConfig.ssh_fingerprint=next.ssh_fingerprint;
    if($('#connection-form')?.elements?.ssh_fingerprint)$('#connection-form').elements.ssh_fingerprint.value=next.ssh_fingerprint;
    renderSshFingerprint();
   }
  }
 }catch(e){if(force)toast('连接检查失败：'+e.message);}
 finally{connectionCheckPending=false;renderConnectionHealth();}
 maybeRefreshStorage();
}
function startConnectionHealth(){
 const request=latestRequest('connection-health');
 api('connection/status').then(v=>{
  if(!request.current())return;
  connectionHealth=v;
  renderConnectionHealth();
  const needsLive=['qb','transmission','nas'].some(k=>isServiceAdded(k)&&(!v?.[k]||v[k].status==='unchecked'));
  return checkConnections(needsLive);
 }).catch(()=>checkConnections(true));
 clearInterval(connectionTimer);connectionTimer=setInterval(()=>{renderConnectionHealth();checkConnections();},60000);
 if(!window._shVisHealthBound){
  window._shVisHealthBound=true;
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)checkConnections();});
 }
}
function bindWorkspace(){
 on('#storage-refresh','click',()=>refreshStorage(true));
 for(const key of ['qb','transmission','nas']){
  const el=$('#health-'+key);if(el)on('#health-'+key,'click',()=>checkConnections(true,key));
 }
 for(const key of ['qb','transmission']){
  const field=$(`input[name="${key}_enabled"]`);if(field)on(`input[name="${key}_enabled"]`,'change',renderConnectionOptions);
 }
 if($('#connection-recheck'))on('#connection-recheck','click',()=>checkConnections(true));
 on('#site-group','change',()=>renderSites(false));on('#site-profile-guide','click',openProfileGuide);
 on('#site-cards','click',e=>{const b=e.target.closest('[data-site-detail]');if(b)openSiteDetails(b.dataset.siteDetail);});
 on('body','click',e=>{const manager=e.target.closest('[data-profile-groups]');if(manager){openProfileGroups(manager.dataset.profileGroups);return;}const b=e.target.closest('[data-site-profile]');if(b)openSiteProfile(b.dataset.siteProfile);const tasks=e.target.closest('[data-site-tasks]');if(tasks)openSiteTasks(tasks.dataset.siteTasks);const bonusTasks=e.target.closest('[data-site-bonus-tasks]');if(bonusTasks)openSiteTasks(bonusTasks.dataset.siteBonusTasks,'bonus_eff_desc');const bonusRule=e.target.closest('[data-bonus-rule]');if(bonusRule)openBonusRuleEditor(bonusRule.dataset.bonusRule);const detail=e.target.closest('[data-return-site]');if(detail)openSiteDetails(detail.dataset.returnSite);});
 on('#settings-tabs','click',e=>{const b=e.target.closest('[data-settings-tab]');if(b)showSettingsPane(b.dataset.settingsTab);});
 on('#setup-guide','click',e=>{const b=e.target.closest('[data-setup-action]');if(!b||busy)return;const action=b.dataset.setupAction;if(action==='read')return launch('details');showPage('settings');showSettingsPane(action==='scope'&&connectionConfig?.ssh_enabled&&connectionConfig?.ssh_host&&connectionConfig?.ssh_username?'directories':'connection');});
}
function bindRowSelection(){
 for(const id of ['disk-body'])on('#'+id,'click',e=>{
  const detail=e.target.closest('[data-disk-detail]');
  if(detail){const f=data.disk_files.find(f=>f.path===detail.dataset.diskDetail);if(!f)return;modal('文件详情',`<h2>${esc(f.media?.title||f.path.split('/').pop())}</h2><p class="path-value">${esc(f.path)}${pathCopyButton(f.path)}</p><div class="preview-stats"><div>逻辑大小<strong>${bytes(f.size)}</strong></div><div>文件占用<strong class="${capacityClass(f.allocated)}">${bytes(f.allocated)}</strong></div><div>硬链接数<strong>${number(f.nlink)}</strong></div></div>${f.media?`<p><button class="text-button" data-media="${esc(f.media.key)}">匹配 / 校对中文名 ↗</button></p>`:''}`);return;}
  if(e.target.closest('input,button,a,select,label')||String(window.getSelection()).trim())return;
  const checkbox=e.target.closest('tr')?.querySelector('input[type=checkbox]');if(!checkbox||checkbox.disabled||busy)return;
  checkbox.checked=!checkbox.checked;checkbox.dispatchEvent(new Event('change',{bubbles:true}));
 });
}

let storageInfo={volumes:[],stale:true},storageReading=false,storageGeneration=0,storageRetryAt=0,storageFailures=0,storageMarkup=null;
function storageRefreshDue(now=Date.now()/1000){return !storageReading&&!busy&&now>=storageRetryAt&&(storageInfo.stale||now-(storageInfo.checked_at||0)>300);}
function maybeRefreshStorage(){if(connectionHealth?.nas?.status==='online'&&!document.hidden&&storageRefreshDue())return refreshStorage(false);}
function renderStorageStatus(){
 $('#storage-refresh').disabled=storageReading||busy;
 $('#storage-refresh').textContent=storageReading?'读取中…':'更新容量';
 const note=$('#storage-note');
 note.textContent=(storageReading?'正在读取容量，不扫描文件…':storageInfo.error||storageInfo.message||'同一文件系统的目录合并展示；容量按扫描范围所在卷读取。')+(storageInfo.checked_at?' · 上次成功 '+new Date(storageInfo.checked_at*1000).toLocaleString('zh-CN'):'')+(storageInfo.stale&&storageInfo.checked_at?' · 范围已变化，显示旧数据':'');
 note.classList.toggle('warning-text',Boolean(storageInfo.error||storageInfo.stale&&storageInfo.checked_at));
 $('#storage-volumes').setAttribute('aria-busy',String(storageReading));
}
function renderStorage(){
 renderStorageStatus();const rows=storageInfo.volumes||[];
 let html=rows.map((v,i)=>{
  const free=v.free??v.available,used=Math.max(0,v.total-free),reserved=Math.max(0,free-v.available),percent=v.total?Math.max(0,Math.min(100,used/v.total*100)):0;
  return `<article class="storage-volume" data-volume="${esc(v.dev??v.path)}"><div class="storage-volume-heading"><strong>磁盘 / 卷 ${i+1}</strong><span>${percent.toFixed(1)}% 已用</span></div><code title="${esc(v.path)}">${esc(v.path)}</code><progress max="100" value="${percent}" aria-label="磁盘 ${i+1} 已用比例"></progress><div class="storage-volume-metrics"><span>总容量<b>${bytes(v.total)}</b></span><span>已用<b>${bytes(used)}</b></span><span>可用<b class="storage-available">${bytes(v.available)}</b></span></div>${reserved?`<small>另有 ${bytes(reserved)} 空闲空间当前账号不可用</small>`:''}<details><summary>关联 ${v.directories?.length||0} 个目录</summary>${(v.directories||[]).map(p=>`<div class="path-value">${esc(p)}</div>`).join('')}</details></article>`;
 }).join('')||'<p class="muted">配置 SSH 和扫描目录后可读取各磁盘容量，无需先扫描文件。</p>';
 if(storageInfo.errors?.length)html+=`<div class="storage-errors warning-text">${storageInfo.errors.map(e=>`<p>${esc(e.path)}：${esc(e.reason||'容量未读到')}</p>`).join('')}</div>`;
 if(storageMarkup!==html){const open=new Set([...$('#storage-volumes').querySelectorAll('details[open]')].map(el=>el.closest('.storage-volume').dataset.volume));$('#storage-volumes').innerHTML=html;storageMarkup=html;for(const el of $('#storage-volumes').querySelectorAll('.storage-volume'))if(open.has(el.dataset.volume))el.querySelector('details').open=true;}
}
async function loadStorage(){
 const generation=++storageGeneration;
 try{
  const value=await api('storage');if(generation!==storageGeneration)return;
  const sameScope=JSON.stringify(value.current_scope||value.scope)===JSON.stringify(storageInfo.current_scope||storageInfo.scope);
  if(!sameScope){storageFailures=0;storageRetryAt=0;}
  storageInfo={...value,...(sameScope&&value.checked_at===storageInfo.checked_at&&storageInfo.error?{error:storageInfo.error}:{})};renderStorage();
 }catch(e){if(generation===storageGeneration){storageInfo={...storageInfo,error:'容量缓存未读到：'+e.message};renderStorageStatus();}}
}
async function refreshStorage(manual=false){
 if(storageReading||busy||!manual&&!storageRefreshDue())return;
 const generation=storageGeneration;storageReading=true;renderStorageStatus();
 try{
  const value=await api('storage',{});if(generation!==storageGeneration)return;
  storageInfo=value;storageFailures=0;storageRetryAt=Date.now()/1000+300;
 }catch(e){
  if(generation!==storageGeneration)return;
  storageFailures++;storageRetryAt=Date.now()/1000+Math.min(1800,300*2**(storageFailures-1));
  storageInfo={...storageInfo,error:'容量更新失败：'+e.message+'；可点击“更新容量”重试'};if(manual)toast(storageInfo.error);
 }finally{storageReading=false;renderStorage();}
}

function showSettingsPane(name){
 $$('[data-settings-tab]').forEach(n=>{const active=n.dataset.settingsTab===name;n.classList.toggle('active',active);n.setAttribute('aria-selected',String(active));});
 $$('[data-settings-pane]').forEach(n=>n.classList.toggle('hidden',n.dataset.settingsPane!==name));
}
function setupState(snapshot,connection){
 const configured=['qb','transmission'].some(key=>connection?.[key+'_enabled']&&connection?.[key+'_url']);
 return {visible:!snapshot,configured,host:Boolean(connection?.ssh_host&&connection?.ssh_username)};
}
function renderSetup(){
 const state=setupState(data,connectionConfig);$('#setup-guide').classList.toggle('hidden',!state.visible);$('#overview-dashboard').classList.toggle('hidden',state.visible);
 $('#overview-sync-actions').classList.toggle('hidden',state.visible);
 if(!state.visible)return;
 $('#setup-connect-note').textContent=state.configured?'已填写连接；读取前会验证是否可用。':'选择 qBittorrent 或 Transmission，也可以同时使用。';
 $('#setup-host-note').textContent=state.host?'已填写文件主机；核对路径映射和扫描范围。':'设置 SSH 与文件目录；可以先看任务，稍后补配。';
 $('[data-setup-action=scope]').textContent=state.host?'核对目录范围':'设置文件主机';
 $('#setup-read').disabled=busy||!state.configured;
 $('#setup-read').textContent=busy?'正在读取…':'读取任务明细';
}
