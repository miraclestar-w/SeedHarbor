'use strict';
let settingsImportPending=false;
const transferNames={stations:'保留站点与映射',profiles:'分级与官种归属',presets:'筛选方案',directories:'目录与路径映射'};
function preferenceDiffRows(changes){
 const labels={resource_keep_sites:'保留站点',sites:'站点设置',aliases:'Tracker 映射',defaults:'默认阈值',include_cross_seed:'复用做种设置',groups:'分级与排序',release_groups:'官种归属',scan_roots:'扫描目录',extra_roots:'附加目录',exclude_paths:'排除目录',path_maps:'路径映射'};
 const rows=[];
 for(const change of changes){
  if(change.section==='presets'){
   const before=new Map((change.before||[]).map(x=>[x.id,x]));
   for(const item of change.after||[]){const old=before.get(item.id);if(!old||JSON.stringify(old.filters)!==JSON.stringify(item.filters)||old.name!==item.name)rows.push({label:'方案 · '+item.name,before:old?.name||'新增',after:old?'更新筛选与排序':'导入方案'});}
  }else{
   const walk=(a,b,label,depth=0)=>{if(JSON.stringify(a)===JSON.stringify(b))return;if(depth<2&&a&&b&&!Array.isArray(a)&&typeof a==='object'&&typeof b==='object'){for(const key of new Set([...Object.keys(a),...Object.keys(b)]))walk(a[key],b[key],label+' / '+(labels[key]||key),depth+1);}else rows.push({label,before:a,after:b});};
   walk(change.before,change.after,transferNames[change.section]);
  }
 }
 return rows;
}
function transferValue(value){if(value===undefined)return '未设置';if(typeof value==='boolean')return value?'开启':'关闭';if(typeof value==='string')return value||'空';return JSON.stringify(value);}
async function openSettingsTransfer(){
 if(busy||settingsImportPending)throw Error('当前操作尚未结束，请稍后迁移配置。');
 modal('备份与迁移',`<p class="muted">用于换电脑或迁移 Docker。保留站点、手动分级、映射和方案可带走；连接账号、密码、缓存、历史和待删清单不会导出。</p><div class="actions"><button id="transfer-export" class="button primary">导出配置</button><label class="switch-label"><input id="transfer-export-paths" type="checkbox">包含设备目录与路径映射</label></div><p class="muted">配置文件可能含站点、备注和筛选内容，请仅分享给可信的人。</p><div class="transfer-import"><h3>导入配置</h3><input id="transfer-file" class="transfer-file" type="file" accept=".json,application/json" aria-label="选择配置 JSON 文件"><div id="transfer-sections" class="transfer-options"></div><p class="muted">同名标识合并更新；保留站点列表与目录设置按预览替换。目录默认不导入，导入也不会自动扫描。</p><button id="transfer-preview" class="button" disabled>预览导入差异</button><p id="transfer-error" class="form-error" role="alert"></p><div id="transfer-review"></div></div>`,'diagnostic-dialog');
 const revision=dialogRevision;let bundle=null,submitting=false,previewId=null,selectionRevision=0;
 const current=()=>$('#dialog').open&&dialogRevision===revision;
 on('#transfer-export','click',async()=>{const result=await api('settings/export?include_directories='+$('#transfer-export-paths').checked);download('seedharbor-settings.json',result);});
 on('#transfer-file','change',async e=>{
  const version=++selectionRevision;previewId=null;$('#transfer-review').innerHTML='';$('#transfer-sections').innerHTML='';$('#transfer-error').textContent='';$('#transfer-preview').disabled=true;bundle=null;
  const file=e.target.files?.[0];if(!file)return;if(file.size>2*1024*1024){$('#transfer-error').textContent='文件不能超过 2 MiB。';return;}
  try{const parsed=JSON.parse(await file.text());if(!current()||version!==selectionRevision)return;if(parsed?.format!=='seedharbor-settings'||parsed.version!==1)throw Error('请选择 SeedHarbor 导出的版本 1 配置。');bundle=parsed;
   $('#transfer-sections').innerHTML=Object.keys(transferNames).filter(k=>Object.hasOwn(bundle.sections||{},k)).map(k=>`<label><input type="checkbox" data-transfer-section="${k}" ${k==='directories'?'':'checked'}>${transferNames[k]}</label>`).join('');$('#transfer-preview').disabled=false;
  }catch(error){if(current()&&version===selectionRevision)$('#transfer-error').textContent=error.message;}
 });
 on('#transfer-sections','change',()=>{selectionRevision++;previewId=null;$('#transfer-review').innerHTML='';});
 on('#transfer-preview','click',async()=>{
  if(submitting||!bundle)return;submitting=true;$('#transfer-preview').disabled=true;$('#transfer-error').textContent='';$('#transfer-review').textContent='正在检查配置并比较差异…';
  const version=selectionRevision;
  try{const sections=$$('[data-transfer-section]:checked').map(x=>x.dataset.transferSection);const result=await api('settings/import/preview',{bundle,sections});if(!current()||version!==selectionRevision)return;previewId=result.id;
   const rows=preferenceDiffRows(result.changes);
   $('#transfer-review').innerHTML=rows.length?`<h3>${rows.length} 处变化</h3><div class="transfer-diff"><table><thead><tr><th>设置</th><th>当前</th><th>导入后</th></tr></thead><tbody>${rows.map(r=>`<tr><td>${esc(r.label)}</td><td>${esc(transferValue(r.before))}</td><td>${esc(transferValue(r.after))}</td></tr>`).join('')}</tbody></table></div>${result.directories_included?'<p class="warning-text">包含设备目录，请确认这些路径适用于当前文件主机。</p>':''}<div class="actions"><label>输入确认导入<input id="transfer-confirm" placeholder="确认导入" autocomplete="off"></label><button id="transfer-apply" class="button primary" disabled>确认导入</button></div>`:'<p class="info-box">没有需要修改的设置。</p>';
   if(rows.length){on('#transfer-confirm','input',()=>$('#transfer-apply').disabled=submitting||!previewId||$('#transfer-confirm').value!=='确认导入');on('#transfer-apply','click',async()=>{
    if(submitting||settingsImportPending||busy||!previewId||$('#transfer-confirm').value!=='确认导入')return;submitting=true;settingsImportPending=true;setBusy(true);$('#transfer-apply').disabled=true;$('#transfer-preview').disabled=true;$('#transfer-file').disabled=true;for(const input of $$('[data-transfer-section]'))input.disabled=true;
    let applied=false;
    try{const saved=await api('settings/import/apply',{id:previewId,confirmation:'确认导入'});applied=true;previewId=null;clearCleanupSelection();const bootstrap=await api('bootstrap');policy=bootstrap.policy;savedSitePolicy=structuredClone(policy);scopeDraft=null;scopeDirty=false;
     // Import excludes connection credentials: never replace an in-progress connection form.
     $('#path-maps').value=policy.path_maps.map(x=>x.from+' = '+x.to).join('\n');$('#site-aliases').value=Object.entries(policy.aliases).map(([a,b])=>a+' = '+b).join('\n');
     await reload();await loadCrossPresets();if(current())$('#dialog').close();toast(saved.message);}
    catch(error){const message=applied?'配置已导入，但页面刷新失败，请重新打开页面后继续：'+error.message:error.message;if(current())$('#transfer-error').textContent=message;else notice(message);}
    finally{submitting=false;settingsImportPending=false;setBusy(false);if(current()){$('#transfer-preview').disabled=!bundle;$('#transfer-file').disabled=false;for(const input of $$('[data-transfer-section]'))input.disabled=false;if($('#transfer-apply'))$('#transfer-apply').disabled=!previewId||$('#transfer-confirm').value!=='确认导入';}}
   });}
  }catch(error){if(current()&&version===selectionRevision){$('#transfer-review').innerHTML='';$('#transfer-error').textContent=error.message;}}
  finally{submitting=false;if(current())$('#transfer-preview').disabled=!bundle;}
 });
}
async function showDiagnostics(){
 modal('连接与目录诊断','<p class="muted" role="status">正在读取诊断结果…</p>','diagnostic-dialog');const session=dialogSession();let report;
 try{report=await api('diagnostics');}catch(error){if(session.current())modal('连接与目录诊断',`<p class="form-error">${esc(error.message)}</p>`,'diagnostic-dialog');return;}
 if(!session.current())return;if(!report){modal('连接与目录诊断','<p class="muted">暂无诊断结果，请从目录与连接页面运行诊断。</p>','diagnostic-dialog');return;}
 const services={qb:'qBittorrent',transmission:'Transmission',nas:'NAS / SSH',directories:'扫描目录'};
 modal('连接与目录诊断',`<p class="muted">检查于 ${esc(new Date(report.finished*1000).toLocaleString('zh-CN'))} · 使用已保存设置，仅检查接口和目录访问，不遍历文件。</p>${report.checks.map(row=>`<div class="tool-status-row"><strong>${services[row.service]||esc(row.service)}</strong><div><b class="${row.status==='online'?'tool-pass':'tool-fail'}">${row.status==='online'?'连接正常':row.status==='disabled'?'未启用':row.status==='unconfigured'?'未配置':'需要处理'}</b><p>${esc(row.detail)}</p>${row.action?`<small>${esc(row.action)}</small>`:''}</div></div>`).join('')}<h3>扫描目录</h3>${report.no_roots?'<p class="muted">还没有扫描范围。先读取任务明细，或手动添加实际目录。</p>':''}<div class="diagnostic-directories">${report.directories.map(row=>`<div class="tool-status-row"><span class="${row.code==='ok'?'tool-pass':'tool-fail'}">${row.code==='ok'?'可读取':'待处理'}</span><div><code class="path-value">${esc(row.path)}</code><p>${esc(row.detail)}</p><small>${esc(row.action)}</small></div></div>`).join('')||(!report.no_roots?'<p class="muted">SSH 环境未通过或目录检查未完成，请先处理上方问题。</p>':'')}</div>${report.omitted_directories?`<p class="muted">共 ${report.directory_count} 个目录，本次仅检查前 100 个。</p>`:''}<div class="actions"><button id="diagnostics-repeat" class="button">重新诊断</button><button id="diagnostics-export" class="button secondary">导出脱敏报告</button></div><p class="muted">报告仅含环境版本、状态代码和数量，不含地址、账号、目录、文件名或 tracker。</p>`,'diagnostic-dialog');
 const resultSession=dialogSession();on('#diagnostics-repeat','click',()=>launch('diagnostics',resultSession));
 on('#diagnostics-export','click',async()=>download('seedharbor-diagnostics.json',await api('diagnostics/export')));
}
function bindSettingsTools(){on('#settings-transfer-button','click',openSettingsTransfer);on('#diagnostics-button','click',()=>launch('diagnostics'));}
if(typeof module!=='undefined')module.exports={preferenceDiffRows,transferValue};
