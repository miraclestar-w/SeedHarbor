'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number = n => Number(n || 0).toLocaleString('zh-CN');
const bytes = n => {n=Number(n||0);if(n<1024)return `${number(n)} B`;if(n<1048576)return `${(n/1024).toFixed(1)} KiB`;if(n<1073741824)return `${(n/1048576).toFixed(1)} MiB`;if(n<1099511627776)return `${(n/1073741824).toFixed(2)} GiB`;return `${(n/1099511627776).toFixed(2)} TiB`;};
const names={overview:'总览',sites:'全部站点','site-manager':'站点管理',crossseed:'多站做种',disk:'磁盘空间',client:'下载器管理',transfer:'转种迁移',settings:'目录与连接'};
const groupNames={idle:'长期无传输',cumulative:'累计表现低',large:'大体积低回报',anomaly:'异常',exit:'整站清退'};
let appReady=false,connectionConfig=null,catalogInfo=null;
let token='', data=null, policy=null, page='overview', diskPage=1;
let policySaving=false,savedSitePolicy=null,previewPending=false,previewSession=null,dialogRevision=0,accessMode='local';
let pendingExecution='',pageRevision=0,jobResultView=null,readyResult=null,pollInFlight=null,jobGeneration=0,jobSubmissionPending=false;
let selected=new Set(),orphans=new Set(),activePlan=null,busy=false,toastTimer,pollTimer,lastJobId='';
const PAGE_SIZE=75;
const siteName = id => data?.sites?.find(s=>s.id===id)?.name || data?.site_catalog?.definitions?.find(s=>s.id===id)?.name || id;
function validationMessage(detail){if(typeof detail==='string')return detail;if(Array.isArray(detail))return detail.map(e=>typeof e?.msg==='string'?e.msg:'参数不正确').join('；');return '请求未完成，请检查输入或连接';}
async function api(path,body,method,headers={}){const r=await fetch('/api/'+path,{method:method||(body===undefined?'GET':'POST'),headers:{'X-Local-Token':token,'Content-Type':'application/json',...headers},...(body===undefined?{}:{body:JSON.stringify(body)})});if(r.status===401){location.assign('/login');throw Error('登录已过期，请重新登录');}if(r.status===304)return {unchanged:true};const result=await r.json();if(!r.ok){const error=Error(validationMessage(result.detail));error.status=r.status;throw error;}if(result&&(path==='data'||path.startsWith('data?')))result.etag=r.headers?.get?.('ETag')||'';return result;}
function toast(text){$('#toast').textContent=text;$('#toast').classList.remove('hidden');clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').classList.add('hidden'),5500);}
function notice(text){$('#notice').textContent=text;$('#notice').classList.toggle('hidden',!text);}
function on(selector,event,handler){$(selector).addEventListener(event,e=>{try{Promise.resolve(handler(e)).catch(err=>toast(err.message||String(err)));}catch(err){toast(err.message||String(err));}});}
function showPage(name){if(!names[name])name='overview';const changed=page!==name;if(changed)pageRevision++;page=name;document.body.dataset.page=name;$$('.page').forEach(e=>e.classList.toggle('hidden',e.id!=='page-'+name));$$('.nav').forEach(e=>e.classList.toggle('active',e.dataset.page===(name==='site-manager'?'sites':name)));if(name==='site-manager')loadSiteManager();$('#breadcrumb').textContent='工作台 / '+names[name];if(typeof updateTopbarTitle==='function')updateTopbarTitle(name);if(location.hash!=='#'+name)history.replaceState(null,'','#'+name);renderSelection();if(name==='crossseed')renderCrossSeed();if(name==='disk'&&typeof refreshTree==='function')refreshTree();if(name==='transfer'&&typeof onEnterTransferPage==='function')onEnterTransferPage();if(name==='client'&&typeof onEnterClientPage==='function')onEnterClientPage();if(typeof syncSidebarInstanceActive==='function')syncSidebarInstanceActive();if(changed)window.scrollTo(0,0);}
window.addEventListener('hashchange',()=>showPage(location.hash.slice(1)));
function empty(message,cols=1){return `<tr><td colspan="${cols}"><div class="empty">${message}</div></td></tr>`;}
function modal(title,html,kind=''){ dialogRevision++; const drawer=(typeof isDrawerDialogKind==='function'&&isDrawerDialogKind(kind))?' drawer-mode':''; $('#dialog').className=(kind+drawer).trim();$('#dialog-title').textContent=title;$('#dialog-body').innerHTML=html;if(!$('#dialog').open)$('#dialog').showModal();}
function download(name,obj){const blob=new Blob([JSON.stringify(obj,null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
function renderCache(){
 const c=data?.cache,stamp=t=>t?new Date(t*1000).toLocaleString('zh-CN'):'尚未读取';
 $('#cache-status-toggle').textContent=!data?'未读取数据':c?.needs_refresh?'数据待同步':'本地缓存';$('#cache-status-toggle').classList.toggle('needs-sync',Boolean(c?.needs_refresh));
 $('#cache-summary').textContent=!data?'尚无本地缓存 · 连接后首次读取':c?.needs_refresh?(c.refresh_reason||'缓存待同步 · 同步下载器变化后可继续审核'):`本地缓存 · ${number(data.tasks.length)} 个任务 · ${number(c?.disk_cached||0)} 个磁盘条目`;
 const synced=c?.qb_synced_at||data?.captured_at;
 $('#cache-updated').textContent=synced?'同步 '+new Date(synced*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'';
 $('#cache-status-toggle').title=$('#cache-summary').textContent+'；下载器同步：'+stamp(synced)+'；连接正常不代表列表已同步，点击查看更新详情';
 $('#cache-times').textContent=`下载器概况：${stamp(c?.qb_synced_at)}；文件明细最早核对：${stamp(c?.files_cached?c.files_oldest_at:null)}；tracker 最早核对：${stamp(c?.trackers_cached?c.trackers_oldest_at:null)}；NAS 核对：${stamp(c?.disk_scanned_at)}${c?.disk_scope_updated_at?'；新增范围补充：'+stamp(c.disk_scope_updated_at):''}。`;
 const q=c?.sync_stats||{},d=c?.disk_stats||{};
 $('#cache-changes').textContent=`任务明细 ${number(c?.files_cached)} / ${number(data?.tasks.length)}；最近同步：新增 ${number(q.added)}、移除 ${number(q.removed)}，复用 ${number(q.files_reused)} 个文件清单、补读 ${number(q.files_fetched)} 个，tracker 补读 ${number(q.trackers_fetched)} 个。NAS：复用 ${number(d.reused)}、更新 ${number(d.updated)}、移除 ${number(d.removed)}。`;
 for(const id of ['cache-sync','cache-disk','force-qb','force-disk'])$('#'+id).disabled=busy||((id==='cache-disk'||id==='force-disk')&&!data?.files_complete);
 $('#details-button').textContent=data?.files_complete?'更新任务明细':'读取任务明细';
 $('#refresh-button').textContent=data?.files_complete?'↻ 同步数据':'↻ 同步并扫描明细';
 $('#disk-button').textContent=data?.disk_scanned?'核对 NAS 变化':'通过 SSH 扫描磁盘';
}
function anniversaryInfo(profile,now=new Date()){
 const mmdd=String(profile?.anniversary||'').trim();
 if(!safeHomepageUrl(profile?.anniversary_source)||!/^\d{2}-\d{2}$/.test(mmdd)||!Number.isFinite(now.getTime()))return null;
 const [month,day]=mmdd.split('-').map(Number);
 const valid=new Date(Date.UTC(2000,month-1,day));
 if(valid.getUTCMonth()!==month-1||valid.getUTCDate()!==day)return null;
 // Compare local calendar dates in UTC so DST cannot change the day count.
 const today=Date.UTC(now.getFullYear(),now.getMonth(),now.getDate());
 let target;
 for(let year=now.getFullYear();year<=now.getFullYear()+8;year++){
  const candidate=new Date(Date.UTC(year,month-1,day));
  if(candidate.getUTCMonth()===month-1&&candidate>=today){target=candidate;break;}
 }
 if(!target)return null;
 const days=(target-today)/86400000,founded=profile?.founded;
 const years=Number.isInteger(founded)&&founded>=1900&&founded<=now.getFullYear()?target.getUTCFullYear()-founded:0;
 return {mmdd,days,years,soon:days<=30,label:days===0?'今天站庆':`${days} 天后站庆`};
}
function safeHomepageUrl(raw){
 if(typeof raw!=='string')return '';
 const url=raw.trim();
 if(!/^https?:\/\//i.test(url)||/^https?:\/\/[^/?#]*@/i.test(url)||/[\s\x00-\x1f\x7f\\"'<>]/.test(url))return '';
 try{const parsed=new URL(url);return parsed.hostname&&!parsed.username&&!parsed.password&&!parsed.search&&!parsed.hash?url:'';}catch{return '';}
}
function anniversaryLabel(info){return info.label+(info.years?` · ${info.years} 周年`:'');}
function renderOverview(){renderSetup();const s=data?.summary,storage=resourceStorageSummary(data?.cross_seed?.resources||[],data?.disk_scanned,data?.files_complete);$('#stats').innerHTML=[['种子任务',s?number(s.tasks):'—','已启用下载器全部任务','files'],['已识别 PT 站点',s?number(data.site_catalog.recognized_sites):'—',s?`${data.site_catalog.total_hosts} 个域名 · ${data.site_catalog.unmatched_hosts.length} 个待确认`:'按 Tracker 自动归并','grid-2x2'],['Tracker 地址',s?number(s.trackers):'—','按完整地址去重，隐藏密钥','radio'],['已扫描做种占用',storage.allocated==null?'待扫描':bytes(storage.allocated),storage.allocated==null?'扫描后显示去重物理占用':`${number(storage.count)} 份资源 · 当前扫描范围`,'hard-drive']].map(([label,value,note,icon])=>`<div class="stat"><div class="stat-label">${label}<svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${icon}"></use></svg></div><div class="stat-value">${value}</div><div class="stat-note">${note}</div></div>`).join('');$('#snapshot-time').textContent=data?`快照 ${new Date(data.captured_at*1000).toLocaleString('zh-CN')} · 所有操作先预览`:'连接下载器，先看清每一份占用。';$('#connection-status').textContent=data?`${(data.downloaders||[]).map(d=>d.id==='transmission'?'TR':'qB').join(' + ')} · ${number(s.tasks)} 个任务`:'等待读取下载器';$('#connection-status').title=data?.version||'';
const annivBox=$('#upcoming-anniversaries');
if(annivBox){
 const upcoming=(data?.sites||[]).filter(visibleStorageSite).map(site=>({site,info:anniversaryInfo(stationProfile(site))})).filter(x=>x.info?.soon).sort((a,b)=>a.info.days-b.info.days);
 annivBox.classList.toggle('hidden',!upcoming.length);
 annivBox.innerHTML=upcoming.length?`<span class="anniv-title qui-ico-btn"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#cake"></use></svg><span>近期站庆</span></span><div class="anniv-list">${upcoming.map(({site,info})=>`<button type="button" class="anniv-chip" data-site-detail="${esc(site.id)}">${siteIcon(site)}<strong>${esc(site.name)}</strong><span>${anniversaryLabel(info)}</span></button>`).join('')}</div>`:'';
}
const sites=(data?.sites||[]).filter(visibleStorageSite).sort((a,b)=>siteAmount(b)-siteAmount(a)).slice(0,6);$('#site-chart').innerHTML=sites.length?sites.map(s=>`<button class="overview-site" data-open-site="${esc(s.id)}"><div>${siteIcon(s)}<span>${esc(s.name)}</span></div><strong class="${capacityClass(siteAmount(s))}">${siteAmount(s)==null&&s.storage_coverage?.unmeasured?'未统计':occupancyText(siteAmount(s))}</strong><small>${number(s.count)} 个任务 · ${number(s.tracker_count)} 个地址</small></button>`).join(''):'<div class="empty">刷新统计后显示站点占用。</div>';$('#readiness').textContent=!data?'待连接下载器':!data.files_complete?'已读取统计。下一步：点击右上角「同步并扫描明细」，建立文件引用关系。':!data.disk_scanned?'任务明细已完整，可开始清理或核对磁盘占用。':'';$('#readiness').classList.toggle('hidden',Boolean(data?.files_complete&&data?.disk_scanned));if(typeof renderOverviewRedesign==='function')renderOverviewRedesign();}
function openMapping(id){
 const site=data.sites.find(s=>s.id===id);
 const methods={exact:'配置域名精确匹配',parent:'已登记父域名匹配',manual:'手动指定',unknown:'配置未收录',ambiguous:'配置存在多个归属'};
 const suggestions=(site.suggestions||[]).filter(s=>s.overlap>0);
 const options=[...(data.site_catalog.definitions||[]),...(data.sites||[]).filter(s=>s.id.startsWith('alias:'))].sort((a,b)=>a.name.localeCompare(b.name,'zh-CN'));
 modal('Tracker 映射 · '+site.name,`<div class="info-box">确认后保存到本机，以后相同域名自动匹配。下方 下载器标签和分类是归属线索；跨站辅种可能带有其他站标签，请核对后确认。</div><div class="table-scroll"><table><thead><tr><th>Tracker 域名</th><th>匹配依据</th><th>配置中的域名</th></tr></thead><tbody>${site.matches.map(m=>`<tr><td>${esc(m.host)}</td><td>${methods[m.match]}</td><td>${esc(m.matched_host||'—')}</td></tr>`).join('')}</tbody></table></div>
 <h3>下载器站点标注</h3><div id="mapping-label-evidence"></div>
 ${suggestions.length?`<p class="muted">相同任务还关联：${suggestions.map(s=>`${esc(s.name)}（${number(s.overlap)} 个任务重叠）`).join('；')}。这不代表一定是同站。</p>`:''}
 <form id="mapping-form"><div class="form-grid"><label class="wide">搜索目标站点<input id="mapping-target-search" type="search" placeholder="输入站名、中文别名，例如 麒麟、馒头、AGSV"></label><label>要映射的域名<select name="host">${site.hosts.map(h=>`<option value="${esc(h)}">${esc(h)}</option>`).join('')}</select></label><label>归并到 PT-depiler 站点<select name="target"><option value="">请选择站点</option>${options.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}${s.aka?.length?' · '+esc(s.aka.join(' / ')):''}</option>`).join('')}</select></label><label class="wide">或指定自定义站名<input name="custom" placeholder="填写后优先使用此名称"><small>归并时保留条件优先，并采用较严格的筛选阈值。保存后重新勾选待清理资源。</small></label></div><div class="actions"><button type="submit" class="button primary">确认并记住</button><button type="button" id="reset-mapping" class="button secondary">恢复自动匹配</button><span id="mapping-status" class="muted" role="status"></span></div></form>`);
 const form=$('#mapping-form'),session=dialogSession();
 function renderEvidence(){
  const evidence=(site.label_evidence||[]).filter(x=>x.host===form.elements.host.value);
  $('#mapping-label-evidence').innerHTML=evidence.length?evidence.map((x,i)=>`<div class="label-evidence"><div><strong>${esc(x.raw)}</strong><small>${x.source==='tag'?'标签':'分类'} · ${x.count} / ${x.total} 个关联任务${x.candidates.length>1?' · 存在多个同名站点':''}</small></div><div>${x.candidates.length?x.candidates.map(c=>`<button type="button" class="button small" data-label-choice="${i}" data-label-target="${esc(c.id)}">选用 ${esc(c.name)}</button>`).join(''):`<button type="button" class="button small" data-label-choice="${i}">使用此站名</button>`}</div></div>`).join(''):'<p class="muted">这个域名暂时没有站点标签线索，可从站点库手动选择。</p>';
  $$('[data-label-choice]').forEach(b=>b.addEventListener('click',()=>{const item=evidence[Number(b.dataset.labelChoice)];$('#mapping-target-search').value='';form.elements.target.innerHTML='<option value="">请选择站点</option>'+options.map(o=>`<option value="${esc(o.id)}">${esc(o.name)}</option>`).join('');form.elements.target.value=b.dataset.labelTarget||'';form.elements.custom.value=b.dataset.labelTarget?'':item.label;}));
 }
 function loadCurrentMapping(){const saved=policy.aliases[form.elements.host.value]||'';const canonical=options.find(s=>s.id===saved||s.name===saved);form.elements.target.value=canonical?.id||'';form.elements.custom.value=canonical?'':saved.replace(/^alias:/,'');renderEvidence();}
 loadCurrentMapping();on('#mapping-form select[name=host]','change',loadCurrentMapping);
 on('#mapping-target-search','input',e=>{const q=e.target.value.trim().toLowerCase(),select=form.elements.target,current=select.value;select.innerHTML='<option value="">请选择站点</option>'+options.filter(s=>[s.name,...(s.aka||[]),s.id].some(x=>x.toLowerCase().includes(q))).map(s=>`<option value="${esc(s.id)}">${esc(s.name)}${s.aka?.length?' · '+esc(s.aka.join(' / ')):''}</option>`).join('');if([...select.options].some(o=>o.value===current))select.value=current;});
 async function persist(reset=false){
  if(policySaving||busy)return;
  const target=form.elements.custom.value.trim()||form.elements.target.value;
  if(!reset&&!target)throw Error('请选择站点或填写自定义站名');
  collectSiteModes();const draft=structuredClone(policy),host=form.elements.host.value;
  if(reset)delete draft.aliases[host];else draft.aliases[host]=target;
  const controls=[...form.elements];controls.forEach(el=>el.disabled=true);$('#mapping-status').textContent='正在保存并更新站点统计…';
  try{await savePolicy(draft);session.close();toast(reset?'已恢复自动匹配。':'已记住站点归属，后续相同 tracker 域名自动匹配。');}
  finally{controls.forEach(el=>el.disabled=false);if(session.current())$('#mapping-status').textContent='';}
 }
 on('#mapping-form','submit',e=>{e.preventDefault();return persist();});on('#reset-mapping','click',()=>persist(true));
}
function renderQbMetadata(){
 const meta=data?.qb_metadata;
 $('#qb-metadata-summary').textContent=meta?`下载器标注 · ${meta.tags.length} 个标签 · ${meta.categories.length} 个分类 · ${number(meta.purpose_tasks)} 个任务带用途标注`:'同步下载器的显示名称、站点标签和用途';
 $('#qb-metadata-time').textContent=meta?.synced_at?'上次同步 '+new Date(meta.synced_at*1000).toLocaleString('zh-CN'):'';
 const query=$('#label-search').value.trim().toLowerCase();
 const labelGroups=[['站点标注',(meta?.tags||[]).filter(t=>t.kind==='site'),'tag'],['用途与状态',(meta?.tags||[]).filter(t=>t.kind==='purpose'),'tag'],['其他标签',(meta?.tags||[]).filter(t=>t.kind==='other'),'tag'],['分类',meta?.categories||[],'category']];
 $('#qb-label-list').innerHTML=labelGroups.map(([title,items,type])=>{const rows=items.filter(t=>t.count>0&&(!query||t.name.toLowerCase().includes(query))).sort((a,b)=>b.count-a.count);return rows.length?`<div class="qb-label-group"><strong>${title}</strong><div class="qb-chips">${rows.map(t=>`<button type="button" class="tag label-filter-chip" data-label-type="${type}" data-label-value="${esc(t.name)}" title="查看带有此${type==='tag'?'标签':'分类'}的任务">${esc(t.name)} <b>${number(t.count)}</b></button>`).join('')}</div></div>`:'';}).join('')||'<p class="muted">没有匹配的在用标签或分类。</p>';
 for(const [id,values,label]of [['#cross-tag-filter',meta?.tags||[],'全部标签'],['#cross-category-filter',meta?.categories||[],'全部分类']]){const el=$(id),v=el.value;el.innerHTML=`<option value="">${label}</option>`+values.map(x=>`<option value="${esc(x.name)}">${esc(x.name)} (${x.count})</option>`).join('');el.value=v;}
}
let siteView='all';
const siteIcon=s=>`<span class="site-icon ${s.icon?'':'monogram'}">${s.icon?`<img src="${esc(s.icon)}" alt="${esc(s.name)} 图标" loading="lazy">`:esc(s.recognized?s.name.slice(0,2).toUpperCase():'?')}</span>`;
const siteAmount=s=>measuredStorage(s);
function renderMapping(){const c=data?.site_catalog,synced=catalogInfo?.synced_at?' · GitHub 同步 '+new Date(catalogInfo.synced_at*1000).toLocaleString('zh-CN'):'';$('#mapping-summary').textContent=c?`${c.total_hosts} 个 tracker 域名 · ${c.recognized_sites} 个已识别站点 · ${c.unmatched_hosts.length} 个域名待确认`:'';$('#mapping-source').textContent=c?`站点库 · ${c.entries} 站 · ${c.revision.slice(0,8)}${synced}`:(synced?synced.slice(3):'');}
function renderSites(refreshMetadata=true){
 const allSites=data?.sites||[],sites=allSites.filter(visibleStorageSite),c=data?.site_catalog;
 const sitesBadge=$('#sites-count');if(sitesBadge)sitesBadge.textContent=sites.length?number(sites.length):'';
 if(refreshMetadata){renderMapping();renderQbMetadata();if(typeof renderSiteShortcuts==='function')renderSiteShortcuts();}$('#cross-seed').checked=policy?.include_cross_seed||false;
 const pending=sites.filter(s=>!s.recognized),known=sites.filter(s=>s.recognized),manual=sites.filter(s=>s.matches.some(m=>m.match==='manual'));
 const viewCounts={all:sites.length,known:known.length,pending:pending.length,manual:manual.length};
 const viewLabels={all:'全部站点',known:'已识别',pending:'待确认',manual:'我确认的'};
 for(const btn of $$('#site-view-tabs [data-site-view]')){const k=btn.dataset.siteView;if(viewLabels[k])btn.innerHTML=`${viewLabels[k]} <b class="tab-count">${number(viewCounts[k]||0)}</b>`;}
 $('#site-summary').innerHTML=[['已识别站点',c?.recognized_sites??'—'],['Tracker 地址',data?number(data.summary.trackers):'—'],['待确认域名',c?.unmatched_hosts.length??'—'],['已记住的手动映射',Object.keys(policy?.aliases||{}).length]].map(([label,value])=>`<div><span>${label}</span><strong>${value}</strong></div>`).join('');
 $('#pending-banner').classList.toggle('hidden',!pending.length);$('#pending-heading').textContent=`还有 ${pending.length} 个域名需要你确认`;
 const query=$('#site-search').value.trim().toLowerCase(),sort=$('#site-sort').value,profileGroup=$('#site-group').value;
 const filtered=sites.filter(s=>(profileGroup==='all'||stationProfile(s).group===profileGroup)&&(siteView==='all'||siteView==='known'&&s.recognized||siteView==='pending'&&!s.recognized||siteView==='manual'&&manual.includes(s))&&(!query||[s.name,...s.aka,...s.hosts,...(stationProfile(s).tags||[]),...(s.qb_annotations?.tags||[]).map(t=>t.name),...(s.qb_annotations?.categories||[]).map(t=>t.name)].some(t=>String(t).toLowerCase().includes(query)))).sort((a,b)=>compareStations(a,b,sort));
 $('#site-results').textContent=`${filtered.length} / ${sites.length} 个站点${allSites.length>sites.length?` · 已隐藏 ${allSites.length-sites.length} 个无任务站点`:''}`;
 $('#site-cards').innerHTML=filtered.length?filtered.map(s=>{
  const storage=s.storage,ratio=storage?.allocated>0?Math.max(0,Math.min(100,storage.exclusive/storage.allocated*100)):0;
  const prof=stationProfile(s),anniv=anniversaryInfo(prof);
  const amountText=siteAmount(s)==null&&s.storage_coverage?.unmeasured?'未统计':occupancyText(siteAmount(s));
  const bonusText=s.bonus&&Number(s.bonus.total_b)>0?`${Number(s.bonus.total_b).toFixed(1)}/h`:'';
  const barTip=`独占 ${occupancyText(siteAmount(s)==null?null:storage?.exclusive)} · 共享 ${occupancyText(siteAmount(s)==null?null:storage?.shared)}`;
  return `<button type="button" class="station-card" data-site-card="${esc(s.id)}" data-site-detail="${esc(s.id)}" aria-label="查看 ${esc(s.name)}，关联占用 ${amountText}"><span class="station-card-heading">${siteIcon(s)}<strong title="${esc([s.name,...s.aka].join(' · '))}">${esc(s.name)}</strong>${!s.recognized?'<span class="ui-pill warn">待确认</span>':profileBadge(s)}</span><span class="station-card-space"><strong>${amountText}</strong>${bonusText?`<small class="station-card-bonus">${bonusText}</small>`:''}</span><span class="station-usage-bar ${storage?.allocated?'':'unscanned'}" title="${esc(barTip)}" role="img" aria-label="${esc(barTip)}"><i data-exclusive-percent="${ratio}"></i></span><span class="station-card-counts"><span><b>${number(s.count)}</b> 任务</span><span>独占 <b>${storage?.allocated?Math.round(ratio)+'%':'—'}</b></span>${anniv?.soon?`<span class="site-anniv-tag qui-ico-btn"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#cake"></use></svg><span>${anniv.days===0?'今天':anniv.days+'天后'}</span></span>`:''}</span></button>`;
 }).join(''):'<div class="empty">当前筛选下没有站点。</div>';
 $$('#site-cards [data-exclusive-percent]').forEach(el=>{el.style.width=Math.max(0,Math.min(100,Number(el.dataset.exclusivePercent)||0))+'%';});
 renderSiteSaveState();
}
function bonusCurveSvg(b){
 const r=b.rule||{};if(r.formula==='hdarea_v2')return '';
 const b0=Number(r.b0)||50,l=Math.max(1,Number(r.l)||300),aShift=Number(r.a_shift)||0,bOff=Number(r.b_offset)||0;
 const cap=b0+bOff,curA=Math.max(0,Number(b.a_total)||0),curB=Math.max(0,Number(b.base_b)||0);
 const maxA=Math.max(curA*1.2,l*12,1000);
 const w=240,h=56,px=6,py=6;
 const mapX=a=>px+(Math.min(a,maxA)/maxA)*(w-px*2);
 const mapY=v=>h-py-(Math.min(v,cap)/Math.max(cap,1))*(h-py*2);
 const pts=[];
 for(let i=0;i<=32;i++){const a=maxA*i/32,v=Math.max(0,b0*(2/Math.PI)*Math.atan(a/l-aShift)+bOff);pts.push(`${mapX(a).toFixed(1)},${mapY(v).toFixed(1)}`);}
 const cx=mapX(curA).toFixed(1),cy=mapY(curB).toFixed(1);
 return `<svg class="bonus-curve-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="B-A 魔力饱和曲线"><line x1="${px}" y1="${py}" x2="${w-px}" y2="${py}" class="bonus-curve-cap"/><polyline fill="none" class="bonus-curve-line" points="${pts.join(' ')}"/><circle cx="${cx}" cy="${cy}" r="3.5" class="bonus-curve-dot"/></svg>`;
}
function bonusPanelHtml(s){
 const b=s.bonus;if(!b)return '';
 const r=b.rule||{},sat=Math.max(0,Math.min(100,Number(b.saturation_pct)||0));
 return `<section class="bonus-panel"><div class="bonus-panel-head"><div><strong>魔力产出估算</strong><span class="muted">${esc(r.label||'NexusPHP')}${r.custom?' · 已自定义':''}</span></div><div class="actions"><button type="button" class="text-button" data-site-bonus-tasks="${esc(s.id)}">魔力性价比排行 ↗</button><button type="button" class="text-button" data-bonus-rule="${esc(s.id)}">调整公式参数 ↗</button></div></div><div class="bonus-metrics"><div><span>预计时魔</span><strong>${Number(b.total_b||0).toFixed(2)}<small>/h</small></strong></div><div><span>当前 A 值</span><strong>${Number(b.a_total||0).toFixed(1)}</strong></div><div><span>基础饱和度</span><strong>${sat.toFixed(1)}%</strong><progress max="100" value="${sat}"></progress></div><div><span>在保官种</span><strong>${number(b.official_count||0)}</strong></div></div>${bonusCurveSvg(b)}${b.advice?`<p class="bonus-advice">${esc(b.advice)}</p>`:''}</section>`;
}
function openBonusRuleEditor(id){
 const s=data.sites.find(x=>x.id===id);if(!s)return;
 const r=s.bonus?.rule||{};
 modal('魔力公式参数 · '+s.name,`<p class="muted">${esc(r.note||'修改此站点的 NexusPHP 魔力参数，保存后立即重新计算所有种子的魔力性价比。')}</p><form id="bonus-rule-form"><div class="form-grid"><label>T0（周）<input name="t0" type="number" step="0.1" min="0.1" value="${esc(r.t0??4)}"></label><label>N0（做种人数参数）<input name="n0" type="number" step="0.1" min="1.1" value="${esc(r.n0??7)}"></label><label>B0（基础时魔上限）<input name="b0" type="number" step="1" min="1" value="${esc(r.b0??50)}"></label><label>L（曲线斜率参数）<input name="l" type="number" step="1" min="1" value="${esc(r.l??300)}"></label><label>单种数量加分<input name="count_bonus" type="number" step="0.01" min="0" value="${esc(r.count_bonus??0)}"></label><label>数量加分上限（个）<input name="count_cap" type="number" step="1" min="0" value="${esc(r.count_cap??0)}"></label><label>普通种权重 W<input name="normal_weight" type="number" step="0.1" min="0" value="${esc(r.normal_weight??1)}"></label><label>官种权重 W<input name="official_weight" type="number" step="0.1" min="0" value="${esc(r.official_weight??1)}"></label><label>个人加成（等级+2FA %）<input name="user_bonus_pct" type="number" step="0.5" min="0" value="${esc(r.user_bonus_pct??0)}"></label><label class="switch-label"><input name="donor" type="checkbox" ${r.donor?'checked':''}>捐赠者（×2 倍魔力）</label></div><div class="actions"><button type="submit" class="button primary">保存并重算</button><button type="button" id="bonus-rule-reset" class="button secondary">恢复站点预设</button><button type="button" class="text-button" data-return-site="${esc(id)}">← 返回站点详情</button></div></form>`, 'bonus-rule-dialog');
 const form=$('#bonus-rule-form'),session=dialogSession();
 const submit=async(reset=false)=>{
  const rule=reset?{}:{t0:Number(form.elements.t0.value),n0:Number(form.elements.n0.value),b0:Number(form.elements.b0.value),l:Number(form.elements.l.value),count_bonus:Number(form.elements.count_bonus.value),count_cap:Number(form.elements.count_cap.value),normal_weight:Number(form.elements.normal_weight.value),official_weight:Number(form.elements.official_weight.value),user_bonus_pct:Number(form.elements.user_bonus_pct.value),donor:form.elements.donor.checked};
  await api('bonus/rules',{site_id:id,rule,reset});
  await reload();
  if(session.current())openSiteDetails(id);
  toast(reset?'已恢复站点默认魔力规则。':'已保存魔力公式并重新计算性价比。');
 };
 on('#bonus-rule-form','submit',e=>{e.preventDefault();return submit(false);});
 on('#bonus-rule-reset','click',()=>submit(true));
}
function openSiteDetails(id){
 const s=data.sites.find(s=>s.id===id);if(!s)return;const rule=policy.sites[id]||s.rule,ambiguous=stationTasks(id,data.tasks).filter(t=>t.sites.length>1).length;
 const prof=stationProfile(s),tags=prof.tags||[],anniv=anniversaryInfo(prof),home=safeHomepageUrl(stationProfiles.directory?.sites.find(entry=>entry.site_id===id&&entry.enabled)?.homepage||s.homepage),tagsSource=safeHomepageUrl(prof.tags_source),anniversarySource=safeHomepageUrl(prof.anniversary_source);
 modal('站点详情',`<div class="station-detail-hero">${siteIcon(s)}<div><h3>${esc(s.name)}</h3>${profileBadge(s,true)}<span class="muted"><button class="station-task-link" data-site-tasks="${esc(s.id)}">${number(s.count)} 个任务 ↗</button> · ${number(s.tracker_count)} 个 Tracker 地址</span></div><div class="actions">${home?`<a class="text-button" href="${esc(home)}" target="_blank" rel="noopener noreferrer">访问站点 ↗</a>`:''}<button class="text-button" data-site-trackers="${esc(s.id)}">批量改 Tracker ↗</button><button class="text-button" data-mapping="${esc(s.id)}">${s.recognized?'调整映射':'确认归属'} ↗</button></div></div><div class="station-detail-metrics"><div><span>关联占用</span><strong>${occupancyText(siteAmount(s))}</strong><small>${storageNote(s)}</small></div><div><span>本站累计上传</span><strong>${bytes(s.uploaded)}</strong><small>${ambiguous?'含多站 tracker 任务':'仅本站任务合计'}</small></div><div><span>独占 / 共享</span><strong class="station-detail-share"><i>${occupancyText(siteAmount(s)==null?null:s.storage?.exclusive)}</i><b>${occupancyText(siteAmount(s)==null?null:s.storage?.shared)}</b></strong><small>红色独占 · 绿色共享</small></div></div>${bonusPanelHtml(s)}<dl class="station-detail-facts">${tags.length?`<div><dt>特色标签${tagsSource?` <a href="${esc(tagsSource)}" target="_blank" rel="noopener noreferrer">来源 ↗</a>`:''}</dt><dd class="station-detail-tags">${tags.map(t=>`<span class="site-specialty-tag">${esc(t)}</span>`).join('')}</dd></div>`:''}${anniv?`<div><dt>站庆日期 <a href="${esc(anniversarySource)}" target="_blank" rel="noopener noreferrer">来源 ↗</a></dt><dd>${esc(prof.founded?`${prof.founded}-${anniv.mmdd}`:anniv.mmdd)} · <span${anniv.soon?' class="site-anniv-tag"':''}>${anniversaryLabel(anniv)}</span></dd></div>`:''}<div><dt>站点标注</dt><dd>${esc((s.qb_annotations?.site_labels||[]).map(t=>t.name).join(' · ')||'无')}</dd></div><div><dt>用途 / 分类</dt><dd>${esc([...(s.qb_annotations?.purposes||[]),...(s.qb_annotations?.categories||[])].map(t=>t.name).join(' · ')||'无')}</dd></div><div><dt>Tracker 域名</dt><dd class="station-detail-hosts">${s.hosts.map(h=>`<code>${esc(h)}</code>`).join('')||'尚无域名'}</dd></div></dl><section class="station-detail-section"><form id="site-detail-policy"><label>默认保护<select id="site-detail-mode" ${busy||policySaving?'disabled':''}>${[['keep','完全保留'],['rules','按规则筛选'],['exit','整站清退']].map(([k,v])=>`<option value="${k}" ${rule.mode===k?'selected':''}>${v}</option>`).join('')}</select></label><button id="site-detail-save" type="submit" class="button primary" ${busy||policySaving?'disabled':''}>保存策略</button><button type="button" class="text-button" data-threshold="${esc(s.id)}">高级阈值 ↗</button></form><p class="muted">受保护任务仍可勾选，经二次确认清理。</p></section><p class="station-detail-note">按种子展示任务和文件，按目录设置统计去重占用；未统计不代表没有文件。各站共享占用不可相加。${ambiguous?` ${ambiguous} 个任务挂有多个站点 tracker，下载器未提供分站上传量，这部分无法精确归属。`:'上传仅累加本站任务，不含同文件在其他站的独立任务。'}</p>`, 'station-dialog');
 const save=dialogAction('#site-detail-policy',async session=>{if(policySaving)return;const draft=structuredClone(policy);draft.sites[id]={...structuredClone(rule),mode:$('#site-detail-mode').value};await savePolicy(draft);session.close();});
 on('#site-detail-policy','submit',e=>{e.preventDefault();return save();});
}
function openSiteTasks(id,initialSort='uploaded'){
 const site=data.sites.find(s=>s.id===id);if(!site)return;
 const tasks=stationTasks(id,data.tasks);let current=1;
 modal(site.name+' · 当前任务',`<div class="station-task-toolbar"><button class="text-button" data-return-site="${esc(id)}">← 站点详情</button><span>${number(tasks.length)} 个任务 · 本站累计上传 ${bytes(site.uploaded)}${site.bonus?` · 预计时魔 ${Number(site.bonus.total_b||0).toFixed(2)}/h`:''}</span></div><div class="station-task-controls"><input id="site-task-search" type="search" placeholder="搜索本站任务名、标签或保存路径" aria-label="搜索本站任务"><select id="site-task-sort" aria-label="任务排序"><option value="uploaded" ${initialSort==='uploaded'?'selected':''}>按上传量排序</option><option value="bonus_eff_desc" ${initialSort==='bonus_eff_desc'?'selected':''}>魔力性价比高 → 低（金种）</option><option value="bonus_eff_asc" ${initialSort==='bonus_eff_asc'?'selected':''}>魔力性价比低 → 高（可优先清理）</option><option value="bonus_a_desc" ${initialSort==='bonus_a_desc'?'selected':''}>单种魔力 A 值从高到低</option></select></div><div class="table-scroll station-tasks-scroll"><table class="station-tasks-table"><thead><tr><th>任务 / 保存位置</th><th>魔力 A / 性价比</th><th>本站上传</th><th class="task-extra">分享率</th><th class="task-extra">做种天</th></tr></thead><tbody id="site-task-body"></tbody></table></div><div class="station-task-pages"><span id="site-task-count"></span><button id="site-task-prev" class="button small">上一页</button><button id="site-task-next" class="button small">下一页</button></div>`, 'station-tasks-dialog');
 const metric=t=>t.bonus?.[id]||null;
 const render=()=>{
  const query=$('#site-task-search').value.trim().toLowerCase(),sort=$('#site-task-sort').value;
  const rows=tasks.filter(t=>[t.name,t.media?.title,t.save_path,t.tags].join(' ').toLowerCase().includes(query)).sort((a,b)=>{
   const ma=metric(a),mb=metric(b);
   if(sort==='bonus_eff_desc')return (mb?.a_per_gib??-1)-(ma?.a_per_gib??-1)||(mb?.a_value??0)-(ma?.a_value??0);
   if(sort==='bonus_eff_asc')return (ma?.a_per_gib??1e9)-(mb?.a_per_gib??1e9)||(b.size||0)-(a.size||0);
   if(sort==='bonus_a_desc')return (mb?.a_value??-1)-(ma?.a_value??-1);
   return (b.uploaded||0)-(a.uploaded||0);
  });
  const pages=Math.max(1,Math.ceil(rows.length/50));current=Math.min(current,pages);
  $('#site-task-body').innerHTML=rows.slice((current-1)*50,current*50).map(t=>{
   const m=metric(t);
   const badge=m?.tier==='top'?'<span class="bonus-badge top">极佳</span>':m?.tier==='gold'?'<span class="bonus-badge gold">金种</span>':m?.tier==='good'?'<span class="bonus-badge good">良种</span>':m?.tier==='low'?'<span class="bonus-badge low">低效</span>':'';
   const bonusCell=m?`<strong>${Number(m.a_per_gib).toFixed(2)}<small>/GiB</small></strong> ${badge}<div class="task-sub">A=${Number(m.a_value).toFixed(1)} · ${m.seeders_known?m.seeders+'人':'人数未知'}${m.marginal_b>0?` · 删掉 -${Number(m.marginal_b).toFixed(3)}/h`:''}</div>`:'—';
   return `<tr><td><button class="task-name" data-inspect="${esc(t.hash)}" data-from-site="${esc(id)}">${esc(t.media?.title||t.name)}</button>${officialBadge(releasePresentation(t.release))}<div class="task-sub">${esc(downloaderName(t))} · ${esc(t.state)} · ${bytes(t.size)}${t.sites.length>1?' · 多站 tracker':''}</div><div class="path-value">${esc(t.content_path||t.save_path)}</div></td><td class="station-task-bonus">${bonusCell}</td><td class="station-task-upload">${bytes(t.uploaded)}</td><td class="task-extra">${t.ratio==null||t.ratio<0?'未知':t.ratio>=1e12?'∞':Number(t.ratio).toFixed(2)}</td><td class="task-extra">${t.seeding_time==null?'未知':(t.seeding_time/86400).toFixed(1)}</td></tr>`;
  }).join('')||empty('没有匹配的本站任务。',5);
  $('#site-task-count').textContent=`${number(rows.length)} 个任务 · ${current} / ${pages} 页`;
  $('#site-task-prev').disabled=current<=1;$('#site-task-next').disabled=current>=pages;
 };
 on('#site-task-search','input',()=>{current=1;render();});on('#site-task-sort','change',()=>{current=1;render();});on('#site-task-prev','click',()=>{current--;render();});on('#site-task-next','click',()=>{current++;render();});render();
}
function siteRuleChanges(){
 if(!savedSitePolicy||!policy)return [];
 return (data?.sites||[]).filter(s=>JSON.stringify(policy.sites[s.id]||s.rule)!==JSON.stringify(savedSitePolicy.sites[s.id]||s.rule));
}
function siteRulesDirty(){return Boolean(savedSitePolicy&&(siteRuleChanges().length||policy.include_cross_seed!==savedSitePolicy.include_cross_seed));}
function renderSiteSaveState(){
 const changed=siteRuleChanges(),dirty=siteRulesDirty();
 $('.site-save-actions').classList.toggle('hidden',!dirty);
 $('#site-save-state').textContent=dirty?`${changed.length?changed.length+' 个站点 · ':''}有未保存修改`:'规则已保存';
 $('#site-save-state').classList.toggle('warning-text',dirty);
 $('#save-rules').disabled=busy||policySaving||!dirty;$('#reset-rules').disabled=busy||policySaving||!dirty;
 for(const el of $$('[data-rule],#cross-seed,#site-detail-save,#site-detail-mode'))el.disabled=busy||policySaving;
 for(const row of $$('#site-cards [data-site-card]'))row.classList.toggle('rule-dirty',changed.some(s=>s.id===row.dataset.siteCard));
 if(scopeDraft)updateScopeHint();
}
function clearCleanupSelection(){selected.clear();orphans.clear();crossSelected.clear();activePlan=null;renderReadyPreview();}

function switchSiteView(value){siteView=value;$$('[data-site-view]').forEach(b=>b.classList.toggle('active',b.dataset.siteView===value));renderSites(false);}

const mediaLabels={qb_tag:'下载器标签线索',filename:'文件名线索',related:'本地任务线索',manual:'已确认',wikidata:'候选译名',unmatched:'待匹配'};
function mediaBlock(media,original){return `${media?.title?`<div class="media-title">${esc(media.title)}<span class="media-state ${media.status==='suggested'?'suggested':''}">${mediaLabels[media.source]||''}</span></div>`:''}<div class="media-original">${esc(original)}</div>${media?`<button class="text-button media-button" data-media="${esc(media.key)}">${media.status==='suggested'?'确认中文名':media.title?'校对中文名':'匹配中文名'} ↗</button>`:''}`;}
function mediaByKey(key){return [...(data?.tasks||[]),...(data?.disk_files||[])].find(r=>r.media?.key===key)?.media;}
function mediaResults(candidates,key){return candidates.length?`<div class="media-results">${candidates.map(c=>`<div class="media-result"><div><strong>${esc(c.title)}</strong><p>${esc(c.original)} · ${esc(c.years.join(' / ')||'年份未知')}</p><p>${esc(c.description)}</p><small>来源 Wikidata · ${esc(c.id)}${c.year_match===true?' · 年份一致':''}</small></div><button class="button small primary" data-confirm-title="${esc(c.title)}" data-media-key="${esc(key)}">确认这个名称</button></div>`).join('')}</div>`:'<p class="media-status">没有找到可用的影视中文名。可以调整片名或年份重新搜索，也可手动填写。</p>';}
let mediaConfirmPending=false;
async function confirmMedia(key,title){if(mediaConfirmPending||busy)return;const session=dialogSession();mediaConfirmPending=true;try{await api('media/confirm',{key,title});await reload();session.close();toast(title?'已记住中文展示名；原始文件名与路径保持不变。':'已恢复自动匹配的展示名。');}finally{mediaConfirmPending=false;}}
function openMedia(key){const m=mediaByKey(key);if(!m)return;modal('匹配影视中文名',`<p class="muted">仅改变工具里的展示名称。确认后按片名和年份记住，原始文件名、NAS 路径和做种文件均不改动。</p><form id="media-search-form"><div class="form-grid"><label>片名<input name="query" value="${esc(m.query)}" required maxlength="120"></label><label>年份（可选）<input name="year" type="number" min="1800" max="2200" value="${m.year||''}"></label></div><div class="actions"><button id="media-search-button" class="button secondary" type="submit">在线查询中文名</button><span class="muted">只发送片名，年份在本地筛选</span></div></form><div id="media-search-results">${m.candidates?.length?mediaResults(m.candidates,key):`<p class="media-status">${m.title?`本地线索：${esc(m.title)}`:'先检查提取出的片名，再查询。'}</p>`}</div><form id="media-confirm-form"><div class="form-grid"><label class="wide">确认或手动填写中文名<input name="title" value="${esc(m.title||'')}" required maxlength="160" placeholder="请输入你希望显示的中文名称"></label></div><div class="actions"><button class="button primary" type="submit">确认并记住中文名</button><button id="reset-media-title" type="button" class="button secondary">恢复自动匹配</button></div></form>`);
 const session=dialogSession();let searchPending=false;
 on('#media-search-form','submit',async e=>{
  e.preventDefault();if(searchPending||!session.current())return;searchPending=true;
  const form=e.target,button=$('#media-search-button'),results=$('#media-search-results');button.disabled=true;results.innerHTML='<p class="media-status">正在查询影视中文名…</p>';
  try{const r=await api('media/search',{key,query:form.elements.query.value,year:form.elements.year.value?Number(form.elements.year.value):null});if(session.current())results.innerHTML=mediaResults(r.candidates,key);await reload();}
  catch(err){if(session.current())results.textContent=err.message;}
  finally{searchPending=false;button.disabled=false;}
 });
 on('#media-confirm-form','submit',e=>{e.preventDefault();return confirmMedia(key,e.target.elements.title.value.trim());});
 on('#reset-media-title','click',()=>confirmMedia(key,''));
}
async function matchPage(kind){if(busy)throw Error('请等待当前操作结束');const rows=diskRows(),current=diskPage;const keys=[...new Set(rows.slice((current-1)*PAGE_SIZE,current*PAGE_SIZE).filter(r=>r.media&&!r.media.title&&!r.media.looked_up).map(r=>r.media.key))];if(!keys.length){toast('本页已有中文线索或已查询，可点击单项校对。');return;}const job=await api('media/batch',{keys});if(job.status==='nothing'){toast(job.message);return;}lastJobId=job.id;await poll();}

function pagination(id,total,current,kind){const max=Math.max(1,Math.ceil(total/PAGE_SIZE));$(id).innerHTML=`<span>${number(total)} 项 · ${current} / ${max} 页</span><button class="button small" data-paginate="${kind}" data-step="-1" ${current<=1?'disabled':''}>上一页</button><button class="button small" data-paginate="${kind}" data-step="1" ${current>=max?'disabled':''}>下一页</button>`;}
function diskRows(){const query=$('#disk-search').value.trim().toLowerCase(),type=$('#disk-type').value;return (data?.disk_files||[]).filter(f=>f.orphan&&(!query||[f.path,f.media?.title||''].some(v=>v.toLowerCase().includes(query)))&&(type==='all'||f.type===type)).sort((a,b)=>b.size-a.size);}
function renderDisk(){const all=(data?.disk_files||[]).filter(f=>f.orphan),rows=diskRows();diskPage=Math.min(diskPage,Math.max(1,Math.ceil(rows.length/PAGE_SIZE)));$('#disk-summary').innerHTML=`<div>未关联文件<strong>${data?.disk_scanned?number(all.length):'—'}</strong></div><div>逻辑容量<strong>${data?.disk_scanned?bytes(all.reduce((n,f)=>n+f.size,0)):'—'}</strong></div><div>按占用块估算<strong>${data?.disk_scanned?bytes(data.orphan_estimate.estimated_reclaim):'—'}</strong></div><div>.torrent 文件<strong>${data?.disk_scanned?number(all.filter(f=>f.type==='torrent').length):'—'}</strong></div>`;$('#disk-count').textContent=number(rows.length)+' 项';$('#disk-body').innerHTML=rows.length?rows.slice((diskPage-1)*PAGE_SIZE,diskPage*PAGE_SIZE).map(f=>`<tr class="${orphans.has(f.path)?'task-selected':''}"><td class="check-col"><input type="checkbox" data-orphan="${esc(f.path)}" ${orphans.has(f.path)?'checked':''} ${busy||data.disk_errors.length?'disabled':''} aria-label="选择 ${esc(f.path)}"></td><td class="path-cell"><button class="disk-title" data-disk-detail="${esc(f.path)}" title="${esc(f.path)}">${esc(f.media?.title||f.path.split('/').pop())}</button><div class="media-original">${esc(f.path)}</div>${f.torrent_error?`<div class="warning-text">${esc(f.torrent_error)}</div>`:''}</td><td>${bytes(f.size)}</td><td class="${capacityClass(f.allocated)}">${bytes(f.allocated)}</td><td><span class="tag">${f.type==='torrent'?'.torrent':'资源文件'}</span>${f.nlink>1?`<div class="task-sub">${f.nlink} 个硬链接</div>`:''}</td></tr>`).join(''):empty(data?.disk_scanned?'当前筛选下没有未关联文件。':'连接 SSH 并完成磁盘扫描后，未关联文件会显示在这里。',5);pagination('#disk-pagination',rows.length,diskPage,'disk');$('#scan-roots').innerHTML=(data?.roots||[]).map(r=>`<div>${esc(r)}</div>`).join('')||'读取任务后自动确定下载目录；也可添加历史目录。';$('#disk-errors').innerHTML=(data?.disk_errors||[]).map(e=>`<p class="error-text">${esc(e.path)}：${esc(e.reason)}</p>`).join('');}
function renderSelection(){renderReadyPreview();const count=selected.size+orphans.size;$('#selection-bar').classList.toggle('hidden',!count||page!=='disk'||(typeof diskView!=='undefined'&&diskView!=='files'));$('#clear-selection').disabled=busy;$('#selection-count').textContent=`已选 ${selected.size} 个任务 · ${orphans.size} 个未关联文件`;}
function render(){renderReadyPreview();renderCache();renderOverview();renderSites();renderDisk();renderSelection();renderCrossSeed();renderSettingsSummary();if(typeof refreshTree==='function'&&page==='disk')refreshTree();}
async function reload(policyOnly=false){
 const request=latestRequest('data'),base=data;
 const next=await api(policyOnly&&base?'data?scope=policy&revision='+encodeURIComponent(base.revision||''):'data',undefined,undefined,base?.etag?{'If-None-Match':base.etag}:{});
 if(!request.current())return;
 const [profilesChanged,scope]=await Promise.all([loadStationProfiles(),api('scope'),loadStorage()]);
 if(!request.current())return;
 scopeInfo=scope;scopeReadError='';
 if(next?.partial){const changes=new Map(next.task_updates.map(t=>[t.hash,t]));data={...base,sites:next.sites,site_catalog:next.site_catalog,summary:next.summary,cross_seed:next.cross_seed,cache:next.cache,revision:next.revision,etag:next.etag,tasks:base.tasks.map(t=>({...t,...changes.get(t.hash)}))};}
 else if(!next?.unchanged)data=next;
 if(next?.unchanged){renderCache();renderSettingsSummary();if(profilesChanged){renderSites();renderCrossSeed();}return;}
 const eligible=new Set((data?.tasks||[]).filter(t=>t.selectable??t.eligible).map(t=>t.hash));
 const unlinked=new Set((data?.disk_files||[]).filter(f=>f.orphan).map(f=>f.path));
 selected=new Set([...selected].filter(h=>eligible.has(h)));orphans=new Set([...orphans].filter(p=>unlinked.has(p)));activePlan=null;
 render();
}
function renderSettingsSummary(){
 const roots=data?.roots||scopeInfo.roots||[];
 const pending=data?.cache?.disk_scope_pending||[];
 $('#scope-sync-state').classList.toggle('hidden',!pending.length);
 $('#scope-sync-message').textContent=pending.length?`原有占用已保留；${pending.length} 个新增范围${busy?'正在统计':'待补充统计'}。`:'';
 $('#scope-sync-retry').disabled=busy;
 $('#settings-auto-excludes').textContent=data?.protected_paths?.length?'自动保护下载器配置目录：'+data.protected_paths.join(' · '):'';
 $('#settings-root-count').textContent=`· ${roots.length} 个目录`;
 $('#settings-roots').innerHTML=roots.map(r=>`<div>${esc(r)}</div>`).join('')||'读取下载器任务后自动确定下载目录。';
 renderScopeEditor();
 $('#settings-mapping-count').textContent=`· ${policy?.path_maps.length||0} 条路径映射 / ${Object.keys(policy?.aliases||{}).length} 条手动归并`;

}
function fillSettings(connection){connectionConfig=connection;const form=$('#connection-form');Object.entries(connection).forEach(([k,v])=>{if(form.elements[k]){if(form.elements[k].type==='checkbox')form.elements[k].checked=v;else form.elements[k].value=v;}});if(typeof renderExtraConnections==='function')renderExtraConnections(connection);renderConnectionOptions();$('#path-maps').value=policy.path_maps.map(x=>x.from+' = '+x.to).join('\n');$('#site-aliases').value=Object.entries(policy.aliases).map(([a,b])=>a+' = '+b).join('\n');}
let connectionSaving=false;
function validateConnectionCard(key){
 const form=$('#connection-form');if(!form)return;
 if(key==='qb'||key==='transmission'){
  const url=form.elements[key+'_url'];
  if(form.elements[key+'_enabled']?.checked&&(!url?.value.trim()||!url.checkValidity())){url?.reportValidity();throw Error('请先填写有效的下载器管理地址');}
 }
 if(key==='nas'&&form.elements.ssh_enabled?.checked){
  for(const name of ['ssh_host','ssh_port','ssh_username']){
   const el=form.elements[name];
   if(!el?.value.trim()||!el.checkValidity()){el?.reportValidity();throw Error('请先填写完整的 NAS 主机、端口和用户名');}
  }
 }
}
async function saveConnection(cardKey=''){
 if(cardKey)validateConnectionCard(cardKey);
 const form=$('#connection-form'),value=Object.fromEntries(new FormData(form));
 for(const key of ['qb_enabled','transmission_enabled','ssh_enabled'])value[key]=Boolean(form.elements[key]?.checked);
 value.ssh_port=Number(value.ssh_port||22);
 if(typeof collectExtraConnections==='function'){
  const extras=collectExtraConnections();
  value.extra_downloaders=extras.extra_downloaders;
  value.extra_ssh_hosts=extras.extra_ssh_hosts;
 }
 latestRequest('connection-health');
 const saved=await api('connection',value);
 connectionConfig=saved?.connection||Object.fromEntries(Object.entries(value).filter(([key])=>!key.endsWith('_password')));
 if(typeof renderExtraConnections==='function')renderExtraConnections(connectionConfig);
 if(form.elements.ssh_fingerprint)form.elements.ssh_fingerprint.value=connectionConfig.ssh_fingerprint||'';
 for(const key of ['qb_password','transmission_password','ssh_password'])if(form.elements[key]?.value===value[key])form.elements[key].value='';
 latestRequest('connection-health');connectionHealth=null;renderConnectionOptions();clearCleanupSelection();await reload();
}
async function connectionAction(action,cardKey=''){
 if(connectionSaving||busy)return;connectionSaving=true;
 const controls=[...$('#connection-form').elements,...$$('.connection-toolbar button')],disabled=controls.map(el=>el.disabled);
 // Capture form values before disabling inputs (FormData omits disabled fields).
 const saving=saveConnection(cardKey);controls.forEach(el=>el.disabled=true);
 try{await saving;await action();}
 finally{connectionSaving=false;controls.forEach((el,i)=>el.disabled=disabled[i]||busy);renderConnectionOptions();renderSetup();}
}
function addConnection(key){
 const form=$('#connection-form');if(!form||busy||connectionSaving)return;
 const field=key==='nas'?'ssh_enabled':key+'_enabled';
 if(form.elements[field])form.elements[field].checked=true;
 renderConnectionOptions();
 const focusName=key==='nas'?'ssh_host':key+'_url';
 form.elements[focusName]?.focus();
}
async function removeConnection(key){
 const form=$('#connection-form');if(!form||busy||connectionSaving)return;
 const field=key==='nas'?'ssh_enabled':key+'_enabled';
 if(form.elements[field])form.elements[field].checked=false;
 if(key==='nas'){
  for(const n of ['ssh_name','ssh_host','ssh_username','ssh_password','ssh_key','ssh_fingerprint'])if(form.elements[n])form.elements[n].value='';
  if(form.elements.ssh_port)form.elements.ssh_port.value='22';
  $('#ssh-result')?.classList.add('hidden');
 }else{
  for(const n of [key+'_name',key+'_url',key+'_username',key+'_password'])if(form.elements[n])form.elements[n].value='';
 }
 renderConnectionOptions();
 await connectionAction(async()=>{toast('已移除连接设置。');});
}

function collectSiteModes(){for(const el of $$('[data-rule]')){const s=data.sites.find(s=>s.id===el.dataset.rule);policy.sites[s.id]={...(policy.sites[s.id]||structuredClone(s.rule)),mode:el.value};}policy.include_cross_seed=$('#cross-seed').checked;}
async function savePolicy(draft=policy,scanScope=false,onSaved){
 if(policySaving)throw Error('正在保存，请稍候');policySaving=true;renderSiteSaveState();
 try{const saved=await api(scanScope?'policy?scan_scope=true':'policy',draft);policy=saved.policy;savedSitePolicy=structuredClone(policy);if(!scanScope&&!scopeDirty)$('#site-aliases').value=Object.entries(policy.aliases).map(([a,b])=>a+' = '+b).join('\n');onSaved?.(saved);clearCleanupSelection();renderSelection();
 if(saved.scope_job){lastJobId=saved.scope_job.id;setBusy(true);}
 try{await reload(!saved.paths_changed);}catch(e){
  // A committed scope job still needs progress tracking when its first read fails.
  if(scanScope&&saved.scope_job)await poll();
  if(!scanScope)notice('规则已保存，但列表更新失败，请刷新页面后继续：'+e.message);
  throw e;
 }
 if(saved.scope_job)await poll();else if(saved.paths_changed)maybeRefreshStorage();
 if(saved.scope_warning)notice(saved.scope_warning);
 if(!saved.paths_changed)toast('规则已保存；已清空旧选择，请按新规则重新勾选。');
 return saved;}
 finally{policySaving=false;renderSiteSaveState();}
}
function openThreshold(site){collectSiteModes();const rule=structuredClone(policy.sites[site]||data.sites.find(s=>s.id===site).rule);const defs=[['protect_days','新任务保护期（天）','任务加入或完成时间，取较晚者'],['idle_days','无传输活动达到（天）','只用于“长期无传输”'],['seed_days','累计做种达到（天）','以下三项同时满足才命中累计表现低'],['uploaded_gib','累计上传不超过（GiB）','与累计做种时长、分享率一起判断'],['ratio','累计分享率不超过','用于“累计表现低”'],['large_gib','逻辑体积至少（GiB）','用于“大体积低回报”'],['large_ratio','大体积任务分享率不超过','与体积阈值同时满足']];modal('站点阈值 · '+siteName(site),`<form id="threshold-form"><p class="muted">默认值只是起点，可根据站点规则调整。完全保留的任务默认受保护；手动勾选后可在审核时额外确认本次解除保护。</p><div class="form-grid">${defs.map(([key,label,hint])=>`<label>${label}<input name="${key}" type="number" step="any" min="${key==='idle_days'?1:0}" value="${rule.thresholds[key]}" required><small>${hint}</small></label>`).join('')}</div><div class="actions">${[['idle_enabled','长期无传输'],['cumulative_enabled','累计表现低'],['large_enabled','大体积低回报']].map(([k,v])=>`<label><input type="checkbox" name="${k}" ${rule.thresholds[k]?'checked':''}> ${v}</label>`).join('')}</div><div class="form-actions section-divider"><button class="button primary" type="submit">保存该站点阈值</button></div></form>`);const session=dialogSession();on('#threshold-form','submit',async e=>{e.preventDefault();if(policySaving||busy||!session.current())return;const form=e.target;for(const [key]of defs)rule.thresholds[key]=Number(form.elements[key].value);for(const key of ['idle_enabled','cumulative_enabled','large_enabled'])rule.thresholds[key]=form.elements[key].checked;const draft=structuredClone(policy);draft.sites[site]=rule;await savePolicy(draft);session.close();});}
async function inspectTask(hash,fromSite=null,fromGroup=null){const t=data.tasks.find(x=>x.hash===hash);if(!t){toast('任务已不在当前列表中，请更新列表');return;}modal(t.name,`${fromGroup?`<button class="text-button" data-return-resource="${esc(fromGroup)}">← 返回资源关联任务</button>`:''}${fromSite?`<button class="text-button" data-site-tasks="${esc(fromSite)}">← 返回 ${esc(siteName(fromSite))} 的任务</button>`:''}<button class="text-button" data-task-tags="${esc(t.hash)}">修改标签 / 分类 ↗</button><button class="text-button" data-task-move="${esc(t.hash)}">移动保存目录 ↗</button>${releaseDetail(t.release)}<dl class="metric-list">${[['下载器',downloaderName(t)],['显示名称',t.name],['下载器分类',t.category||'未分类'],['下载器标签',(t.qb_labels?.tags||[]).join(' · ')||'无'],['用途标注',(t.qb_labels?.purposes||[]).join(' · ')||'无'],['站点',t.sites.map(siteName).join(' · ')],['保存路径',t.save_path],['内容路径',t.content_path||'未知'],['种子文件大小',bytes(t.size)],['状态',t.state],['累计上传',bytes(t.uploaded)],['分享率',t.ratio<0?'未知':t.ratio>=1e12?'∞':Number(t.ratio||0).toFixed(3)],['最后传输活动',t.last_activity>0?new Date(t.last_activity*1000).toLocaleString('zh-CN'):'未知'],['做种时长',t.seeding_time==null?'未知':(t.seeding_time/86400).toFixed(1)+' 天']].map(([a,b])=>`<div><dt>${a}</dt><dd class="${a.endsWith('路径')?'path-value':''}">${esc(b)}${a.endsWith('路径')?pathCopyButton(b):''}</dd></div>`).join('')}</dl><div class="info-box">${esc(t.reasons.join('；')||'未命中当前低效规则')}</div>${t.anomalies.map(a=>`<p class="warning-text">${esc(a.label)} · ${esc(a.host||'')}<br>${esc(a.message||'')}</p>`).join('')}<h2>文件引用关系</h2><div id="task-file-details" class="muted">${data.files_complete?'正在读取…':'完成任务明细扫描后可查看逐文件引用。'}</div>`);if(data.files_complete){
 const session=dialogSession(),container=$('#task-file-details');let offset=0,loading=false;
 const relatedHtml=rows=>rows.map(r=>`<div class="task-sub"><button class="text-button" data-inspect="${esc(r.hash)}" ${fromGroup?`data-from-group="${esc(fromGroup)}"`:''}>${esc(r.name)}</button> · ${esc(r.sites.map(siteName).join(' / '))}</div>`).join('');
 const current=()=>session.current()&&$('#task-file-details')===container;
 async function loadMore(){
  if(loading||!current())return;loading=true;
  const button=container.querySelector('[data-more-files]');if(button){button.disabled=true;button.textContent='正在读取…';}
  try{
   const details=await api('task/'+encodeURIComponent(hash)+'?offset='+offset+'&limit=200');if(!current())return;
   if(offset===0)container.innerHTML=`<p data-file-count></p>${details.related.length?`<details class="related-tasks"><summary>查看 ${number(details.related.length)} 个关联任务</summary><div data-related-rows>${relatedHtml(details.related.slice(0,30))}</div><button class="button small" data-more-related ${details.related.length<=30?'hidden':''}>继续显示关联任务</button></details>`:''}<div class="table-scroll"><table><tbody data-file-rows></tbody></table></div><button class="button small" data-more-files>加载更多文件</button><p class="form-error" data-file-error role="status"></p>`;
   container.querySelector('[data-file-rows]').insertAdjacentHTML('beforeend',details.files.map(f=>`<tr><td class="path-cell">${esc(f.path)}</td><td>${f.size==null?'—':bytes(f.size)}</td><td>${f.refs.length>1?'共用 · '+f.refs.length+' 个任务':'当前任务'}</td></tr>`).join(''));
   if(offset===0&&details.related.length>30){let shown=30;container.querySelector('[data-more-related]').onclick=()=>{container.querySelector('[data-related-rows]').insertAdjacentHTML('beforeend',relatedHtml(details.related.slice(shown,shown+30)));shown+=30;container.querySelector('[data-more-related]').hidden=shown>=details.related.length;};}
   offset+=details.files.length;const total=details.total??offset;
   container.querySelector('[data-file-count]').textContent=`已显示 ${number(offset)} / ${number(total)} 个文件 · 关联其他任务 ${details.related.length} 个`;
   const more=container.querySelector('[data-more-files]');more.hidden=offset>=total;more.onclick=loadMore;container.querySelector('[data-file-error]').textContent='';
  }catch(error){if(current()){if(!offset){container.innerHTML='<p class="form-error" data-file-error role="status"></p><button class="button small" data-more-files>重新读取</button>';container.querySelector('[data-more-files]').onclick=loadMore;}container.querySelector('[data-file-error]').textContent='文件明细读取失败：'+error.message;}}
  finally{loading=false;if(current()){const more=container.querySelector('[data-more-files]');if(more){more.disabled=false;more.textContent=offset?'加载更多文件':'重新读取';}}}
 }
 await loadMore();
}}

function setBusy(value){if(busy===value)return;busy=value;if(typeof updateInfo!=='undefined'&&updateInfo)showUpdateStatus(updateInfo);renderSetup();renderConnectionHealth();renderCache();renderStorageStatus();for(const id of ['sync-labels-button','refresh-button','details-button','disk-button','save-rules','preview-button','disk-match-page','match-site-labels','auto-tag-sites-button','sync-catalog-button','add-torrent-button','cross-batch-move','cross-batch-tags','cross-batch-trackers']){const el=$('#'+id);if(el)el.disabled=value;}$$('#connection-form button,.connection-toolbar button,#scope-form button').forEach(b=>b.disabled=value);if(scopeDraft)renderDirectoryHistory();renderSiteSaveState();renderDisk();renderCrossSeed();}
function renderReadyResult(){
 $('#ready-result').classList.toggle('hidden',!readyResult);
 if(readyResult)$('#ready-result-message').textContent=readyResult.kind==='diagnostics'?'连接诊断已完成。':'清理结果已更新。';
}
async function openReadyResult(){
 const result=readyResult;if(!result)return;
 readyResult=null;renderReadyResult();
 if(result.kind==='diagnostics')await showDiagnostics();else await openHistoryDetail(result.id);
}
async function presentJobResult(result,view){
 readyResult=result;renderReadyResult();
 if(view.current())await openReadyResult();else toast('操作结果已就绪，可点击上方“查看结果”。');
}
async function submitJobRequest(endpoint,body){
 jobGeneration++;jobSubmissionPending=true;
 try{return await api(endpoint,body);}finally{jobSubmissionPending=false;}
}
function poll(){
 if(pollInFlight)return pollInFlight;
 pollInFlight=pollJob().finally(()=>{pollInFlight=null;});
 return pollInFlight;
}
async function pollJob(){
 clearTimeout(pollTimer);
 if(jobSubmissionPending){pollTimer=setTimeout(poll,250);return;}
 const generation=jobGeneration,view=jobResultView||backgroundView();
 try{
  const job=await api('job');
  if(generation!==jobGeneration){pollTimer=setTimeout(poll,0);return;}
  if(pendingExecution){
   if(job?.kind==='execute'&&job.plan_id===pendingExecution){pendingExecution='';clearCleanupSelection();notice('已取得执行状态，正在核实结果。');lastJobId=job.id;}
   else{
    const id=pendingExecution;let report;
    try{report=await api('history/'+encodeURIComponent(id));}catch(error){if(error.status!==404)throw error;}
    if(report){clearCleanupSelection();$('#job').classList.add('hidden');notice('执行记录已找到，请查看核实结果。');await reload();await loadHistoryStats();pendingExecution='';lastJobId='';setBusy(false);jobResultView=null;await presentJobResult({kind:'execute',id},view);}
    else{$('#job-message').textContent='正在核实执行请求是否已接收…';notice('尚未取得本次执行回执，正在只读查询。请勿重新发起清理；可查看历史记录。');pollTimer=setTimeout(poll,3500);}
    return;
   }
  }
  if(job?.kind==='preview'&&(job.status==='running'||previewPending||lastJobId===job.id)){await pollPreview(job);return;}
  if(job?.status==='running'){
   lastJobId=job.id;setBusy(true);$('#job').classList.remove('hidden');$('#job-message').textContent=job.message;$('#job-number').textContent=job.total?`${number(job.done)} / ${number(job.total)}`:'处理中';
   const cancelBtn=$('#job-cancel');if(cancelBtn){cancelBtn.disabled=Boolean(job.cancelling);cancelBtn.textContent=job.cancelling?'正在中断…':'中断';}
   if(job.total){$('#job-progress').max=job.total;$('#job-progress').value=job.done;}else $('#job-progress').removeAttribute('value');
   pollTimer=setTimeout(poll,1800);return;
  }
  if(busy||(lastJobId&&job?.id===lastJobId)){
   $('#job').classList.add('hidden');
   if(job?.kind==='diagnostics'){notice(job.status==='error'?job.message:'');
   }else if(job?.kind==='update'){
    notice(job.status==='error'?job.message:'');await refreshUpdates();
   }else if(job?.kind==='verify'){
    notice(job.status==='error'?job.message:'');
    if(job.status!=='error')toast(job.status==='cancelled'?'核实已中断。':'结果核实完成，当前筛选保持不变。');
   }else{
    policy=(await api('bootstrap')).policy;savedSitePolicy=structuredClone(policy);await reload();
    if(job?.status==='error'){notice(job.message);toast('操作未完成：'+job.message);}else if(job?.status==='cancelled')toast(job.message||'任务已中断（已完成部分已保留）。');else if(data?.cache?.needs_refresh)notice(data.cache.refresh_reason||'数据仍待同步，请同步下载器变化后继续审核。');else if(job){notice('');toast('操作完成，列表已更新。');}
    await loadHistoryStats();
   }
   lastJobId='';setBusy(false);jobResultView=null;
   if(job?.kind==='diagnostics'&&job.status!=='error')await presentJobResult({kind:'diagnostics'},view);
   if(job?.plan_id&&['execute','verify','reconcile'].includes(job.kind)){await presentJobResult({kind:job.kind,id:job.plan_id},view);if(job.kind==='execute')refreshStorage(true);}
  }
 }catch(e){
  if(generation!==jobGeneration){pollTimer=setTimeout(poll,0);return;}
  notice('进度读取暂时失败：'+e.message+(busy||lastJobId?'；正在自动重试，请勿重复提交。':''));
  if(busy||lastJobId){setBusy(true);pollTimer=setTimeout(poll,3500);}
 }
}

async function launch(endpoint,session=null,allowDirty=false){
 if(busy||(session&&!session.current()))return;if(!allowDirty&&siteRulesDirty())throw Error('请先保存或撤销站点规则修改，再同步数据。');
 jobResultView=backgroundView();notice('');setBusy(true);$('#job').classList.remove('hidden');$('#job-message').textContent='正在提交，请稍候…';$('#job-number').textContent='';$('#job-progress').removeAttribute('value');
 try{const job=await submitJobRequest(endpoint,{});session?.close();lastJobId=job.id;}catch(e){if(e.status>=400&&e.status<500){setBusy(false);$('#job').classList.add('hidden');jobResultView=null;throw e;}notice(e.message);}
 await poll();
}

function taskSeedKindBadge(t){
 const live=data?.tasks?.find(x=>x.hash===t.hash);
 const group=live?.cross_group?data?.cross_seed?.resources?.find(g=>g.id===live.cross_group):null;
 const siteCount=group?.site_count||t.sites?.length||live?.sites?.length||1;
 const rawTags=[live?.tags,t.tags,...(live?.qb_labels?.tags||[])].filter(Boolean).join(',');
 const hasCrossTag=/(?:iyuu|辅种|cross[-_\s]?seed|reseed|转种)/i.test(rawTags);
 if(hasCrossTag){
  return `<span class="ui-pill" title="检测到辅种标签（${esc(rawTags)}），一般无下载 H&amp;R 风险">辅种${siteCount>1?` · ${siteCount}站`:''}</span>`;
 }
 if(siteCount>1){
  return `<span class="ui-pill subtle" title="无辅种标签，可能为原下载本体（${siteCount} 站共用文件）">本体 · ${siteCount}站</span>`;
 }
 return '<span class="ui-pill warn" title="无辅种标签，视为原下载本体，请留意该站 H&amp;R 考核">本体 · 单站</span>';
}
function compactProtectReason(text){
 const s=String(text||'');
 const m=s.match(/^(.+?)：本工具设置了\s*([\d.]+)\s*天新任务保护；距.+?约\s*([\d.]+)\s*天/);
 if(m)return `${m[1]} · H&R/保护 ${m[3]}/${m[2]}天`;
 const m2=s.match(/^(.+?)：本工具设置了\s*([\d.]+)\s*天新任务保护/);
 if(m2)return `${m2[1]} · H&R/保护 ?/${m2[2]}天`;
 return s;
}
function previewHtml(plan){return `${protectedReviewHtml(plan)}${unmeasuredReviewHtml(plan)}<div class="preview-stats"><div>移除任务<strong>${number(plan.hashes.length)}</strong></div><div>删除文件<strong>${number(plan.files.length)}</strong></div><div>预计释放块空间<strong>${bytes(plan.stats.estimated_reclaim)}</strong></div></div><p class="muted">待删除文件逻辑大小 ${bytes(plan.stats.logical_deleted)}；因其他硬链接预计仍保留 ${bytes(plan.stats.retained_by_hardlinks)}。文件系统快照等因素可能使实际释放量更少。</p><details open><summary>将移除的任务（${plan.tasks.length}）</summary><div class="table-scroll"><table><tbody>${plan.tasks.map(t=>`<tr><td>${taskSeedKindBadge(t)} <span class="client-tag">${esc(downloaderName(t))}</span> ${esc(t.name)}</td><td>${esc(t.sites.map(siteName).join(' / '))}</td></tr>`).join('')}</tbody></table></div></details><details open><summary>将直接删除的文件（${plan.files.length}）</summary><div class="table-scroll"><table><tbody>${plan.files.map(f=>`<tr><td class="path-cell">${esc(f.path)}</td><td>${bytes(f.size)}</td></tr>`).join('')||empty('没有文件会被删除。',2)}</tbody></table></div></details>${plan.checked_missing?.length?`<details><summary>核对时未找到的种子文件（${plan.checked_missing.length}）</summary><p class="muted">以下路径当前不存在，不计入删除文件和释放空间。请确认挂载与保存位置。</p><div class="scope-review-paths">${plan.checked_missing.map(p=>`<code>${esc(p)}</code>`).join('')}</div></details>`:''}<details><summary>因其他保留任务引用而留下的文件（${plan.protected_files.length}）</summary><div class="table-scroll"><table><tbody>${plan.protected_files.map(f=>`<tr><td class="path-cell">${esc(f.path)}</td><td>${f.retained_by.length} 个保留任务</td></tr>`).join('')}</tbody></table></div></details><details><summary>文件删除后尝试移除的空目录（${(plan.directories||[]).length}）</summary><p class="muted">只移除本次删除涉及的空目录；有剩余内容、目录发生变化或属于下载根目录时保留。</p><div class="table-scroll"><table><tbody>${(plan.directories||[]).map(d=>`<tr><td class="path-cell">${esc(d.path)}</td></tr>`).join('')||empty('没有可确认的关联空目录；旧扫描可先核对 NAS 变化以补充目录信息。')}</tbody></table></div></details><button id="export-plan" class="text-button">导出完整清理清单 JSON ↗</button><div class="confirm-area"><strong>这一步会真实移除任务，并直接删除上面列出的文件。</strong><br>执行前核对当前任务变化及待删文件的相关引用。执行期间请暂停 IYUU 定时新增任务，并避免在下载器中新增、改名或移动文件；检测到任务变化将停止。<div class="actions"><input id="execute-text" placeholder="输入：确认清理" aria-label="输入确认清理"><button id="execute-button" class="button danger" disabled>确认执行清理</button></div></div>`;}
on('nav','click',e=>{const b=e.target.closest('[data-page]');if(b)showPage(b.dataset.page);});
$$('nav').slice(1).forEach(el=>el.addEventListener('click',e=>{const b=e.target.closest('[data-page]');if(b)showPage(b.dataset.page);}));
on('body','click',async e=>{const copy=e.target.closest('[data-copy-path]');if(copy){await copyPath(copy.dataset.copyPath);return;}const openSite=e.target.closest('[data-open-site]');if(openSite){$('#site-search').value=data.sites.find(s=>s.id===openSite.dataset.openSite).name;switchSiteView('all');showPage('sites');}const go=e.target.closest('[data-go]');if(go){if(go.dataset.diskTarget)setDiskView(go.dataset.diskTarget);showPage(go.dataset.go);}const media=e.target.closest('[data-media]');if(media)openMedia(media.dataset.media);const confirmedTitle=e.target.closest('[data-confirm-title]');if(confirmedTitle)await confirmMedia(confirmedTitle.dataset.mediaKey,confirmedTitle.dataset.confirmTitle);const mapping=e.target.closest('[data-mapping]');if(mapping)openMapping(mapping.dataset.mapping);const threshold=e.target.closest('[data-threshold]');if(threshold)openThreshold(threshold.dataset.threshold);const release=e.target.closest('[data-release-group]');if(release)openReleaseMapping(release.dataset.releaseGroup);const inspect=e.target.closest('[data-inspect]');if(inspect)await inspectTask(inspect.dataset.inspect,inspect.dataset.fromSite,inspect.dataset.fromGroup);const resource=e.target.closest('[data-return-resource]');if(resource)openCrossGroup(resource.dataset.returnResource,true);const p=e.target.closest('[data-paginate]');if(p){diskPage+=Number(p.dataset.step);renderDisk();}});
document.addEventListener('keydown',searchShortcut);
on('#cache-status-toggle','click',()=>{$('#cache-panel').open=!$('#cache-panel').open;});
on('#cache-panel','toggle',()=>$('#cache-status-toggle').setAttribute('aria-expanded',String($('#cache-panel').open)));
on('#dialog-close','click',()=>$('#dialog').close());
on('#scope-sync-retry','click',()=>launch('disk/scope'));
let dialogBackdropDown=false;
function historyBackdropHit(e){
 const dialog=$('#dialog');if(e.target!==dialog||!dialog.classList.contains('history-dialog'))return false;
 const r=dialog.getBoundingClientRect();return e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom;
}
on('#dialog','pointerdown',e=>{dialogBackdropDown=historyBackdropHit(e);});
on('#dialog','pointercancel',()=>{dialogBackdropDown=false;});
on('#dialog','click',e=>{const dismiss=dialogBackdropDown&&historyBackdropHit(e);dialogBackdropDown=false;if(dismiss)$('#dialog').close();});
on('#sync-labels-button','click',()=>launch('sync-labels'));
on('#label-search','input',renderQbMetadata);
on('#qb-label-list','click',e=>{const b=e.target.closest('[data-label-type]');if(!b)return;crossColumnFilters={};const field=b.dataset.labelType==='tag'?'tags':'categories';crossColumnFilters[field]={values:[b.dataset.labelValue]};$('#cross-task-search').value='';$('#cross-kind').value='all';$('#cross-only-selected').checked=false;showPage('crossseed');applyCrossTableFilters();toast('已筛选资源：'+b.dataset.labelValue+'；仍排除保留站点的资源。');});
on('#refresh-button','click',()=>launch(data?.files_complete?'refresh?include_disk=true':'details?include_disk=true'));
on('#cache-sync','click',()=>launch('refresh'));on('#cache-disk','click',()=>launch('disk'));
on('#force-qb','click',()=>launch('details?force=true'));on('#force-disk','click',()=>launch('disk?force=true'));
on('#details-button','click',()=>launch('details'));
on('#disk-button','click',()=>launch('disk'));
on('#site-view-tabs','click',e=>{const b=e.target.closest('[data-site-view]');if(b)switchSiteView(b.dataset.siteView);});
on('#show-pending','click',()=>{switchSiteView('pending');$('#site-search').value='';renderSites();});
on('#site-search','input',()=>renderSites(false));on('#site-sort','change',()=>renderSites(false));
on('#cross-seed','change',e=>policy.include_cross_seed=e.target.checked);
on('#save-rules','click',async()=>{collectSiteModes();await savePolicy();});
on('#reset-rules','click',()=>{policy.sites=structuredClone(savedSitePolicy.sites);policy.include_cross_seed=savedSitePolicy.include_cross_seed;renderSites();});
on('#cross-seed','change',()=>{collectSiteModes();renderSiteSaveState();});
if($('#disk-match-page'))on('#disk-match-page','click',()=>matchPage('disk'));
on('#disk-search','input',()=>{diskPage=1;renderDisk();});on('#disk-type','change',()=>{diskPage=1;renderDisk();});
on('#disk-body','change',e=>{const p=e.target.dataset.orphan;if(p){e.target.checked?orphans.add(p):orphans.delete(p);e.target.closest('tr').classList.toggle('task-selected',e.target.checked);activePlan=null;renderSelection();}});
on('#select-directory','click',()=>{if(!data?.disk_scanned||data.disk_errors.length)throw Error('请先完成无错误的磁盘扫描。');const dirs=groupFileDirectories(diskRows());modal('按目录勾选未关联文件',`<p class="muted">仅勾选当前类型和路径筛选结果中，该目录直属的未关联文件。已关联任务的文件不会被选中。</p><div class="table-scroll"><table><thead><tr><th>目录</th><th>文件</th><th>逻辑大小</th><th></th></tr></thead><tbody>${dirs.map(v=>`<tr><td class="path-cell">${esc(v.path)}</td><td>${v.count}</td><td>${bytes(v.size)}</td><td><button class="button small" data-dir="${esc(v.key)}">勾选</button></td></tr>`).join('')}</tbody></table></div>`);$$('[data-dir]').forEach(b=>b.addEventListener('click',()=>{let n=0;for(const f of diskRows())if(directoryKey(fileDirectory(f.path))===b.dataset.dir){orphans.add(f.path);n++;}renderDisk();renderSelection();b.textContent='已勾选 '+n+' 项';b.disabled=true;}));});
on('#clear-selection','click',()=>{if(busy)return;selected.clear();orphans.clear();activePlan=null;renderSelection();renderDisk();});
on('#connection-form','submit',e=>{e.preventDefault();return connectionAction(async()=>{await checkConnections(true);toast('连接已保存。');});});
on('.connection-toolbar','click',e=>{const add=e.target.closest('[data-add-connection]');if(add)addConnection(add.dataset.addConnection);});
on('#connection-form','click',e=>{
 const remove=e.target.closest('[data-remove-connection]');if(remove)return removeConnection(remove.dataset.removeConnection);
 const save=e.target.closest('[data-save-connection]');
 if(save){const key=save.dataset.saveConnection;return connectionAction(async()=>{await checkConnections(true,key);toast('已保存并检查连接。');},key);}
 const test=e.target.closest('[data-test-connection]');
 if(test){
  const key=test.dataset.testConnection;
  if(key==='nas'){
   return connectionAction(async()=>{
    const result=await api('ssh/test',{});
    if(result.fingerprint&&connectionConfig){
     connectionConfig.ssh_fingerprint=result.fingerprint;
     if($('#connection-form')?.elements?.ssh_fingerprint)$('#connection-form').elements.ssh_fingerprint.value=result.fingerprint;
     renderSshFingerprint();
    }
    const box=$('#ssh-result');if(box){box.classList.remove('hidden');box.textContent=`NAS 已连接 ${result.hostname}，Python ${result.python}，UID ${result.uid}。`;}
    await checkConnections(true,'nas');
    toast('NAS 连接正常。');
   },'nas');
  }
  return connectionAction(async()=>{await checkConnections(true,key);toast('连接测试完成，结果见状态标签。');},key);
 }
});
if($('#reset-ssh-fingerprint'))on('#reset-ssh-fingerprint','click',async()=>{
 if(busy||connectionSaving)return;
 const res=await api('ssh/reset-fingerprint',{});
 if(res?.connection)connectionConfig=res.connection;
 if($('#connection-form')?.elements?.ssh_fingerprint)$('#connection-form').elements.ssh_fingerprint.value='';
 renderSshFingerprint();
 toast('已重置 NAS 主机指纹，下次连接将自动重新记录。');
});
if($('#match-site-labels'))on('#match-site-labels','click',async()=>{
 if(busy)return;
 const btn=$('#match-site-labels');btn.disabled=true;
 try{
  const res=await api('sites/match-labels',{});
  if(res.matched>0){
   const b=await api('bootstrap');policy=b.policy;savedSitePolicy=structuredClone(policy);
   await reload();
   toast(`已根据下载器标签自动匹配 ${res.matched} 个站点域名。`);
  }else{toast('当前没有可通过下载器标签自动匹配的新域名。');}
 }finally{btn.disabled=busy;}
});
if($('#sync-catalog-button'))on('#sync-catalog-button','click',async()=>{
 if(busy)return;
 const btn=$('#sync-catalog-button'),origin=btn.textContent;btn.disabled=true;btn.textContent='正在从 GitHub 同步…';
 try{
  const res=await api('catalog/sync',{});
  catalogInfo=res;
  const b=await api('bootstrap');policy=b.policy;savedSitePolicy=structuredClone(policy);
  await reload();
  toast(`已从 GitHub 同步最新映射与资料（更新 ${res.updated_files?.length||0} 份配置${res.new_icons?`、${res.new_icons} 个新图标`:''}）。`);
 }finally{btn.disabled=busy;btn.textContent=origin;}
});

function protectedReviewHtml(plan){
 const tasks=plan.overridden_tasks||[];if(!tasks.length)return '';
 return `<section class="protected-review"><strong>本次清理包含 ${tasks.length} 个受保护任务</strong><p>这是本工具的保护设置，不代表 PT 站 H&amp;R 规则；勾选下方可仅对本次清单放行。</p><details open><summary>查看受保护任务（${tasks.length}）</summary><div class="table-scroll"><table><tbody>${tasks.map(t=>`<tr><td>${taskSeedKindBadge(t)} ${esc(t.name)}</td><td title="${esc(t.reasons.join('；'))}">${t.reasons.map(r=>`<span class="ui-pill warn">${esc(compactProtectReason(r))}</span>`).join(' ')}</td></tr>`).join('')}</tbody></table></div></details><label class="switch-label"><input id="confirm-protected" type="checkbox">我确认本次清理上述受保护任务</label></section>`;
}
function unmeasuredReviewHtml(plan){
 const paths=plan.unmeasured_files||[];if(!paths.length)return '';
 const dirs=groupFileDirectories(paths.map(path=>({path}))).map(g=>g.path);
 return `<section class="protected-review"><strong>${paths.length} 个文件原属于未统计目录</strong><p>已按所选种子逐文件核对实际占用及保留任务引用；仅授权本次清单，不修改目录设置。</p><div class="scope-review-paths">${dirs.map(p=>`<code>${esc(p)}</code>`).join('')}</div><label class="switch-label"><input id="confirm-unmeasured" type="checkbox">我确认清理上述目录中本次列出的文件</label></section>`;
}
function canConfirmCleanup(plan,text,confirmed,scopeConfirmed=false){return text==='确认清理'&&(!(plan.overridden_tasks||[]).length||confirmed)&&(!(plan.unmeasured_files||[]).length||scopeConfirmed)&&Boolean(plan.hashes.length||plan.files.length);}
function renderReadyPreview(){$('#ready-preview').classList.toggle('hidden',!activePlan||busy||previewPending);}
function previewProgress(job){
 if(previewSession&&!previewSession.current())return;
 if(!previewSession){modal('正在生成清理预览',`<div class="preview-wait" role="status" aria-live="polite"><span class="spinner"></span><strong id="preview-stage"></strong><span id="preview-elapsed"></span><progress id="preview-progress" aria-label="清理预览步骤"></progress><p>核对任务引用与待删文件信息，完成后自动打开审核清单。预览不会删除任务或文件。</p><small id="preview-wait-note"></small></div>`,'preview-dialog');previewSession=dialogSession();}
 $('#preview-stage').textContent=job.message||'正在提交所选任务…';
 const seconds=Math.max(0,Math.floor(Date.now()/1000-job.started));
 $('#preview-elapsed').textContent=`已等待 ${seconds} 秒`;
 const bar=$('#preview-progress');if(job.total){bar.max=job.total;bar.value=job.done;}else bar.removeAttribute('value');
 $('#preview-wait-note').textContent=seconds>=15?'仍在处理当前步骤；NAS 文件较多或磁盘忙时会耗时更久。可关闭此窗口，顶部会继续显示进度。':'仅核对文件信息，不校验文件内容，也不扫描整个 NAS。';
}
async function pollPreview(job){
 const first=!previewPending;lastJobId=job.id;previewPending=true;
 if(job.status==='running'){
  if(!busy)setBusy(true);$('#job').classList.remove('hidden');$('#job-message').textContent=job.message;
  $('#job-number').textContent=`已等待 ${Math.max(0,Math.floor(Date.now()/1000-job.started))} 秒`;
  if(job.total){$('#job-progress').max=job.total;$('#job-progress').value=job.done;}else $('#job-progress').removeAttribute('value');
  if(first){previewSession=null;previewProgress(job);}else if(previewSession?.current())previewProgress(job);
  pollTimer=setTimeout(poll,1000);return;
 }
 try{
  if(job.status==='error')throw Error(job.message);
  const session=previewSession;activePlan=await api('plan/'+encodeURIComponent(job.result_id));
  if(!session||session.current())showPlan(activePlan);else toast('清理预览已就绪，可点击“查看审核清单”。');
 }catch(e){if(!previewSession||previewSession.current())modal('清理预览未完成',`<div class="info-box">${esc(e.message)}</div><p class="muted">没有执行删除，已选资源仍保留。关闭后可重试预览。</p>`);notice(e.message);}
 finally{previewPending=false;previewSession=null;lastJobId='';setBusy(false);renderReadyPreview();$('#job').classList.add('hidden');}
}
async function previewSelection(deleteFiles=$('#delete-task-files').checked,selection=null){
 if(siteRulesDirty())throw Error('站点规则尚未保存，请先保存或撤销修改，再生成清理预览。');
 if(previewPending)return;
 if(busy)throw Error('请等待当前操作完成');
 $('#delete-task-files').checked=deleteFiles;
 const requested={...(selection||{hashes:[...selected],orphan_paths:[...orphans]}),allow_protected:true,allow_unmeasured:deleteFiles,delete_task_files:deleteFiles,auto_sync:true};
 previewPending=true;previewSession=null;activePlan=null;renderReadyPreview();setBusy(true);notice('');
 previewProgress({started:Date.now()/1000,message:'正在提交所选任务…'});
 try{const job=await submitJobRequest('preview',requested);lastJobId=job.id;await poll();}
 catch(e){previewPending=false;setBusy(false);if(!previewSession||previewSession.current())modal('清理预览未完成',`<div class="info-box">${esc(e.message)}</div><p>没有执行删除，已选资源仍保留，可关闭后重试。</p>`);throw e;}
}
function showPlan(plan){
 $('#ready-preview').classList.add('hidden');
 modal('审核清理清单',previewHtml(plan));
 const session=dialogSession();let submitting=false;
 const button=$('#execute-button'),input=$('#execute-text');
 on('#export-plan','click',()=>download('清理预览-'+plan.id+'.json',plan));
 const allowed=()=>session.current()&&activePlan?.id===plan.id&&!busy&&!submitting&&canConfirmCleanup(plan,input.value,Boolean($('#confirm-protected')?.checked),Boolean($('#confirm-unmeasured')?.checked));
 const update=()=>{if(session.current())button.disabled=!allowed();};
 on('#execute-text','input',update);for(const id of ['confirm-protected','confirm-unmeasured'])if($('#'+id))on('#'+id,'change',update);
 on('#execute-button','click',async()=>{
  if(!allowed()){if(session.current()&&activePlan?.id!==plan.id){button.disabled=true;toast('清理清单已失效，请按当前选择重新预览。');}return;}
  const request={plan_id:plan.id,confirmation:input.value,confirm_protected:Boolean($('#confirm-protected')?.checked),confirm_unmeasured:Boolean($('#confirm-unmeasured')?.checked),auto_sync_disk:true};
  submitting=true;button.disabled=true;activePlan=null;jobResultView=backgroundView();setBusy(true);
  $('#job').classList.remove('hidden');$('#job-message').textContent='正在提交已审核清单…';$('#job-number').textContent='';$('#job-progress').removeAttribute('value');
  try{
   const job=await submitJobRequest('execute',request);session.close();clearCleanupSelection();renderSelection();lastJobId=job.id;await poll();
  }catch(e){
   session.close();
   if(e.status>=400&&e.status<500){setBusy(false);$('#job').classList.add('hidden');notice('清理请求未获准：'+e.message+'。请重新预览后审核。');}
   else{pendingExecution=plan.id;notice('执行回执未收到，正在只读核实是否已开始；不会重复提交删除。');await poll();}
  }finally{submitting=false;}
 });
}

on('#review-ready-plan','click',()=>{if(activePlan&&!busy&&!previewPending)showPlan(activePlan);else renderReadyPreview();});
on('#preview-button','click',()=>previewSelection());
on('#report-button','click',openHistory);
on('#view-ready-result','click',openReadyResult);
on('#dismiss-ready-result','click',()=>{readyResult=null;renderReadyResult();});
async function logout(){const r=await fetch('/auth/logout',{method:'POST',headers:{'X-Local-Token':token}});if(!r.ok)throw Error('退出失败，请刷新后重试');location.replace('/login');}
on('#logout-button','click',logout);
async function init(){try{const b=await api('bootstrap');token=b.token;accessMode=b.access?.mode||'local';catalogInfo=b.catalog||null;$('#logout-button').classList.toggle('hidden',b.access?.mode!=='password');$('#runtime-label').textContent=b.access?.mode==='password'?'登录保护已启用':'本机访问';policy=b.policy;savedSitePolicy=structuredClone(policy);fillSettings(b.connection);initUpdates(b.updates);showPage(location.hash.slice(1)||'overview');startConnectionHealth();const [sc]=await Promise.all([api('scope').catch(()=>null),reload(),loadHistoryStats()]);if(sc)scopeInfo=sc;await poll();appReady=true;}catch(e){notice('初始化失败：'+e.message);}}
bindCrossSeed();bindWorkspace();if(typeof bindSiteManager==='function')bindSiteManager();bindRowSelection();bindScopeEditor();bindAppearance();bindDiskMap();bindSettingsTools();if(typeof bindTorrentActions==='function')bindTorrentActions();if(typeof initShell==='function')initShell();
init();
