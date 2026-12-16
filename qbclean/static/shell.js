'use strict';

const SIDEBAR_KEY='qbclean.sidebar';
const PERF_KEY='qbclean.performance';
const DRAWER_KINDS=new Set(['station-dialog','resource-tasks-dialog','bonus-rule-dialog','coverage-dialog']);

const PAGE_META={
 overview:{title:'总览',sub:'PT 玩家辅助工作台 · 双端下载器、魔力、空间与安全清理'},
 crossseed:{title:'清理',sub:'先清退非保留站，空间仍不足时再精简保留站'},
 sites:{title:'站点',sub:'查看各站占用、每小时魔力与保护规则'},
 'site-manager':{title:'站点管理',sub:'常用站点与主页'},
 disk:{title:'空间',sub:'按目录热力图查看真实物理占用'},
 client:{title:'下载器管理',sub:'统一管理 qBittorrent 与 Transmission 实时任务'},
 transfer:{title:'转种',sub:'qBittorrent → Transmission'},
 settings:{title:'设置',sub:'管理下载器、NAS、扫描路径、外观与更新'},
};

function applySidebarState(){
 try{
  const collapsed=localStorage.getItem(SIDEBAR_KEY)==='collapsed';
  if(collapsed)document.documentElement.dataset.sidebar='collapsed';
  else delete document.documentElement.dataset.sidebar;
  const btn=$('#sidebar-collapse-btn');
  if(btn)btn.setAttribute('aria-pressed',String(collapsed));
 }catch{}
}

function toggleSidebarCollapse(){
 const next=document.documentElement.dataset.sidebar==='collapsed'?'expanded':'collapsed';
 try{localStorage.setItem(SIDEBAR_KEY,next);}catch{}
 applySidebarState();
 if(typeof crossTableReady!=='undefined'&&crossTableReady&&typeof crossTable!=='undefined')setTimeout(()=>crossTable.redraw(true),260);
 if(typeof optTableReady!=='undefined'&&optTableReady&&typeof optTable!=='undefined')setTimeout(()=>optTable.redraw(true),260);
}

function applyPerformanceMode(){
 try{
  const enabled=localStorage.getItem(PERF_KEY)==='1';
  if(enabled)document.documentElement.dataset.performance='1';
  else delete document.documentElement.dataset.performance;
  const box=$('#settings-performance-mode');
  if(box)box.checked=enabled;
 }catch{}
}

function setPerformanceMode(enabled){
 try{localStorage.setItem(PERF_KEY,enabled?'1':'0');}catch{}
 applyPerformanceMode();
}

function updateTopbarTitle(name){
 const meta=PAGE_META[name]||PAGE_META.overview;
 const t=$('#topbar-page-title'),s=$('#topbar-page-sub');
 if(t)t.textContent=meta.title;
 if(s)s.textContent=meta.sub;
}

function syncTopbarHairline(pct,active){
 const bar=$('#topbar-hairline-bar');
 if(!bar)return;
 bar.style.width=active?`${Math.max(8,Math.min(100,Number(pct)||15))}%`:'0';
}

function isDrawerDialogKind(kind){
 return Boolean(kind&&String(kind).split(/\s+/).some(c=>DRAWER_KINDS.has(c)));
}

