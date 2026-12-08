'use strict';
let scopeInfo={roots:[],discovered:[],history:[]}, scopeDraft=null, scopeDirty=false;
let scopeRevision=0,scopeSaving=false,scopeReadError='';
function directoryKey(value){let p=value;const win=/^[a-z]:/i.test(p)||p.startsWith('\\\\')||/^\/\/[^/]+\/[^/]+/.test(p);if(win)p=p.replace(/\\/g,'/').toLowerCase();const unc=win&&/^\/\/[^/]+\/[^/]+/.test(p);p=(unc?'//':'')+(unc?p.slice(2):p).replace(/\/{2,}/g,'/');return p==='/'||/^[a-z]:\/$/i.test(p)?p:p.replace(/\/$/,'');}
function scopePath(value){return directoryKey(value.trim());}
const scopeUnique=values=>[...new Set(values.map(scopePath).filter(Boolean))];
function fileDirectory(path){
 const windows=/^[a-z]:[\\/]/i.test(path)||path.startsWith('\\\\')||/^\/\/[^/]+\/[^/]+/.test(path);
 const last=windows?Math.max(path.lastIndexOf('/'),path.lastIndexOf('\\')):path.lastIndexOf('/');
 if(last<0)return '';
 if(last===0)return path.slice(0,1);
 if(windows&&last===2&&path[1]===':')return path.slice(0,3);
 return path.slice(0,last);
}
function groupFileDirectories(files){
 const groups=new Map();
 for(const file of files){
  const path=fileDirectory(file.path),key=directoryKey(path),group=groups.get(key)||{key,path,count:0,size:0};
  group.count++;group.size+=file.size||0;groups.set(key,group);
 }
 return [...groups.values()].sort((a,b)=>b.size-a.size);
}
const scopeCompact=(values,excludes=[])=>scopeUnique(values).filter(p=>!excludes.some(e=>p===e||p.startsWith(e.replace(/\/$/,'')+'/'))).filter((p,_,all)=>!all.some(r=>r!==p&&p.startsWith(r.replace(/\/$/,'')+'/')));
function automaticScope(draft,discovered){
 const known=scopeCompact(discovered);
 const extras=scopeUnique([...scopeUnique(draft.roots).filter(p=>!known.some(r=>p===r||p.startsWith(r+'/'))),...(draft.extraRoots||[]).filter(p=>draft.roots.includes(p))]);
 return {...draft,auto:true,extraRoots:extras,roots:scopeCompact([...known,...extras],draft.excludes)};
}
function resetScopeDraft(){
 scopeDraft={auto:policy.scan_roots==null,roots:scopeCompact(policy.scan_roots==null?(data?.roots||scopeInfo.roots):[...policy.scan_roots,...policy.extra_roots]),excludes:[...policy.exclude_paths],extraRoots:[...policy.extra_roots]};
 $('#path-maps').value=policy.path_maps.map(x=>x.from+' = '+x.to).join('\n');
 $('#site-aliases').value=Object.entries(policy.aliases).map(([a,b])=>a+' = '+b).join('\n');
 scopeRevision++;scopeDirty=false;renderScopeEditor();
}
function markScopeDirty(){scopeRevision++;scopeDirty=true;}
function renderScopeEditor(){
 if(!scopeDraft){resetScopeDraft();return;}
 if(!scopeDirty&&scopeDraft.auto)scopeDraft.roots=scopeCompact([...(data?.discovered_roots||scopeInfo.discovered),...policy.extra_roots],scopeDraft.excludes);
 $('#scope-auto').checked=scopeDraft.auto;
 for(const [key,id]of [['roots','scope-root-list'],['excludes','scope-exclude-list']]){
  $('#'+id).innerHTML=scopeDraft[key].map((path,i)=>`<div class="scope-row"><span class="scope-path-icon">${key==='roots'?'▱':'−'}</span>${key==='roots'?`<span class="scope-source">${!scopeDraft.auto?'自定义':scopeDraft.extraRoots.includes(path)?'手动补充':'当前任务'}</span>`:''}<input data-scope-key="${key}" data-scope-index="${i}" aria-label="${key==='roots'?'扫描':'排除'}目录 ${i+1}" placeholder="/mnt/storage/downloads" value="${esc(path)}" required><button type="button" class="text-button" data-scope-remove="${key}" data-scope-index="${i}" aria-label="移除${key==='roots'?'扫描':'排除'}目录 ${i+1}">移除</button></div>`).join('')||'<p class="muted scope-empty">'+(key==='roots'?'尚无目录，可导入下载目录或手动添加。':'未设置排除目录。')+'</p>';
 }
 $('#scope-exclude-count').textContent=scopeDraft.excludes.length?'· '+scopeDraft.excludes.length+' 项':'';
 updateScopeHint();renderDirectoryHistory();
}
function historyScopeState(path,draft){
 const under=(p,r)=>p===r||p.startsWith(r.replace(/\/$/,'')+'/');
 return draft.excludes.some(e=>under(path,e))?'excluded':scopeUnique(draft.roots).some(r=>under(path,r))?'included':'outside';
}
function addHistoryScope(path){
 if(historyScopeState(path,scopeDraft)==='excluded')throw Error('此目录在排除范围内，请先调整排除目录。');
 if(path==='/')throw Error('不能扫描整个根目录，请添加具体子目录。');
 if(scopeDraft.auto)scopeDraft.extraRoots=scopeUnique([...scopeDraft.extraRoots,path]);
 scopeDraft.roots=scopeCompact([...scopeDraft.roots,path],scopeDraft.excludes);markScopeDirty();renderScopeEditor();
}
function renderDirectoryHistory(){
 const rows=scopeInfo.history||[],query=$('#scope-history-search').value.trim().toLowerCase(),mode=$('#scope-history-filter').value;
 const visible=rows.filter(r=>(mode!=='historical'||r.status==='historical')&&(!query||[r.path,...r.source_paths].join(' ').toLowerCase().includes(query)));
 $('#scope-history-count').textContent=`${rows.length} 个目录 · ${rows.filter(r=>r.status==='historical').length} 个仅历史记录`;
 const stamp=t=>t?new Date(t*1000).toLocaleDateString('zh-CN'):'—';
 $('#scope-history-list').innerHTML=visible.map(r=>{
  const status=historyScopeState(r.path,scopeDraft),label={included:'已在范围内',excluded:'已排除',outside:'加入扫描'}[status];
  return `<tr><td><div class="path-value">${esc(r.path)}</div><small>${r.clients.map(c=>c==='qb'?'qBittorrent':'Transmission').join(' / ')} · ${r.roles.map(k=>k==='save_path'?'保存目录':'临时目录').join(' / ')}${r.previous_source?' · 历史连接':''}</small>${r.source_paths.some(p=>p!==r.path)?`<small class="path-value">来源：${esc(r.source_paths.join(' · '))}</small>`:''}</td><td>${r.status==='unverified'?'待同步确认':r.task_count?`${number(r.task_count)} 个任务`:'仅历史记录'}</td><td><time title="首次记录 ${stamp(r.first_seen)}">${stamp(r.last_seen)}</time></td><td><button type="button" class="button small" data-history-add="${esc(r.id)}" ${busy||status!=='outside'||r.path==='/'?'disabled':''}>${label}</button>${r.status==='historical'?`<button type="button" class="text-button" data-history-forget="${esc(r.id)}" ${busy?'disabled':''}>移除记录</button>`:''}</td></tr>`;
 }).join('')||'<tr><td colspan="4" class="muted">没有匹配的目录记录。同步下载器后会自动记住见过的目录。</td></tr>';
}
function updateScopeHint(){
 $('#scope-mode-hint').textContent=scopeDraft.auto?'自动跟随当前任务的保存 / 临时目录，并保留手动补充目录。历史目录可从下方台账加入；编辑或移除后转为自定义。':'自定义范围：只扫描上面列出的目录，新下载目录不会自动加入。';
 let hint=scopeDirty?'尚未保存 · 保存后自动统计新增范围，原有统计继续保留':'已保存 · 新增范围自动统计';
 if(scopeSaving)hint+=' · 正在处理…';
 if(scopeReadError)hint+=(scopeDirty?' · 上次提交已保存，':' · ')+'统计读取失败：'+scopeReadError;
 $('#scope-save-hint').textContent=hint;
 const submit=$('#scope-form button[type="submit"]');
 submit.disabled=busy||policySaving||scopeSaving;
 submit.textContent=scopeReadError&&!scopeDirty?'重试读取统计':'保存目录设置';
}
function editScopeRoots(){scopeDraft.auto=false;$('#scope-auto').checked=false;markScopeDirty();}
function bindScopeEditor(){
 for(const [id,event] of [['scope-history-search','input'],['scope-history-filter','change']])on('#'+id,event,renderDirectoryHistory);
 on('#scope-history-search','keydown',e=>{if(e.key==='Enter')e.preventDefault();});
 on('#scope-history-list','click',async e=>{
  const add=e.target.closest('[data-history-add]'),forget=e.target.closest('[data-history-forget]');
  if(add&&!busy){const row=scopeInfo.history.find(r=>r.id===add.dataset.historyAdd);if(row)addHistoryScope(row.path);return;}
  if(forget&&!busy){await api('scope/history/'+encodeURIComponent(forget.dataset.historyForget),undefined,'DELETE');scopeInfo=await api('scope');renderDirectoryHistory();toast('已移除本地目录记录，扫描范围和 NAS 文件未改变。');}
 });
 on('#scope-form','input',e=>{
  if(e.target.closest('.directory-ledger'))return;
  const key=e.target.dataset.scopeKey;
  if(key){scopeDraft[key][Number(e.target.dataset.scopeIndex)]=e.target.value;if(key==='roots')editScopeRoots();}
  if(key!=='roots')markScopeDirty();updateScopeHint();renderDirectoryHistory();
 });
 on('#scope-form','click',e=>{
  const b=e.target.closest('[data-scope-remove]');if(!b)return;
  const key=b.dataset.scopeRemove;scopeDraft[key].splice(Number(b.dataset.scopeIndex),1);
  if(key==='roots')editScopeRoots();else markScopeDirty();renderScopeEditor();
 });
 on('#scope-add','click',()=>{editScopeRoots();scopeDraft.roots.push('');renderScopeEditor();$('#scope-root-list .scope-row:last-child input').focus();});
 on('#scope-exclude-add','click',()=>{scopeDraft.excludes.push('');markScopeDirty();renderScopeEditor();$('#scope-exclude-list .scope-row:last-child input').focus();});
 on('#scope-import','click',()=>{
  const found=data?.discovered_roots||scopeInfo.discovered;if(!found.length){toast('尚未发现下载目录，请先同步下载器任务。');return;}
  editScopeRoots();scopeDraft.roots=scopeCompact([...scopeDraft.roots,...found],scopeDraft.excludes);renderScopeEditor();toast(`已合并当前任务目录，共 ${scopeDraft.roots.length} 个范围，保存后生效。`);
 });
 on('#scope-auto','change',e=>{scopeDraft.auto=e.target.checked;markScopeDirty();if(scopeDraft.auto)scopeDraft=automaticScope(scopeDraft,data?.discovered_roots||scopeInfo.discovered);renderScopeEditor();});
 on('#scope-reset','click',resetScopeDraft);
 on('#scope-form','submit',async e=>{
  e.preventDefault();if(scopeSaving||policySaving||busy)return;
  const retryRead=!scopeDirty&&Boolean(scopeReadError);
  const paths=values=>scopeUnique(values.map(s=>s.trim()).filter(Boolean));
  const pairs=id=>$(id).value.split('\n').map(s=>s.trim()).filter(Boolean).map(line=>{const i=line.indexOf('=');if(i<1||!line.slice(i+1).trim())throw Error('每一行请使用“来源 = 目标”的格式。');return [line.slice(0,i).trim(),line.slice(i+1).trim()];});
  const draft=structuredClone(policy);
  draft.scan_roots=scopeDraft.auto?null:paths(scopeDraft.roots);
  draft.extra_roots=scopeDraft.auto?paths(scopeDraft.extraRoots):[];
  draft.exclude_paths=paths(scopeDraft.excludes);draft.path_maps=pairs('#path-maps').map(([from,to])=>({from,to}));draft.aliases=Object.fromEntries(pairs('#site-aliases'));
  const revision=scopeRevision;
  let saved=retryRead?{}:null;
  scopeSaving=true;scopeReadError='';updateScopeHint();
  try{
   if(retryRead)await reload();
   else await savePolicy(draft,true,result=>{
    // Confirm the submitted version before reload can render or fail.
    saved=result;
    if(scopeRevision===revision)resetScopeDraft();
    else {scopeDirty=true;updateScopeHint();}
   });
   if(!saved.scope_job)toast((saved.scope_warning||'扫描范围已保存，已更新范围内统计。')+(scopeDirty?' 当前修改尚未保存。':''));
  }catch(error){
   if(!saved){scopeDirty=true;throw error;}
   scopeReadError=error.message||String(error);
   toast('扫描范围已保存，但统计读取失败：'+scopeReadError+(scopeDirty?'；当前修改尚未保存。':''));
  }finally{scopeSaving=false;updateScopeHint();}
 });
}
