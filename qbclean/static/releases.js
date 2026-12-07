'use strict';

function releasePresentation(release){
 const groups=release?.groups||[],matched=groups.filter(g=>g.site_id),sites=[...new Map(matched.map(g=>[g.site_id,g.label||g.site_name])).values()];
 const mixed=sites.length>1,labels=sites.join(' / ');
 return {owners:[...new Map(matched.map(g=>[g.site_id,{id:g.site_id,label:g.label||g.site_name}])).values()],label:sites.length?`${mixed?'含官种':'官种'} · ${labels}`:'',
  hint:matched.map(g=>`${g.group} → ${g.site_name}（${g.source==='manual'?'手动确认':'文件名推断'}）`).join('；')+(mixed?'；组内包含不同来源，查看详情逐项核对':''),
  origin:[sites.length?'@matched':'@unmatched',...(mixed?['@mixed']:[]),...new Set(matched.map(g=>g.site_id))],
  tags:release?.tags||[],search:[...groups.flatMap(g=>[g.group,g.label,g.site_name]),...(release?.tags||[]),sites.length?'官种':''].join(' ')};
}
function officialBadge(info){return info?.label?`<span class="official-badge" title="${esc(info.hint)}">${esc(info.label)}</span>`:'';}
function officialOriginCell(info){
 if(!info?.owners?.length)return '<span class="official-unknown">未识别</span>';
 return `<div class="official-origin-cell" title="${esc(info.hint)}">${info.owners.map(s=>`<span class="official-origin-chip"><b>${esc(s.label)}</b><small>官种</small></span>`).join('')}</div>`;
}
function releaseOriginChoices(resources){
 const choices=new Map();for(const g of resources)for(const r of g.release?.groups||[])if(r.site_id)choices.set(r.site_id,r.label||r.site_name);
 return [['@matched','已识别官种'],['@unmatched','未识别官种'],['@mixed','含多个原发布站'],...[...choices].sort((a,b)=>a[1].localeCompare(b[1],'zh-CN'))];
}
function releaseDetail(release){
 const info=releasePresentation(release),groups=release?.groups||[];
 return `<section class="release-detail"><div class="release-heading"><strong>官种归属</strong>${officialBadge(info)||'<span class="muted">未识别</span>'}</div><p class="release-note">按文件名发布组推断原发布站，与当前辅种站点无关；不是站内官种认证。${info.origin.includes('@mixed')?'本组含不同来源，仅对下列命中名称标注。':''}</p>${groups.length?`<div class="release-evidence">${groups.map(g=>`<div><div class="release-group-heading"><strong>${esc(g.group)}</strong><span>${g.site_id?esc(g.site_name):g.ignored?'已设为非官组':'归属待确认'}</span><button type="button" class="text-button" data-release-group="${esc(g.group)}">${g.source==='manual'?'修改归属':'校对归属'}</button></div>${(g.evidence||[]).map(e=>`<div class="release-filename"><span>${({task:'任务名',file:'文件名',directory:'资源目录'})[e.source]||'名称'}</span><code>${esc(e.name)}</code></div>`).join('')}<small>${g.source==='manual'?'已手动确认，后续自动沿用':g.reference?.url?`对照来源：<a href="${esc(g.reference.url)}" target="_blank" rel="noopener noreferrer">${esc(g.reference.name)}</a>`:'未找到已收录的发布组归属，可校对后记住。'}</small></div>`).join('')}</div>`:'<p class="release-note">名称里没有可靠的发布组后缀，暂不判断所属站点。</p>'}<div class="release-formats"><span>文件名标签</span>${info.tags.length?info.tags.map(t=>`<span class="tag">${esc(t)}</span>`).join(''):'<span class="muted">未识别</span>'}</div></section>`;
}
function renderReleaseFilters(resources){
 const origins=new Map(),tags=new Set();
 for(const g of resources){for(const r of g.release?.groups||[])if(r.site_id)origins.set(r.site_id,r.label||r.site_name);for(const t of g.release_tags||[])tags.add(t);}
 const definitions=[['cross-release-filter','release_origin','全部官种归属',[['@matched','已识别官种'],['@unmatched','未识别官种'],['@mixed','含多个原发布站'],...[...origins].sort((a,b)=>a[1].localeCompare(b[1],'zh-CN'))]],['cross-format-filter','release_tags','全部文件名标签',[...tags].sort().map(t=>[t,t])]];
 for(const [id,field,label,choices]of definitions){
  const value=crossColumnFilters[field]?.values?.[0]||'',el=$('#'+id);
  if(value&&!choices.some(([k])=>k===value))choices.push([value,value]);
  const html=`<option value="">${label}</option>`+choices.map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join('');
  if(el.innerHTML!==html)el.innerHTML=html;el.value=value;
 }
}
function openReleaseMapping(group){
 const found=data.tasks.flatMap(t=>t.release?.groups||[]).find(g=>g.group.toLowerCase()===group.toLowerCase());if(!found)return;
 const sites=data.site_catalog.definitions;
 modal('校对官种发布组',`<form id="release-mapping-form"><p>发布组 <strong>${esc(group)}</strong> 的归属会应用到所有同名发布组，之后自动匹配。</p><label>搜索所属站点<input id="release-site-search" type="search" placeholder="输入站名或别名" aria-label="搜索官种所属站点"></label><label>原发布站<select id="release-site-select" aria-label="官种所属站点"></select></label><p class="muted">这里确认的是发布组归属，不是当前在哪些站做种。</p><div class="actions"><button type="submit" class="button primary">保存并记住</button><button type="button" id="release-mapping-reset" class="button secondary">恢复自动识别</button></div></form>`);
 let selection=found.site_id;
 const render=()=>{const query=$('#release-site-search').value.trim().toLowerCase();$('#release-site-select').innerHTML='<option value="">不作为官组</option>'+sites.filter(s=>s.id===selection||[s.id,s.name,...(s.aka||[])].join(' ').toLowerCase().includes(query)).map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('');$('#release-site-select').value=selection;};
 render();on('#release-site-search','input',render);on('#release-site-select','change',e=>selection=e.target.value);
 const save=dialogAction('#release-mapping-form',async(session,reset)=>{await api('release-groups',{group,site_id:selection,reset});await reload();session.close();toast(reset?'已恢复按文件名自动识别。':'已记住发布组归属，列表已更新。');});
 on('#release-mapping-form','submit',async e=>{e.preventDefault();await save(false);});on('#release-mapping-reset','click',()=>save(true));
}

function resourceOriginCell(group){return `<button type="button" class="origin-edit" data-resource-origin="${esc(group.id)}" aria-label="查看并校对 ${esc(group.title)} 的官种归属">${officialOriginCell(group.releaseInfo)}<span class="origin-edit-hint">校对</span></button>`;}
function openResourceOrigin(id){
 const resource=crossResources().find(g=>g.id===id);if(!resource)return;
 modal('官种归属 · '+resource.title,releaseDetail(resource.release),'release-dialog');
}