function renderOverviewRedesign(){
 const heroNum=$('#overview-hero-number'),heroSub=$('#overview-hero-sub'),heroBtn=$('#overview-hero-cta');
 if(heroNum&&heroSub&&heroBtn){
  const resources=data?.cross_seed?.resources||[];
  const kept=new Set(policy?.resource_keep_sites||[]);
  if(!data){
   heroNum.textContent='等待连接';
   heroSub.textContent='连接下载器并同步一次，即可查看可安全释放的空间与各站魔力。';
   heroBtn.textContent='去设置连接 →';
   heroBtn.dataset.heroAction='settings';
  }else if(!data.files_complete){
   heroNum.textContent='待扫描明细';
   heroSub.textContent=`已读取 ${number(data.summary?.tasks||0)} 个任务，扫描文件明细后即可计算去重可腾空间。`;
   heroBtn.textContent='立即扫描明细 →';
   heroBtn.dataset.heroAction='details';
  }else{
   const cleanable=resources.filter(g=>g.eligible&&!g.sites.some(s=>kept.has(s)));
   const reclaim=cleanable.reduce((sum,g)=>sum+(g.estimated_reclaim!=null?g.estimated_reclaim:(g.allocated||0)),0);
   const hasMeasured=cleanable.some(g=>g.estimated_reclaim!=null||g.allocated!=null);
   heroNum.textContent=hasMeasured?bytes(reclaim):`${number(cleanable.length)} 份`;
   heroSub.textContent=cleanable.length
    ?`来自 ${number(cleanable.length)} 份可安全清理资源${kept.size?` · 已保护 ${kept.size} 个保留站`:''}`
    :'当前保留站之外暂无可清理资源；可进入「保留站精简」按性价比腾盘。';
   heroBtn.textContent='开始清理 →';
   heroBtn.dataset.heroAction='crossseed';
  }
 }

 const bonusTotalEl=$('#overview-bonus-total'),bonusListEl=$('#overview-bonus-list');
 if(bonusTotalEl&&bonusListEl){
  const sites=(data?.sites||[]).filter(s=>visibleStorageSite(s)&&s.bonus&&Number(s.bonus.total_b)>0)
   .sort((a,b)=>(Number(b.bonus.total_b)||0)-(Number(a.bonus.total_b)||0));
  const total=sites.reduce((sum,s)=>sum+(Number(s.bonus.total_b)||0),0);
  bonusTotalEl.innerHTML=sites.length?`${total.toFixed(1)}<small>/h · ${sites.length} 个站点</small>`:'—<small>同步任务明细后显示</small>';
  const headHtml=sites.length?'<div class="bonus-overview-head"><span>站点</span><span>做种 / 体积</span><span>饱和度</span><span>占比</span><span>时魔</span></div>':'';
  bonusListEl.innerHTML=sites.length?(headHtml+sites.map(s=>{
   const sat=s.bonus.saturation_pct!=null?Math.max(0,Math.min(100,Number(s.bonus.saturation_pct)||0)):0;
   const satLabel=s.bonus.saturation_pct!=null?`${Math.round(sat)}%`:'—';
   const barCls=sat>=85?'high':sat>=50?'mid':'low';
   const amt=typeof siteAmount==='function'?siteAmount(s):null;
   const volText=amt!=null?bytes(amt):'—';
   const seedMeta=`${number(s.count||0)}种 · ${volText}`;
   return `<button type="button" class="bonus-overview-row" data-site-detail="${esc(s.id)}"><span class="bonus-overview-name" title="${esc(s.name)}">${esc(s.name)}</span><span class="bonus-overview-seed" title="${esc(seedMeta)}">${esc(seedMeta)}</span><progress class="bonus-sat-progress ${barCls}" max="100" value="${sat.toFixed(1)}" aria-label="${esc(s.name)} 饱和度 ${satLabel}"></progress><span class="bonus-overview-sat">${satLabel}</span><span class="bonus-overview-rate">${Number(s.bonus.total_b).toFixed(1)}/h</span></button>`;
  }).join('')):'<p class="muted">读取任务明细后自动按各站规则估算时魔与饱和度。</p>';
 }
 refreshOverviewInstances();
}

