'use strict';
const historyStatus={done:['已完成','success'],error:['已停止','warning'],running:['执行中',''],interrupted:['意外中断','warning'],unknown:['结果待核实','warning']};
const historyTime=t=>t?new Date(t*1000).toLocaleString('zh-CN',{hour12:false}):'时间未记录';
function lifetimeCapacity(value){
 const text=bytes(value),parts=text.match(/^([\d,]+)(\.\d+)? (\S+)$/);
 if(!parts)return esc(text);
 return `<span class="lifetime-integer">${esc(parts[1])}</span><span class="lifetime-fraction">${esc(parts[2]||'')}</span> <span class="lifetime-unit">${esc(parts[3])}</span>`;
}
async function loadHistoryStats(){
 const request=latestRequest('history-stats');
 try{const s=await api('history/stats');if(!request.current())return;$('#lifetime-stats').innerHTML=`<span>累计清理</span><strong class="${capacityClass(s.estimated_reclaim)}">${s.unknown_space_records&&s.estimated_reclaim===0?'<span class="lifetime-unknown">未完整记录</span>':lifetimeCapacity(s.estimated_reclaim)}</strong><small title="按确认删除文件的占用块估算，实际可用空间受快照等影响；删除历史明细不会减少累计统计。">预计释放${s.unknown_space_records?' · '+s.unknown_space_records+' 次大小未记录':''}</small><div><span>种子任务 <b class="metric-tasks">${number(s.removed_tasks)}</b></span><span>文件 <b class="metric-files">${number(s.deleted_files)}</b></span></div>`;}catch(e){if(!request.current())return;$('#lifetime-stats').innerHTML='<span>累计统计暂不可用</span>';}
}
let historyItems=[],transferHistoryItems=[],historyTab='cleanup',historyQuery='',historyState='all';
async function openHistory(reset=true){
 modal('历史记录','<p class="muted" role="status">正在读取本地记录…</p>','history-dialog');const revision=dialogRevision;
 try{
  const [items,trRes]=await Promise.all([api('history'),api('transfer/history').catch(()=>({records:[]}))]);
  if(!$('#dialog').open||revision!==dialogRevision)return;
  historyItems=items||[];
  transferHistoryItems=trRes?.records||[];
 }catch(e){if($('#dialog').open&&revision===dialogRevision)modal('历史记录',`<p class="form-error">${esc(e.message)}</p>`,'history-dialog');return;}
 if(reset){historyQuery='';historyState='all';}
 modal('历史记录',`<div id="history-kind-tabs" class="filter-tabs" role="tablist"><button type="button" role="tab" data-history-tab="cleanup" class="${historyTab==='cleanup'?'active':''}">清理记录 (${number(historyItems.length)})</button><button type="button" role="tab" data-history-tab="transfer" class="${historyTab==='transfer'?'active':''}">转种记录 (${number(transferHistoryItems.length)})</button></div><div id="history-cleanup-controls" class="${historyTab==='cleanup'?'':'hidden'}"><p class="muted">查看每次实际清理的结果。记录保存在运行服务的设备上。</p><div class="history-controls"><input id="history-search" type="search" aria-label="搜索历史记录" placeholder="搜索日期或中断原因"><select id="history-state" aria-label="筛选执行状态"><option value="all">全部状态</option><option value="done">已完成</option><option value="error">已停止 / 中断</option></select></div><div class="history-result-summary"><span id="history-count" role="status" aria-live="polite"></span><span>点击记录查看明细</span></div></div><div id="history-list" class="history-list"></div>`, 'history-dialog');
 $('#history-search').value=historyQuery;$('#history-state').value=historyState;renderHistoryList();
 $$('[data-history-tab]').forEach(btn=>btn.addEventListener('click',()=>{historyTab=btn.dataset.historyTab;$$('[data-history-tab]').forEach(b=>b.classList.toggle('active',b===btn));$('#history-cleanup-controls')?.classList.toggle('hidden',historyTab!=='cleanup');renderHistoryList();}));
 on('#history-search','input',e=>{historyQuery=e.target.value.trim().toLowerCase();renderHistoryList();});
 on('#history-state','change',e=>{historyState=e.target.value;renderHistoryList();});
 on('#history-list','click',e=>{const b=e.target.closest('[data-history-id]');if(b)return openHistoryDetail(b.dataset.historyId);});
}
function filterHistoryRows(items,state,query){return items.filter(r=>(state==='all'||(state==='error'?['error','interrupted','unknown'].includes(r.status):r.status===state))&&(!query||[historyTime(r.started),r.error].join(' ').toLowerCase().includes(query)));}
function renderHistoryList(){
 if(historyTab==='transfer'){
  const modeLabel={delete_source:'全自动（启 TR 并删 qB）',pause_source:'暂停 qB 启 TR',verify_only:'仅校验不启停'};
  $('#history-list').innerHTML=transferHistoryItems.map(r=>{
   const s=r.summary||{};
   const hasErr=(s.verify_failed||0)+(s.error||0)>0;
   const badge=r.cancelled?['已中断','warning']:hasErr?['有失败项','warning']:['已完成','success'];
   const cb=r.counts_before,ca=r.counts_after;
   let diffHtml='';
   if(cb&&ca){
    const qDelta=ca.source-cb.source,tDelta=ca.target-cb.target;
    const fmtD=d=>d>0?`+${d}`:d<0?`${d}`:'0';
    const expectedQ=r.switch_mode==='delete_source'?-(s.ok||0):0;
    const expectedT=(s.ok||0)+(s.verify_failed||0);
    const matched=(qDelta===expectedQ&&tDelta===expectedT);
    diffHtml=`<span class="history-metrics"><span>qB：<b>${number(cb.source)}</b> → <b>${number(ca.source)}</b> (${fmtD(qDelta)})</span><span>TR：<b>${number(cb.target)}</b> → <b>${number(ca.target)}</b> (${fmtD(tDelta)})</span><span class="tag ${matched?'success':'warning'}">${matched?'双端数量一致':'数量有外部变化'}</span></span>`;
   }
   const rows=(r.items||[]).map(it=>`<div class="transfer-hist-item"><strong>${esc(it.name)}</strong><small>${esc(it.message||it.status)}</small></div>`).join('');
   return `<details class="history-entry transfer-history-entry"><summary><span class="history-entry-top"><strong>${historyTime(r.started_at)}</strong><span class="tag ${badge[1]}">${badge[0]}</span></span><span class="history-metrics"><span>成功 <b>${number(s.ok)}</b></span><span>跳过 <b>${number(s.skip)}</b></span><span>失败 <b>${number((s.verify_failed||0)+(s.error||0))}</b></span><span>${esc(modeLabel[r.switch_mode]||r.switch_mode||'')}</span></span>${diffHtml}</summary><div class="transfer-hist-items">${rows||'<div class="muted">无明细</div>'}</div></details>`;
  }).join('')||'<div class="empty">还没有转种记录。</div>';
  return;
 }
 const rows=filterHistoryRows(historyItems,historyState,historyQuery);
 $('#history-count').textContent=historyQuery||historyState!=='all'?`找到 ${number(rows.length)} 条 / 共 ${number(historyItems.length)} 条`:`共 ${number(historyItems.length)} 条记录`;
 $('#history-list').innerHTML=rows.map(r=>{const [label,tone]=historyStatus[r.status]||['未知',''];return `<button class="history-entry" data-history-id="${esc(r.id)}"><span class="history-entry-top"><strong>${historyTime(r.started)}</strong><span class="tag ${tone}">${label}</span></span><span class="history-metrics"><span><b class="metric-tasks">${number(r.removed_tasks)}</b> 个任务</span><span><b class="metric-files">${number(r.deleted_files)}</b> 个文件</span><span><b class="metric-trackers">${number(r.removed_directories)}</b> 个空目录</span></span>${r.pending||r.pending_metadata?`<span class="history-error">${number(r.pending)} 项结果待核实 · ${number(r.pending_metadata)} 个关联路径待更新</span>`:''}${r.error?`<span class="history-error">${esc(r.error)}</span>`:''}<span class="history-entry-bottom">${r.skipped+r.kept_directories?`跳过 / 保留 ${number(r.skipped+r.kept_directories)} 项 · `:''}查看明细 →</span></button>`;}).join('')||'<div class="empty">没有符合条件的清理记录。</div>';
}
async function openHistoryDetail(id){
 modal('清理详情','<p class="muted" role="status">正在读取清理结果…</p>','history-dialog');const revision=dialogRevision;let r;
 try{r=await api('history/'+encodeURIComponent(id));if(!$('#dialog').open||revision!==dialogRevision)return;}catch(e){if($('#dialog').open&&revision===dialogRevision)modal('清理详情',`<p class="form-error">${esc(e.message)}</p>`,'history-dialog');return;}
 const s=r.summary,[label,tone]=historyStatus[s.status]||['未知',''];
 const total=(done,planned)=>planned==null?number(done):`${number(done)} <small>/ ${number(planned)}</small>`;
 const section=(title,rows,html)=>rows.length?`<details class="history-section"><summary>${title} <b>${number(rows.length)}</b></summary><div class="history-detail-list">${rows.map(html).join('')}</div></details>`:'';
 modal('清理详情',`<div class="history-detail-heading"><button id="history-back" class="text-button">← 全部历史</button><span class="tag ${tone}">${label}</span><span>${historyTime(s.started)}</span></div><div class="history-detail-stats"><div>移除任务<strong class="metric-tasks">${total(s.removed_tasks,r.planned.tasks)}</strong></div><div>删除文件<strong class="metric-files">${total(s.deleted_files,r.planned.files)}</strong></div><div>删除空目录<strong class="metric-trackers">${total(s.removed_directories,r.planned.directories)}</strong></div><div>已删文件大小<strong class="${capacityClass(r.deleted_bytes)}">${r.deleted_bytes==null?'未记录':bytes(r.deleted_bytes)}</strong></div></div><p class="muted">数字为已完成 / 计划数量；文件大小为逻辑大小，实际磁盘释放量可能不同。${s.finished?'耗时 '+Math.max(0,Math.round(s.finished-s.started))+' 秒。':''}</p>${s.error?`<div class="info-box history-error"><strong>停止原因</strong><p>${esc(s.error)}</p><span>已确认完成的项目见下方；通信中断的项目以核对结果为准，本工具不会自动重试删除。</span></div>`:''}
 ${s.pending||s.pending_metadata?`<div class="info-box"><strong>有 ${number(s.pending)} 项结果待核实</strong><p>删除回执未完整收到。仅核对这些任务、文件和关联硬链接，不再执行删除；确认前暂停新清理。</p><button id="history-reconcile" class="button primary">核对结果</button></div>`:''}
 ${historySpace(r)}
 ${Object.keys(r.recovery_paths||{}).length?`<div class="info-box history-error"><strong>暂存文件需要检查，未计为释放空间</strong><p>请在文件主机上检查以下位置。若存在 entry，请将它恢复到原路径；原路径已有内容时不要覆盖，可改名保留两份。确认内容已保留后，仅移除空暂存目录，再点“核对结果”。本工具不会自动继续删除。</p><div class="history-detail-list">${Object.entries(r.recovery_paths).map(([path,staged])=>`<div><small>原路径</small><strong class="path-value">${esc(path)}</strong><small>暂存目录</small><strong class="path-value">${esc(staged)}</strong></div>`).join('')}</div></div>`:''}
 ${section('未完成的任务',r.not_completed?.tasks||[],t=>`<div><strong>${esc(t.name)}</strong><small>未计为完成；不会自动重试删除</small></div>`)}
 ${section('未完成的文件',r.not_completed?.files||[],path=>`<div class="path-value">${esc(path)}</div>`)}
 ${section('结果待核实',(r.unresolved||[]).flatMap(op=>op.items.map(path=>({path,kind:op.kind}))),x=>`<div><strong>${esc({tasks:'任务',files:'文件',directories:'目录'}[x.kind])}</strong><small class="path-value">${esc(x.path)}</small></div>`)}
 ${section('已移除任务',r.removed_tasks,t=>`<div><strong>${esc(t.name)}</strong><small>${esc(t.downloader)} · ${esc((t.sites||[]).map(siteName).join(' / '))}</small></div>`)}
 ${section('已删除文件',r.deleted_files,f=>`<div><strong>${esc(f.path.split('/').pop())}</strong><small class="path-value">${esc(f.path)}</small><span class="${capacityClass(f.size)}">${f.size==null?'大小未记录':bytes(f.size)}</span></div>`)}
 ${section('已删除空目录',r.removed_directories,p=>`<div class="path-value">${esc(p)}</div>`)}
 ${section('跳过 / 保留的项目',[...r.skipped,...r.kept_directories],x=>`<div><strong class="path-value">${esc(x.path)}</strong><small class="warning-text">${esc(x.reason)}</small></div>`)}
 ${r.reconciliation?`<p class="muted">操作结果核对：${r.reconciliation.status==='done'?'已核对当前状态；未继续执行删除':'尚有无法确认的项目'}</p>`:''}
 ${r.auto_sync?`<p class="muted">清理后自动同步：${r.auto_sync.status==='done'?'已完成，任务列表已更新':esc(r.auto_sync.message||'未完成，请检查下载器连接')}</p>`:''}
 ${r.reference_check?`<p class="muted">执行前核对 ${number(r.reference_check.current_tasks)} 个当前任务；补读 ${number(r.reference_check.reread_tasks)} 个相关任务，复用 ${number(r.reference_check.reused_tasks)} 个缓存清单。</p>`:''}<div class="actions"><button id="history-export" class="button secondary">导出记录 JSON</button><button id="history-delete" class="text-button">删除这条记录</button></div>`, 'history-dialog');
 const session=dialogSession();
 if(s.pending||s.pending_metadata){$('#history-delete').disabled=true;on('#history-reconcile','click',()=>launch('history/'+encodeURIComponent(id)+'/reconcile',session));}
 on('#history-verify','click',()=>launch('history/'+encodeURIComponent(id)+'/verify',session,true));
 on('#history-back','click',()=>openHistory(false));on('#history-export','click',()=>download('清理记录-'+id+'.json',r.raw));
 on('#history-delete','click',()=>{modal('删除历史记录',`<p>删除 ${historyTime(s.started)} 的清理记录及本机审核清单？</p><p class="muted">累计清理统计保留。此操作不会恢复或再次删除 NAS 文件。</p><div class="actions"><button id="history-delete-confirm" class="button primary">确认删除记录</button><button id="history-delete-cancel" class="button secondary">取消</button></div>`);on('#history-delete-cancel','click',()=>openHistoryDetail(id));on('#history-delete-confirm','click',dialogAction('#history-delete-confirm',async session=>{await api('history/'+encodeURIComponent(id),undefined,'DELETE');await loadHistoryStats();if(session.current())await openHistory(false);toast('历史明细已删除，累计统计保留。');},'history-delete:'+id));});
}

