'use strict';
let updateInfo=null,updateTimer=null,updateCheckTimer=null,updatePollInterval=null,updateDialogRevision=0,updateActionPending=false;
function updateView(info){
 const release=info?.release;
 return {available:info?.status==='available'&&Boolean(release),
  working:['checking','downloading','installing'].includes(info?.status),
  canInstall:Boolean(info?.can_install&&release?.installable&&info?.status==='available'),
  label:info?.status==='available'?`新版本 ${release?.version}`:`v${info?.version||'—'}`};
}
function showUpdateStatus(info){
 updateInfo=info;const view=updateView(info);
 for(const id of ['update-version','updates-button']){const node=$('#'+id);if(node){node.textContent=(id==='updates-button'?'软件更新 · ':'')+view.label;node.classList.toggle('update-available',view.available);}}
 const topBadge=$('#topbar-update-badge');
 if(topBadge){topBadge.classList.toggle('hidden',!view.available);if(view.available){topBadge.textContent='↑ '+view.label;topBadge.title=`发现 ${view.label}，点击查看更新内容并安装`;}}
 if(!$('#dialog').open||dialogRevision!==updateDialogRevision||!$('#update-message'))return;
 $('#update-message').textContent=info.message||'';
 $('#update-version-current').textContent='当前版本 '+info.version;
 $('#update-progress').classList.toggle('hidden',!view.working);
 $('#update-check').disabled=updateActionPending||view.working;
 $('#update-install').classList.toggle('hidden',!view.canInstall);
 $('#update-install').disabled=updateActionPending||busy||siteRulesDirty();
 $('#update-automatic').disabled=updateActionPending||view.working||!info.desktop;
 $('#update-prerelease').disabled=updateActionPending||view.working;
 $('#update-automatic').checked=info.auto_check;
 $('#update-prerelease').checked=info.prereleases;
 $('#update-release').href=info.release?.release_url||info.release_url;
 $('#update-notes').textContent=info.release?.notes||'';
 $('#update-notes-wrap').classList.toggle('hidden',!info.release?.notes);
 $('#update-install-note').textContent=info.can_install?'确认后下载并校验；扫描或清理期间不能安装。完成后自动重启，配置和历史保留。':info.desktop?'当前为源码桌面运行，请下载打包后的桌面版使用自动安装。':'Docker 请更新镜像后重建容器，保留数据卷；源码运行请更新源码和依赖。';
 if(info.release&&!info.release.installable&&info.can_install)$('#update-install-note').textContent='此版本缺少本机对应的桌面包或 SHA256 信息，暂不能自动安装。可打开发布页面查看。';
 const result=info.last_result;$('#update-last-result').textContent=result?.message||'';
}
async function refreshUpdates(){
 clearTimeout(updateTimer);if(updateActionPending)return;
 const request=latestRequest('updates');
 try{const info=await api('updates');if(!request.current())return;showUpdateStatus(info);if(updateView(info).working)updateTimer=setTimeout(refreshUpdates,1500);}
 catch(e){if(!request.current()||updateInfo?.status==='installing')return;toast('更新状态读取失败：'+e.message);}
}
async function updateAction(work){
 if(updateActionPending)return;
 updateActionPending=true;latestRequest('updates');clearTimeout(updateTimer);
 if(updateInfo)showUpdateStatus(updateInfo);
 try{return await work();}
 finally{updateActionPending=false;if(updateInfo){showUpdateStatus(updateInfo);if(updateView(updateInfo).working)updateTimer=setTimeout(refreshUpdates,1500);}}
}
async function checkUpdates(){
 clearTimeout(updateCheckTimer);if(updateView(updateInfo).working)return;
 return updateAction(async()=>showUpdateStatus(await api('updates/check',{})));
}
async function openUpdates(){
 clearTimeout(updateCheckTimer);
 modal('软件更新',`<div class="update-heading"><img src="/static/brand/logo-128.png" width="48" height="48" alt=""><div><strong>SeedHarbor · 泊种</strong><p id="update-version-current" class="muted"></p></div></div><p id="update-message" role="status">正在读取更新状态…</p><progress id="update-progress" class="hidden" aria-label="更新进度"></progress><div class="update-options"><label class="switch-label"><input id="update-automatic" type="checkbox">启动桌面应用时检查更新</label><label class="switch-label"><input id="update-prerelease" type="checkbox">接收测试版</label></div><p class="muted">仅向 GitHub 查询发布信息和下载程序，不发送连接、目录或做种数据。</p><div class="actions"><button id="update-check" class="button">检查更新</button><button id="update-install" class="button primary hidden">下载并安装</button><a id="update-release" class="text-button" target="_blank" rel="noopener noreferrer">发布页面 ↗</a></div><p id="update-install-note" class="muted"></p><p id="update-last-result" class="muted"></p><details id="update-notes-wrap" class="hidden"><summary>查看更新内容</summary><pre id="update-notes" class="update-notes"></pre></details>`,'update-dialog');
 updateDialogRevision=dialogRevision;if(updateInfo)showUpdateStatus(updateInfo);
 on('#update-check','click',checkUpdates);
 const preferences=()=>{const value={auto_check:$('#update-automatic').checked,prereleases:$('#update-prerelease').checked};return updateAction(async()=>showUpdateStatus(await api('updates/settings',value)));};
 on('#update-automatic','change',preferences);on('#update-prerelease','change',preferences);
 const session=dialogSession();
 on('#update-install','click',async()=>{
  if(!session.current()||updateActionPending)return;
  if(busy||siteRulesDirty())throw Error('请等待当前操作结束，并保存或撤销站点规则修改。');
  if(!updateView(updateInfo).canInstall||updateActionPending)return;
  const version=updateInfo.release.version;
  jobResultView=backgroundView();setBusy(true);
  try{
   await updateAction(async()=>{const job=await submitJobRequest('updates/install',{version,confirmation:'下载并安装'});lastJobId=job.id;});
  }catch(error){
   if(error.status>=400&&error.status<500){setBusy(false);jobResultView=null;}
   else{notice('安装请求回执未收到，正在检查更新状态；请勿重复安装。');await poll();}
   throw error;
  }
  await refreshUpdates();await poll();
 });
 await refreshUpdates();
}
function initUpdates(info){
 showUpdateStatus(info);
 on('#updates-button','click',openUpdates);on('#update-version','click',openUpdates);
 if($('#topbar-update-badge'))on('#topbar-update-badge','click',openUpdates);
 if(info?.auto_check){
  updateCheckTimer=setTimeout(()=>checkUpdates().catch(()=>{}),1200);
  if(!updatePollInterval)updatePollInterval=setInterval(()=>{if(updateInfo?.auto_check&&!updateActionPending&&!updateView(updateInfo).working&&!updateView(updateInfo).available)checkUpdates().catch(()=>{});},30*60*1000);
 }
}

if(typeof module!=='undefined')module.exports={updateView};