let _ovInstTimer=null;
function ensureOverviewLivePoll(){
 if(_ovInstTimer)return;
 _ovInstTimer=setInterval(()=>{
  if(typeof page!=='undefined'&&page==='overview'&&!document.hidden){
   refreshOverviewInstances(true);
  }
 },3000);
}
async function refreshOverviewInstances(force=false){
 const box=$('#overview-instances-grid');
 if(!box||typeof api!=='function')return;
 ensureOverviewLivePoll();
 if(!force&&!box.classList.contains('hidden')&&box.dataset.loaded==='1')return;
 try{
  const w=await api('widget/summary');
  const clients=w?.clients||[];
  if(!clients.length){box.classList.add('hidden');return;}
  box.dataset.loaded='1';
  const fmt=typeof formatSpeed==='function'?formatSpeed:(v=>`${number(v)} B/s`);
  const summaryCard=`<div class="qui-ov-inst-card total">
   <div class="qui-ov-inst-head"><span class="client-dl-badge all">ALL</span><strong>实时传输总览</strong><button type="button" class="text-button" data-ov-open-client="all">管理全部 →</button></div>
   <div class="qui-ov-inst-metrics">
    <div><span>总任务</span><strong>${number(w.total||0)}</strong></div>
    <div><span>上传速度</span><strong class="client-speed up">↑ ${fmt(w.upspeed)}</strong></div>
    <div><span>下载速度</span><strong class="client-speed dl">↓ ${fmt(w.dlspeed)}</strong></div>
    <div><span>站方死种</span><strong class="${w.dead?'ratio-bad':''}">${number(w.dead||0)}</strong></div>
   </div>
  </div>`;
  const clientCards=clients.map(c=>`<div class="qui-ov-inst-card">
   <div class="qui-ov-inst-head"><span class="client-dl-badge ${c.id==='qb'?'qb':'tr'}">${c.id==='qb'?'qB':'TR'}</span><strong>${esc(c.name)}</strong><span class="qui-ov-pill ${c.online?'ok':'err'}">${c.online?'在线':'离线'}</span><button type="button" class="text-button" data-ov-open-client="${esc(c.id)}">打开 →</button></div>
   <div class="qui-ov-inst-metrics">
    <div><span>任务数</span><strong>${number(c.count||0)}</strong></div>
    <div><span>上传</span><strong class="client-speed up">↑ ${fmt(c.upspeed)}</strong></div>
    <div><span>下载</span><strong class="client-speed dl">↓ ${fmt(c.dlspeed)}</strong></div>
    <div><span>限速模式</span><strong class="qui-ico-btn"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${c.alt_speed?'turtle':'rabbit'}"></use></svg><span>${c.alt_speed?'备用限速':'全速'}</span></strong></div>
   </div>
  </div>`).join('');
  box.innerHTML=summaryCard+clientCards;
  box.classList.remove('hidden');
  box.querySelectorAll('[data-ov-open-client]').forEach(btn=>btn.addEventListener('click',()=>{
   if(typeof openClientManager==='function')openClientManager(btn.dataset.ovOpenClient||'all');
  }));
 }catch{}
}

// ⌘K Command Palette
let cmdkItems=[],cmdkActiveIndex=0;