function signedSpace(value){return value==null?'无法比较':`${value>0?'+':value<0?'−':''}${bytes(Math.abs(value))}`;}
function historySpace(r){
 const space=r.space||{},volumes=space.volumes||[],hasCompleted=Boolean(r.summary.removed_tasks||r.summary.deleted_files||r.summary.removed_directories);
 return `<section class="history-space"><h3>空间与结果核实</h3><div class="history-space-metrics"><div><span>原计划预计释放</span><strong>${r.planned_reclaim==null?'未记录':bytes(r.planned_reclaim)}</strong></div><div><span>已删文件预计释放</span><strong>${r.estimated_reclaim==null?'未记录':bytes(r.estimated_reclaim)}</strong></div><div><span>磁盘可用空间净变化</span><strong>${signedSpace(space.net_change)}</strong></div></div>${volumes.length?`<div class="table-scroll"><table><thead><tr><th>文件系统 / 采样路径</th><th>清理前可用</th><th>最近可用</th><th>净变化</th></tr></thead><tbody>${volumes.map(v=>`<tr><td><code>${esc(v.path)}</code><small>${historyTime(v.before_at)} → ${v.after_at?historyTime(v.after_at):'尚未读到'}</small></td><td>${bytes(v.before)}</td><td>${v.after==null?'未读到':bytes(v.after)}</td><td>${signedSpace(v.change)}${v.status==='changed'?'<small>容量或文件系统已变化</small>':''}</td></tr>`).join('')}</tbody></table></div>`:`<p class="muted">${r.planned.files===0?'本次只移除任务，没有删除文件。':'这条记录没有清理前空间采样，无法追溯计算净变化。'}</p>`}${space.message?`<p class="warning-text">${esc(space.message)}</p>`:''}${space.errors?.length?`<p class="warning-text">${space.errors.length} 个文件系统未完整采样：${space.errors.map(x=>esc(x.path)).join(' · ')}</p>`:''}<p class="muted">净变化是同一文件系统的可用空间差值，不等于本次删除释放量。NAS 快照、回收站、共享数据块、延迟回收和其他程序写入都可能造成差异，不能据此认定文件未删除。</p>${historyVerification(r.verification)}<button id="history-verify" class="button small" ${r.summary.pending||r.summary.pending_metadata||!hasCompleted?'disabled':''}>${hasCompleted?'重新核实当前结果':'没有已完成项目，无需核实'}</button><small class="muted">只检查这条记录的任务、路径与文件系统空间，不重新扫描目录，不再次删除。</small></section>`;
}
function historyVerification(v){
 if(!v)return '<p class="muted">任务和文件的删除结果来自执行回执；需要时可再次核实当前状态。</p>';
 const changed=[...(v.tasks||[]),...(v.files||[]),...(v.directories||[])].filter(x=>x.status!=='absent');
 return `<div class="info-box"><strong>${v.status==='verified'?'已核实：记录中的已删项目当前均不存在':v.status==='changed'?'核实发现部分项目当前又存在':'部分结果暂时无法核实'}</strong><p>${historyTime(v.checked_at)} · 确认不存在 ${number(v.absent)} 项 · 当前存在 ${number(v.present)} 项 · ${v.unknown||v.errors?.length?'部分读取失败':'核实完成'}</p>${changed.map(x=>`<div class="path-value">${esc(x.id)} · ${x.status==='present'?'当前存在，可能已重新添加或创建':'状态未知'}</div>`).join('')}<small>再次核实不改写历史删除数量，也不会重新删除出现的项目。</small></div>`;
}
