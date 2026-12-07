'use strict';
let updateInfo=null,updateTimer=null,updateCheckTimer=null,updateDialogRevision=0;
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
 if(!$('#dialog').open||dialogRevision!==updateDialogRevision||!$('#update-message'))return;
 $('#update-message').textContent=info.message||'';
 $('#update-version-current').textContent='当前版本 '+info.version;
 $('#update-progress').classList.toggle('hidden',!view.working);
 $('#update-check').disabled=view.working;
 $('#update-install').classList.toggle('hidden',!view.canInstall);
 $('#update-install').disabled=busy||siteRulesDirty();
 $('#update-automatic').disabled=view.working||!info.desktop;
 $('#update-prerelease').disabled=view.working;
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
 clearTimeout(updateTimer);
 try{const info=await api('updates');showUpdateStatus(info);if(updateView(info).working)updateTimer=setTimeout(refreshUpdates,1500);}
 catch(e){if(updateInfo?.status==='installing')return;toast('更新状态读取失败：'+e.message);}
}
async function checkUpdates(){
 clearTimeout(updateCheckTimer);showUpdateStatus(await api('updates/check',{}));
 if(updateInfo.status==='checking')updateTimer=setTimeout(refreshUpdates,1000);
}
async function openUpdates(){
 clearTimeout(updateCheckTimer);
 const info=await api('updates');
 modal('软件更新',`<div class="update-heading"><img src="/static/brand/logo-128.png" width="48" height="48" alt=""><div><strong>SeedHarbor · 泊种</strong><p id="update-version-current" class="muted"></p></div></div><p id="update-message" role="status"></p><progress id="update-progress" class="hidden" aria-label="更新进度"></progress><div class="update-options"><label class="switch-label"><input id="update-automatic" type="checkbox">启动桌面应用时检查更新</label><label class="switch-label"><input id="update-prerelease" type="checkbox">接收测试版</label></div><p class="muted">仅向 GitHub 查询发布信息和下载程序，不发送连接、目录或做种数据。</p><div class="actions"><button id="update-check" class="button">检查更新</button><button id="update-install" class="button primary hidden">下载并安装</button><a id="update-release" class="text-button" target="_blank" rel="noopener noreferrer">发布页面 ↗</a></div><p id="update-install-note" class="muted"></p><p id="update-last-result" class="muted"></p><details id="update-notes-wrap" class="hidden"><summary>查看更新内容</summary><pre id="update-notes" class="update-notes"></pre></details>`,'update-dialog');
 updateDialogRevision=dialogRevision;showUpdateStatus(info);
 on('#update-check','click',checkUpdates);
 const preferences=async()=>{const result=await api('updates/settings',{auto_check:$('#update-automatic').checked,prereleases:$('#update-prerelease').checked});showUpdateStatus(result);};
 on('#update-automatic','change',preferences);on('#update-prerelease','change',preferences);
 on('#update-install','click',async()=>{
  if(busy||siteRulesDirty())throw Error('请等待当前操作结束，并保存或撤销站点规则修改。');
  const version=updateInfo?.release?.version;if(!version)return;
  $('#update-install').disabled=true;
  try{const job=await api('updates/install',{version,confirmation:'下载并安装'});lastJobId=job.id;setBusy(true);await refreshUpdates();await poll();}
  catch(e){showUpdateStatus(updateInfo);throw e;}
 });
 if(updateView(info).working)updateTimer=setTimeout(refreshUpdates,1000);
}
function initUpdates(info){
 showUpdateStatus(info);
 on('#updates-button','click',openUpdates);on('#update-version','click',openUpdates);
 if(info?.auto_check)updateCheckTimer=setTimeout(()=>checkUpdates().catch(()=>{}),1200);
}

if(typeof module!=='undefined')module.exports={updateView};