function buildCmdkItems(query){
 const q=query.trim().toLowerCase();
 const groups=[];
 const match=text=>!q||String(text||'').toLowerCase().includes(q);

 const navEntries=[
  {label:'总览',hint:'Overview',run:()=>showPage('overview')},
  {label:'清理 · 清退非保留站',hint:'Cleanup',run:()=>{showPage('crossseed');setCrossActiveTab('exclude');}},
  {label:'清理 · 保留站精简',hint:'Optimize Kept Sites',run:()=>{showPage('crossseed');setCrossActiveTab('optimize');}},
  {label:'清理 · 磁盘残留（未关联文件）',hint:'Orphan Files',run:()=>{showPage('disk');if(typeof setDiskView==='function')setDiskView('files');}},
  {label:'站点',hint:'Sites',run:()=>showPage('sites')},
  {label:'站点管理',hint:'Site Manager',run:()=>showPage('site-manager')},
  {label:'空间热力图',hint:'Space',run:()=>{showPage('disk');if(typeof setDiskView==='function')setDiskView('map');}},
  {label:'下载器管理 · 全部下载器',hint:'Torrents / Instances',run:()=>{if(typeof openClientManager==='function')openClientManager('all');}},
  {label:'下载器管理 · qBittorrent',hint:'qBittorrent',run:()=>{if(typeof openClientManager==='function')openClientManager('qb');}},
  {label:'下载器管理 · Transmission',hint:'Transmission',run:()=>{if(typeof openClientManager==='function')openClientManager('transmission');}},
  {label:'设置',hint:'Settings',run:()=>showPage('settings')},
 ].filter(x=>match(x.label+' '+x.hint));
 if(navEntries.length)groups.push({title:'跳转',items:navEntries});

 const actions=[
  {label:'同步下载器变化',hint:'Sync Downloader',run:()=>launch('refresh')},
  {label:'核对 NAS 变化',hint:'Scan NAS',run:()=>launch('disk')},
  {label:'添加种子 / 磁力链接',hint:'Add Torrent',run:()=>{if(typeof openAddTorrentModal==='function')openAddTorrentModal();}},
  {label:'qB → TR 安全转种迁移',hint:'Transfer qB to TR',run:()=>showPage('transfer')},
  {label:'Bark 通知推送设置',hint:'Bark Notifications',run:()=>{showPage('settings');document.querySelector('[data-settings-tab="notifications"]')?.click();}},
  {label:'切换深色 / 浅色主题',hint:'Toggle Theme',run:()=>{const cur=document.documentElement.dataset.theme==='light'?'dark':'light';if(typeof applyAppearance==='function')applyAppearance({theme:cur});}},
  {label:'切换语言（中 / EN）',hint:'Switch Language',run:()=>{if(typeof setLang==='function'&&typeof getLang==='function')setLang(getLang()==='en'?'zh-CN':'en');}},
  {label:'切换性能模式（关闭毛玻璃）',hint:'Performance Mode',run:()=>{const next=document.documentElement.dataset.performance!=='1';setPerformanceMode(next);toast(next?'已开启性能模式（关闭毛玻璃）':'已恢复毛玻璃效果');}},
  {label:'检查软件更新',hint:'Check Updates',run:()=>{if(typeof openUpdatesDialog==='function')openUpdatesDialog();}},
 ].filter(x=>match(x.label+' '+x.hint));
 if(actions.length)groups.push({title:'操作',items:actions});

 const siteMatches=(data?.sites||[]).filter(s=>visibleStorageSite(s)&&match([s.name,...(s.aka||[]),...(s.hosts||[])].join(' '))).slice(0,8)
  .map(s=>({label:s.name,hint:Number(s.bonus?.total_b)>0?`${Number(s.bonus.total_b).toFixed(1)}/h · ${number(s.count)} 任务`:`${number(s.count)} 任务`,run:()=>{showPage('sites');if(typeof openSiteDetail==='function')openSiteDetail(s.id);}}));
 if(siteMatches.length)groups.push({title:'站点',items:siteMatches});

 if(q.length>=2&&typeof crossResources==='function'){
  const resMatches=crossResources().filter(g=>g.search.includes(q)).slice(0,12)
   .map(g=>({label:g.title,hint:`${g.site_count} 站 · ${bytes(g.allocated||g.logical_size||0)}`,run:()=>{showPage('crossseed');openCrossGroup(g.id);}}));
  if(resMatches.length)groups.push({title:'资源',items:resMatches});
 }
 return groups;
}

function renderCmdkList(query=''){
 const list=$('#cmdk-list');if(!list)return;
 const groups=buildCmdkItems(query);
 cmdkItems=[];
 let html='';
 for(const grp of groups){
  html+=`<div class="cmdk-group-label">${esc(grp.title)}</div>`;
  for(const item of grp.items){
   const idx=cmdkItems.length;
   cmdkItems.push(item);
   html+=`<button type="button" class="cmdk-item${idx===0?' active':''}" data-cmdk-index="${idx}"><span>${esc(item.label)}</span><small>${esc(item.hint||'')}</small></button>`;
  }
 }
 cmdkActiveIndex=0;
 list.innerHTML=html||'<div class="empty command-empty">没有匹配的页面、站点或资源</div>';
}

function openCmdk(){
 const dlg=$('#cmdk-dialog');if(!dlg)return;
 const input=$('#cmdk-input');
 if(input)input.value='';
 renderCmdkList('');
 if(!dlg.open)dlg.showModal();
 input?.focus();
}

function initShell(){
 applySidebarState();
 applyPerformanceMode();
 on('#sidebar-collapse-btn','click',toggleSidebarCollapse);
 on('#cmdk-trigger','click',openCmdk);
 on('#overview-hero-cta','click',e=>{
  const act=e.currentTarget.dataset.heroAction;
  if(act==='settings')showPage('settings');
  else if(act==='details')launch('details');
  else showPage('crossseed');
 });
 on('#overview-bonus-list','click',e=>{
  const btn=e.target.closest('[data-site-detail]');
  if(btn&&typeof openSiteDetail==='function')openSiteDetail(btn.dataset.siteDetail);
 });
 const perfBox=$('#settings-performance-mode');
 if(perfBox)perfBox.addEventListener('change',e=>setPerformanceMode(e.target.checked));

 const dlg=$('#cmdk-dialog'),input=$('#cmdk-input'),list=$('#cmdk-list');
 if(dlg&&input&&list){
  dlg.addEventListener('click',e=>{if(e.target===dlg)dlg.close();});
  input.addEventListener('input',e=>renderCmdkList(e.target.value));
  input.addEventListener('keydown',e=>{
   if(e.key==='ArrowDown'||e.key==='ArrowUp'){
    e.preventDefault();
    if(!cmdkItems.length)return;
    cmdkActiveIndex=(cmdkActiveIndex+(e.key==='ArrowDown'?1:-1)+cmdkItems.length)%cmdkItems.length;
    for(const el of $$('#cmdk-list .cmdk-item'))el.classList.toggle('active',Number(el.dataset.cmdkIndex)===cmdkActiveIndex);
    list.querySelector('.cmdk-item.active')?.scrollIntoView({block:'nearest'});
   }else if(e.key==='Enter'){
    e.preventDefault();
    const chosen=cmdkItems[cmdkActiveIndex];
    if(chosen){dlg.close();chosen.run();}
   }
  });
  list.addEventListener('click',e=>{
   const btn=e.target.closest('[data-cmdk-index]');
   if(!btn)return;
   const chosen=cmdkItems[Number(btn.dataset.cmdkIndex)];
   if(chosen){dlg.close();chosen.run();}
  });
 }

 document.addEventListener('keydown',e=>{
  if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
   e.preventDefault();
   if(dlg?.open)dlg.close();else openCmdk();
  }
 });
 initExtraConnectionEvents();
}

// Multi-Downloader & Multi-SSH Host Management
let extraDlDraft=[],extraSshDraft=[];

function renderExtraConnections(connection){
 extraDlDraft=(connection?.extra_downloaders||[]).map(d=>({...d,password:''}));
 extraSshDraft=(connection?.extra_ssh_hosts||[]).map(h=>({...h,password:''}));
 drawExtraConnectionCards();
}

function nextExtraId(prefix,list){
 let n=2;
 const used=new Set(list.map(x=>x.id));
 while(used.has(`${prefix}-${n}`))n++;
 return `${prefix}-${n}`;
}

function drawExtraConnectionCards(){
 const box=$('#extra-connection-cards');if(!box)return;
 const dlHtml=extraDlDraft.map((d,idx)=>`<article class="panel connection-card" data-extra-dl="${idx}">
  <div class="connection-card-heading"><span class="service-icon ${d.kind==='transmission'?'tr':'qb'}"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${d.kind==='transmission'?'dl-tr':'dl-qb'}"></use></svg></span><div><h2 data-extra-dl-title>${esc(d.name||(d.kind==='transmission'?'Transmission':'qBittorrent')+' · '+d.id)}</h2><span class="settings-status">${d.enabled?'已启用':'已停用'}</span></div><button type="button" class="text-button connection-remove" data-remove-extra-dl="${idx}">移除</button></div>
  <div class="form-grid">
   <label>显示名称<input data-dl-field="name" value="${esc(d.name||'')}" placeholder="例如：客厅 qB / 盒子 TR"></label>
   <label class="switch-label host-toggle"><input type="checkbox" data-dl-field="enabled" ${d.enabled?'checked':''}>参与同步与统计</label>
   <label class="wide">管理地址<input data-dl-field="url" type="url" value="${esc(d.url||'')}" placeholder="${d.kind==='transmission'?'http://NAS:9091/transmission/rpc':'http://NAS:8080'}"></label>
   <label>用户名<input data-dl-field="username" value="${esc(d.username||'')}" placeholder="免登录时留空"></label>
   <label>密码<input data-dl-field="password" type="password" value="${esc(d.password||'')}" placeholder="留空保留当前密码"></label>
  </div>
  <div class="connection-card-actions"><button type="button" class="button primary" data-save-extra>保存</button><button type="button" class="button secondary" data-test-extra-dl="${idx}">测试连接</button></div>
 </article>`).join('');
 const sshHtml=extraSshDraft.map((h,idx)=>`<article class="panel connection-card" data-extra-ssh="${idx}">
  <div class="connection-card-heading"><span class="service-icon nas"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#server"></use></svg></span><div><h2 data-extra-ssh-title>${esc(h.name||'SSH 主机 · '+h.id)}</h2><span class="settings-status">${h.enabled?'已保存':'已停用'}</span></div><button type="button" class="text-button connection-remove" data-remove-extra-ssh="${idx}">移除</button></div>
  <div class="form-grid">
   <label>主机名称<input data-ssh-field="name" value="${esc(h.name||'')}" placeholder="例如：备用 NAS / 矿渣主机"></label>
   <label class="switch-label host-toggle"><input type="checkbox" data-ssh-field="enabled" ${h.enabled?'checked':''}>启用</label>
   <label>主机<input data-ssh-field="host" value="${esc(h.host||'')}" placeholder="IP 或主机名"></label>
   <label>端口<input data-ssh-field="port" type="number" min="1" max="65535" value="${esc(h.port||22)}"></label>
   <label>用户名<input data-ssh-field="username" value="${esc(h.username||'')}"></label>
   <label>密码<input data-ssh-field="password" type="password" value="${esc(h.password||'')}" placeholder="留空保留当前密码"></label>
  </div>
  <div class="connection-card-actions"><button type="button" class="button primary" data-save-extra>保存</button><button type="button" class="button secondary" data-test-extra-ssh="${idx}">测试 SSH</button><button type="button" class="text-button" data-promote-extra-ssh="${idx}">设为主扫描 NAS</button></div>
 </article>`).join('');
 box.innerHTML=(dlHtml+sshHtml)||'<p class="muted extra-host-empty">暂无额外的下载器或 SSH 主机。</p>';
 if(typeof renderConnectionHealth==='function')renderConnectionHealth();
}

function syncDraftsFromDom(){
 for(const card of $$('#extra-connection-cards [data-extra-dl]')){
  const idx=Number(card.dataset.extraDl),d=extraDlDraft[idx];if(!d)continue;
  for(const el of card.querySelectorAll('[data-dl-field]')){
   const f=el.dataset.dlField;
   d[f]=el.type==='checkbox'?el.checked:el.value.trim();
  }
 }
 for(const card of $$('#extra-connection-cards [data-extra-ssh]')){
  const idx=Number(card.dataset.extraSsh),h=extraSshDraft[idx];if(!h)continue;
  for(const el of card.querySelectorAll('[data-ssh-field]')){
   const f=el.dataset.sshField;
   h[f]=el.type==='checkbox'?el.checked:f==='port'?Number(el.value||22):el.value.trim();
  }
 }
}

function collectExtraConnections(){
 syncDraftsFromDom();
 return {
  extra_downloaders:extraDlDraft.map(d=>({id:d.id,kind:d.kind,name:d.name||'',enabled:Boolean(d.enabled),url:d.url||'',username:d.username||'',password:d.password||''})),
  extra_ssh_hosts:extraSshDraft.map(h=>({id:h.id,name:h.name||'',enabled:Boolean(h.enabled),host:h.host||'',port:Number(h.port||22),username:h.username||'',password:h.password||'',key:h.key||'',fingerprint:h.fingerprint||'',python:h.python||'auto'})),
 };
}

function initExtraConnectionEvents(){
 on('#connection-form','input',e=>{
  if(e.target.matches('[name="qb_name"],[name="transmission_name"],[name="ssh_name"]')){
   if(typeof syncConnectionCardTitles==='function')syncConnectionCardTitles();
   if(typeof renderConnectionHealth==='function')renderConnectionHealth();
  }else if(e.target.matches('[data-dl-field="name"],[data-ssh-field="name"]')){
   syncDraftsFromDom();
   const card=e.target.closest('.connection-card');
   const h2=card?.querySelector('[data-extra-dl-title],[data-extra-ssh-title]');
   if(h2)h2.textContent=e.target.value.trim()||h2.textContent;
   if(typeof renderConnectionHealth==='function')renderConnectionHealth();
  }
 });
 on('.extra-connections-block','click',e=>{
  const add=e.target.closest('[data-add-extra]');
  if(add){
   syncDraftsFromDom();
   const kind=add.dataset.addExtra;
   if(kind==='ssh'){
    const id=nextExtraId('nas',extraSshDraft);
    extraSshDraft.push({id,name:`SSH 主机 ${extraSshDraft.length+2}`,enabled:true,host:'',port:22,username:'',password:'',key:'',fingerprint:'',python:'auto'});
   }else{
    const id=nextExtraId(kind==='transmission'?'tr':'qb',extraDlDraft);
    extraDlDraft.push({id,kind,name:`${kind==='transmission'?'Transmission':'qBittorrent'} ${extraDlDraft.length+2}`,enabled:true,url:'',username:'',password:''});
   }
   drawExtraConnectionCards();
   return;
  }
  const rmDl=e.target.closest('[data-remove-extra-dl]');
  if(rmDl){syncDraftsFromDom();extraDlDraft.splice(Number(rmDl.dataset.removeExtraDl),1);drawExtraConnectionCards();return connectionAction(async()=>toast('已移除扩展下载器。'));}
  const rmSsh=e.target.closest('[data-remove-extra-ssh]');
  if(rmSsh){syncDraftsFromDom();extraSshDraft.splice(Number(rmSsh.dataset.removeExtraSsh),1);drawExtraConnectionCards();return connectionAction(async()=>toast('已移除扩展 SSH 主机。'));}
  if(e.target.closest('[data-save-extra]'))return connectionAction(async()=>toast('扩展连接已保存。'));
  const testDl=e.target.closest('[data-test-extra-dl]');
  if(testDl){
   const idx=Number(testDl.dataset.testExtraDl);
   return connectionAction(async()=>{
    const d=extraDlDraft[idx];
    const r=await api('connection/test-extra',{id:d.id});
    toast(`连接成功：${d.name||d.id}（${r.version}）`);
   });
  }
  const testSsh=e.target.closest('[data-test-extra-ssh]');
  if(testSsh){
   const idx=Number(testSsh.dataset.testExtraSsh);
   return connectionAction(async()=>{
    const h=extraSshDraft[idx];
    const r=await api('ssh/test?host_id='+encodeURIComponent(h.id),{});
    toast(`SSH 连接成功：${h.name||h.host}（${r.system||r.platform||'OK'}）`);
   });
  }
  const promote=e.target.closest('[data-promote-extra-ssh]');
  if(promote){
   syncDraftsFromDom();
   const h=extraSshDraft[Number(promote.dataset.promoteExtraSsh)];
   const form=$('#connection-form');
   if(h&&form){
    form.elements.ssh_enabled.checked=true;
    form.elements.ssh_host.value=h.host||'';
    form.elements.ssh_port.value=String(h.port||22);
    form.elements.ssh_username.value=h.username||'';
    if(h.password)form.elements.ssh_password.value=h.password;
    form.elements.ssh_fingerprint.value=h.fingerprint||'';
    renderConnectionOptions();
    return connectionAction(async()=>toast(`已将「${h.name||h.host}」设为主扫描 NAS。`));
   }
  }
 });
 on('#sidebar-instances','click',e=>{
  const openBtn=e.target.closest('[data-instance-open]');
  if(openBtn&&typeof openClientManager==='function'){
   e.preventDefault();
   openClientManager(openBtn.dataset.instanceOpen||'all');
   return;
  }
  const btn=e.target.closest('[data-instance-check]');
  if(btn&&typeof checkConnections==='function'){
   e.preventDefault();
   checkConnections(true,btn.dataset.instanceCheck||'');
  }
 });
}
