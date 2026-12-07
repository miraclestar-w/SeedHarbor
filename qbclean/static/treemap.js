'use strict';
// Squarified treemap; one canvas keeps large directories out of the DOM.
function layoutTreemap(items,width,height){
 const values=items.filter(n=>Number.isFinite(n.allocated)&&n.allocated>0).sort((a,b)=>b.allocated-a.allocated),total=values.reduce((s,n)=>s+n.allocated,0);
 if(!total||width<=0||height<=0)return [];
 let x=0,y=0,w=width,h=height,row=[],sum=0;const boxes=[],factor=width*height/total;
 const score=(list,amount,side)=>{if(!list.length||!side)return Infinity;const sizes=list.map(n=>n.area);return Math.max(side*side*Math.max(...sizes)/(amount*amount),amount*amount/(side*side*Math.min(...sizes)));};
 const flush=()=>{if(!row.length)return;const vertical=w>=h,side=vertical?h:w,thickness=side?sum/side:0;let cursor=vertical?y:x;
  for(const n of row){const length=thickness?n.area/thickness:0;boxes.push({item:n.item,x:vertical?x:cursor,y:vertical?cursor:y,w:vertical?thickness:length,h:vertical?length:thickness});cursor+=length;}
  if(vertical){x+=thickness;w=Math.max(0,w-thickness);}else{y+=thickness;h=Math.max(0,h-thickness);}row=[];sum=0;
 };
 for(const item of values){const n={item,area:item.allocated*factor},side=Math.min(w,h);if(row.length&&score([...row,n],sum+n.area,side)>score(row,sum,side))flush();row.push(n);sum+=n.area;}
 flush();return boxes;
}
// Keep small entries additive while leaving enough room to read the larger ones.
function readableTreeItems(items,width,height,parent,detailed=false){
 if(detailed||items.length<=6)return items;
 const area=width*height,total=items.reduce((sum,item)=>sum+item.allocated,0);
 const limit=Math.max(6,Math.min(48,Math.floor(area/8500)));
 let count=Math.min(items.length,limit);
 // A grouped tail must never swallow most of the map, even in huge directories.
 let remaining=items.slice(count).reduce((sum,item)=>sum+item.allocated,0);
 while(count<items.length&&remaining>total*.22){remaining-=items[count].allocated;count++;}
 if(count>=items.length)return items;
 const rest=items.slice(count),usage={reused:0,seeded:0,unlinked:0,unknown:0};
 for(const item of rest)for(const kind of Object.keys(usage))usage[kind]+=item.usage?.[kind]||0;
 const itemCount=rest.reduce((sum,item)=>sum+(item.aggregate?item.aggregate_count||Number(item.name.match(/\d+/)?.[0])||1:1),0);
 return [...items.slice(0,count),{name:`其余 ${itemCount} 项`,path:null,aggregate:true,aggregate_count:itemCount,browse_path:parent,offset:count,
  allocated:rest.reduce((sum,item)=>sum+item.allocated,0),usage}];
}
// Wrap at filename separators, then at grapheme boundaries for CJK/long tokens.
function wrapTreeText(text,width,maxLines,measure){
 if(width<=0||maxLines<1||!text)return {lines:[],truncated:Boolean(text)};
 const segmenter=typeof Intl.Segmenter==='function'?new Intl.Segmenter(undefined,{granularity:'grapheme'}):null;
 const chars=segmenter?Array.from(segmenter.segment(text),s=>s.segment):Array.from(text),lines=[];
 let start=0;
 while(start<chars.length&&lines.length<maxLines){
  let end=start,lastBreak=-1;
  while(end<chars.length&&measure(chars.slice(start,end+1).join(''))<=width){
   if(/[\s._/\\-]/u.test(chars[end]))lastBreak=end+1;
   end++;
  }
  if(end===start)break;
  if(end<chars.length&&lines.length<maxLines-1&&lastBreak>start&&lastBreak-start>=(end-start)*.4)end=lastBreak;
  let line=chars.slice(start,end).join('');
  if(lines.length===maxLines-1&&end<chars.length){
   const kept=chars.slice(start,end);while(kept.length&&measure(kept.join('')+'…')>width)kept.pop();line=kept.join('');
   if(measure(line+'…')<=width)line+='…';
  }
  lines.push(line);start=end;
 }
 return {lines,truncated:start<chars.length};
}
function treeItemKey(item){return item?(item.aggregate?`aggregate:${item.browse_path}:${item.offset}`:item.path):null;}
let diskView='map',treePath='',treeOffset=0,treeData=null,treeKey='',treeGeneration=0,treeDetailGeneration=0,treeBusy=false,treeBoxes=[],treeHover=-1,treeTimer,treeObserver;
let treeFocus=null,treePinned=false,treeDetailed=false,treeSurface=null,treeRatio=1;
const treeUsageNames={reused:'复用做种',seeded:'单任务使用',unlinked:'未关联',unknown:'引用待补全'};
function treeKind(node){return Object.keys(treeUsageNames).reduce((a,b)=>(node.usage?.[b]||0)>(node.usage?.[a]||0)?b:a,'unknown');}
function setDiskView(value){diskView=value;for(const b of $$('[data-disk-view]')){b.classList.toggle('active',b.dataset.diskView===value);b.setAttribute('aria-selected',String(b.dataset.diskView===value));}$('#disk-map-pane').classList.toggle('hidden',value!=='map');$('#disk-files-pane').classList.toggle('hidden',value!=='files');renderSelection();if(value==='map')refreshTree(true);}
async function refreshTree(force=false){
 if(page!=='disk'||diskView!=='map')return;
 const query=$('#treemap-search').value.trim(),key=[data?.etag||data?.revision||'',treePath,query,treeOffset].join('|');
 if(!force&&key===treeKey)return;treeKey=key;const generation=++treeGeneration;
 treeBusy=true;$('#treemap-reload').disabled=true;$('#treemap-note').textContent='正在整理本地占用缓存…';$('#disk-map-pane').setAttribute('aria-busy','true');
 try{
  const next=await api('disk/tree?'+new URLSearchParams({path:treePath,query,offset:treeOffset,limit:75}));if(generation!==treeGeneration)return;
  treeData=next;treeOffset=next.offset;treeHover=-1;treeFocus=null;treePinned=false;renderTree();
 }catch(e){if(generation!==treeGeneration)return;treeKey='';treeData=null;treeBoxes=[];treeFocus=null;treePinned=false;drawTree();renderTreeInspector();$('#treemap-summary').textContent='';$('#treemap-list-count').textContent='';$('#treemap-pagination').textContent='';$('#treemap-empty').textContent='视图暂时不可用，请刷新重试。';$('#treemap-empty').classList.remove('hidden');$('#treemap-note').textContent='视图未加载：'+e.message;$('#treemap-items').innerHTML=empty('可刷新重试，或返回全部目录。',3);$('#treemap-breadcrumbs').innerHTML='<button class="text-button" data-tree-path="">全部扫描目录</button>';}
 finally{if(generation===treeGeneration){treeBusy=false;$('#treemap-reload').disabled=false;$('#disk-map-pane').setAttribute('aria-busy','false');renderTreeInspector();}}
}
function treeNavigate(path){treePath=path;treeOffset=0;$('#treemap-search').value='';treeHover=-1;refreshTree(true);}
function renderTree(){
 const v=treeData,n=v.node;
 $('#treemap-breadcrumbs').innerHTML=v.breadcrumbs.map((c,i)=>`<button class="text-button" data-tree-path="${esc(c.path)}" ${i===v.breadcrumbs.length-1?'aria-current="location"':''} title="${esc(c.path||c.name)}">${esc(i===0?c.name:c.name.split('/').filter(Boolean).pop()||c.name)}</button>`).join('<span aria-hidden="true">/</span>');
 $('#treemap-summary').innerHTML=`<strong>${v.scanned?bytes(n.allocated):'待扫描'}</strong><span>已扫描占用</span><span>${number(n.file_count)} 个文件</span><span>${number(n.child_count)} 个直接子项</span>`;
 $('#treemap-note').textContent=(!v.scanned?'先读取任务明细并扫描目录，即可生成热力图。':`本地缓存${v.checked_at?' · '+new Date(v.checked_at*1000).toLocaleString('zh-CN'):''}`)+(v.errors||v.pending?' · 部分目录未统计或读取失败，方块仅代表已知占用。':'')+(!v.references_complete&&v.scanned?' · 文件引用尚未完整，未关联状态待确认。':'');
 $('#treemap-list-count').textContent=`${number(v.total)} 项${$('#treemap-search').value?'匹配 · 搜索仅筛选下方列表':''}`;
 $('#treemap-items').innerHTML=v.items.map(item=>{const count=item.directory?number(item.file_count)+' 个文件':number(item.refs?.length)+' 个任务';return `<tr data-tree-row="${esc(item.path)}"><td><button class="tree-item-name" data-tree-item="${esc(item.path)}" title="${esc(item.path)}"><span class="tree-item-marker" data-usage="${treeKind(item)}" aria-hidden="true">${item.directory?'▸':'·'}</span><span>${esc(item.name)}</span></button>${!item.directory&&item.counted_at!==item.path?'<small class="muted">硬链接占用已计入另一条路径</small>':''}</td><td>${bytes(item.allocated)}<small class="tree-mobile-count muted">${count}</small></td><td>${count}</td></tr>`;}).join('')||empty(v.scanned?'此处没有匹配项目。':'等待磁盘扫描。',3);
 const current=Math.floor(v.offset/75)+1,pages=Math.max(1,Math.ceil(v.total/75));
 $('#treemap-pagination').innerHTML=`<span>${current} / ${pages} 页</span><button class="button small" data-tree-step="-1" ${v.offset===0?'disabled':''}>上一页</button><button class="button small" data-tree-step="1" ${v.offset+75>=v.total?'disabled':''}>下一页</button>`;
 $('#treemap-empty').classList.toggle('hidden',Boolean(v.tiles.length));$('#treemap-empty').textContent=v.scanned?'没有可绘制的占用；零字节和已去重的硬链接仍列在下方。':'扫描完成后，目录会按占用大小显示为方块。';
 drawTree();
}
function renderTreeInspector(){
 const item=treeFocus,box=$('#treemap-inspector');
 box.classList.toggle('has-selection',Boolean(item));
 $('#treemap-selection-label').textContent=item?(treePinned?'已选中 · ':'')+(item.aggregate?'合并的小项目':item.directory?'目录':'文件'):'完整名称';
 $('#treemap-selection-name').textContent=item?.name||'点选方块查看完整名称';
 $('#treemap-selection-meta').textContent=item?`${bytes(item.allocated)} · ${treeData?.node.allocated?(item.allocated/treeData.node.allocated*100).toFixed(1):'0.0'}% 占比 · ${item.aggregate?'打开列表查看其余项目':treeUsageNames[treeKind(item)]+(item.directory?'为主':'')}`:'桌面悬停可预览；点选后固定，方便阅读和复制。';
 const path=item?.aggregate?item.browse_path:item?.path;
 $('#treemap-selection-path').textContent=path||'';
 $('#treemap-selection-path').classList.toggle('hidden',!path||path===item?.name);
 $('#treemap-open').textContent=!item?'打开项目 →':item.aggregate?'查看其余项目 →':item?.directory?'进入目录 →':'查看文件引用 →';
 $('#treemap-open').disabled=!item||treeBusy;
 $('#treemap-clear').classList.toggle('hidden',!treePinned);
 for(const row of $$('#treemap-items tr[data-tree-row]'))row.classList.toggle('tree-row-selected',treePinned&&row.dataset.treeRow===item?.path);
}
function activateTreeItem(item){
 if(!item||treeBusy)return;
 if(item.aggregate){treePath=item.browse_path;treeOffset=Math.floor(item.offset/75)*75;$('#treemap-search').value='';return refreshTree(true).then(()=>{$('#treemap-search').focus();});}
 return openTreeItem(item.path);
}
function paintTreeFocus(){
 const canvas=$('#disk-treemap');if(!treeSurface||!canvas)return;
 const ctx=canvas.getContext('2d');ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,canvas.width,canvas.height);ctx.drawImage(treeSurface,0,0);ctx.setTransform(treeRatio,0,0,treeRatio,0,0);
 const selected=treePinned?treeBoxes.findIndex(b=>treeItemKey(b.item)===treeItemKey(treeFocus)):-1;
 for(const index of new Set([selected,treeHover])){
  const b=treeBoxes[index];if(!b||b.w<4||b.h<4)continue;
  ctx.strokeStyle=getComputedStyle(canvas).getPropertyValue('--tree-focus').trim();ctx.globalAlpha=index===selected?1:.7;ctx.lineWidth=index===selected?2:1;
  ctx.beginPath();ctx.roundRect(b.x+2,b.y+2,Math.max(0,b.w-4),Math.max(0,b.h-4),3);ctx.stroke();
 }
 ctx.globalAlpha=1;
}
function drawTree(){
 const canvas=$('#disk-treemap');if(!canvas||diskView!=='map'||page!=='disk')return;
 const bounds=canvas.getBoundingClientRect(),width=bounds.width,height=bounds.height;if(!width||!height)return;
 $('#treemap-tooltip').classList.add('hidden');treeRatio=Math.min(window.devicePixelRatio||1,2);canvas.width=Math.round(width*treeRatio);canvas.height=Math.round(height*treeRatio);
 treeSurface ||= document.createElement('canvas');treeSurface.width=canvas.width;treeSurface.height=canvas.height;
 const ctx=treeSurface.getContext('2d');ctx.setTransform(treeRatio,0,0,treeRatio,0,0);
 const outer=layoutTreemap(readableTreeItems(treeData?.tiles||[],width,height,treePath,treeDetailed),width,height),css=getComputedStyle(canvas),font=getComputedStyle(document.body).fontFamily;
 const color=name=>css.getPropertyValue(name).trim();treeBoxes=[];treeHover=-1;
 // Preview one level only in broad overview directories, avoiding nested labels everywhere.
 for(const b of outer){
  const nested=b.item.preview?.length&&outer.length<=6&&b.w>180&&b.h>160;
  b.header=nested?56:0;treeBoxes.push(b);
  if(nested)for(const n of layoutTreemap(readableTreeItems(b.item.preview,b.w-10,b.h-b.header-6,b.item.path,treeDetailed),b.w-10,b.h-b.header-6))treeBoxes.push({...n,x:n.x+b.x+5,y:n.y+b.y+b.header,nested:true});
 }
 for(const b of treeBoxes){
  const x=b.x+1.5,y=b.y+1.5,w=Math.max(0,b.w-3),h=Math.max(0,b.h-3);if(w<1||h<1)continue;
  ctx.fillStyle=color(b.header?'--tree-parent':b.item.aggregate?'--tree-aggregate':'--tree-'+treeKind(b.item));
  ctx.beginPath();ctx.roundRect(x,y,w,h,Math.min(4,w/2,h/2));ctx.fill();
  ctx.strokeStyle=color('--tree-border');ctx.lineWidth=1;ctx.stroke();
  if(w<54||h<38)continue;
  ctx.save();ctx.beginPath();ctx.rect(x+7,y+5,w-14,h-10);ctx.clip();ctx.textBaseline='top';
  const nameSize=b.header?13:12,lineHeight=17,textHeight=b.header?20:h-34;
  ctx.fillStyle=color(b.header?'--text-primary':'--tree-text');ctx.font=`500 ${nameSize}px ${font}`;
  const name=wrapTreeText(b.item.name,w-18,Math.min(7,Math.max(1,Math.floor(textHeight/lineHeight))),text=>ctx.measureText(text).width);
  name.lines.forEach((line,i)=>ctx.fillText(line,x+9,y+9+i*lineHeight));
  const sizeY=b.header?y+32:y+12+name.lines.length*lineHeight;
  if(sizeY+14<y+h){ctx.globalAlpha=.82;ctx.font=`500 11px ${font}`;const size=wrapTreeText(bytes(b.item.allocated),w-18,1,text=>ctx.measureText(text).width);if(!size.truncated)ctx.fillText(size.lines[0]||'',x+9,sizeY);}
  ctx.restore();
 }
 // Resize/density changes can replace an aggregate. Never keep an obsolete count selected.
 if(treeFocus?.aggregate){treeFocus=treeBoxes.find(b=>treeItemKey(b.item)===treeItemKey(treeFocus))?.item||null;if(!treeFocus)treePinned=false;renderTreeInspector();}
 paintTreeFocus();
}
async function openTreeItem(path){
 const request=++treeDetailGeneration,generation=treeGeneration,revision=dialogRevision;
 const found=treeData?.items.find(n=>n.path===path)||treeBoxes.find(b=>b.item.path===path)?.item;if(found?.directory){treeNavigate(path);return;}
 const item=(await api('disk/tree?'+new URLSearchParams({path}))).node;
 if(request!==treeDetailGeneration||generation!==treeGeneration||revision!==dialogRevision||page!=='disk'||diskView!=='map')return;
 if(item.directory){treeNavigate(path);return;}
 const tasks=(data?.tasks||[]).filter(t=>item.refs.includes(t.hash));
 modal(item.name,`<p class="path-value">${esc(item.path)}</p><div class="preview-stats"><div>文件占用<strong>${bytes(item.actual_allocated)}</strong></div><div>本图计入<strong>${bytes(item.allocated)}</strong></div><div>逻辑大小<strong>${bytes(item.size)}</strong></div></div>${item.counted_at!==item.path?`<p class="info-box">这是硬链接，空间已计入 <span class="path-value">${esc(item.counted_at)}</span>，不是空文件。</p>`:''}${item.nlink>item.known_links?'<p class="muted">还有扫描范围外的硬链接，删除此路径不一定释放空间。</p>':''}<p>${esc(treeUsageNames[item.category])} · ${number(tasks.length)} 个任务</p><div class="tree-task-list">${tasks.slice(0,100).map(t=>`<button class="text-button" data-inspect="${esc(t.hash)}">${esc(t.name)} · ${esc(t.sites.map(siteName).join(' / '))}</button>`).join('')}</div><div class="actions">${tasks.length?'<button id="tree-review-resource" class="button primary">查看完整复用资源</button>':item.category==='unlinked'?'<button id="tree-review-orphan" class="button primary">在未关联文件中查看</button>':'<span class="muted">补充任务明细后可核对引用。</span>'}</div><p class="muted">占用不等于可释放空间；清理仍需生成并审核清单。</p>`,'tree-file-dialog');
 if(tasks.length)on('#tree-review-resource','click',()=>{const resource=crossResources().find(g=>g.hashes.some(h=>item.refs.includes(h)));if(resource)openCrossGroup(resource.id);else toast('当前资源关联尚未完整，请补充任务明细。');});
 else if(item.category==='unlinked')on('#tree-review-orphan','click',()=>{$('#dialog').close();setDiskView('files');$('#disk-search').value=item.path;diskPage=1;renderDisk();});
}
function bindDiskMap(){
 on('#disk-view-tabs','click',e=>{const b=e.target.closest('[data-disk-view]');if(b)setDiskView(b.dataset.diskView);});
 on('#treemap-reload','click',()=>refreshTree(true));
 on('#treemap-breadcrumbs','click',e=>{const b=e.target.closest('[data-tree-path]');if(b)treeNavigate(b.dataset.treePath);});
 on('#treemap-items','click',e=>{const b=e.target.closest('[data-tree-item]');if(b)return openTreeItem(b.dataset.treeItem);});
 on('#treemap-pagination','click',e=>{const b=e.target.closest('[data-tree-step]');if(b&&!b.disabled){treeOffset=Math.max(0,treeOffset+Number(b.dataset.treeStep)*75);refreshTree(true);}});
 on('#treemap-search','input',()=>{clearTimeout(treeTimer);treeTimer=setTimeout(()=>{treeOffset=0;refreshTree(true);},180);});
 on('#treemap-density','click',()=>{treeDetailed=!treeDetailed;$('#treemap-density').setAttribute('aria-pressed',String(treeDetailed));$('#treemap-density').textContent=treeDetailed?'合并小块':'展开小块';drawTree();});
 on('#treemap-open','click',()=>activateTreeItem(treeFocus));
 on('#treemap-clear','click',()=>{treeFocus=null;treePinned=false;treeHover=-1;renderTreeInspector();paintTreeFocus();});
 const canvas=$('#disk-treemap');
 const hit=e=>{const r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;return treeBoxes.findLastIndex(b=>x>=b.x&&x<b.x+b.w&&y>=b.y&&y<b.y+b.h);};
 on('#disk-treemap','pointermove',e=>{
  if(treeBusy||e.pointerType==='touch')return;const next=hit(e),item=treeBoxes[next]?.item,tip=$('#treemap-tooltip');
  tip.classList.toggle('hidden',!item);if(!item)return;
  if(next!==treeHover){treeHover=next;tip.textContent=item.name+' · '+bytes(item.allocated);if(!treePinned){treeFocus=item;renderTreeInspector();}paintTreeFocus();}
  const r=canvas.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
  tip.style.left=Math.max(6,Math.min(x+14,r.width-tip.offsetWidth-6))+'px';tip.style.top=Math.max(6,Math.min(y+16,r.height-tip.offsetHeight-6))+'px';
 });
 on('#disk-treemap','pointerleave',()=>{treeHover=-1;$('#treemap-tooltip').classList.add('hidden');paintTreeFocus();});
 on('#disk-treemap','click',e=>{if(treeBusy)return;const item=treeBoxes[hit(e)]?.item;if(!item)return;treeFocus=item;treePinned=true;renderTreeInspector();paintTreeFocus();if(e.pointerType==='touch')$('#treemap-inspector').scrollIntoView({block:'nearest',behavior:'smooth'});});
 on('#disk-treemap','dblclick',e=>activateTreeItem(treeBoxes[hit(e)]?.item));
 treeObserver=new ResizeObserver(()=>drawTree());treeObserver.observe(canvas);
 document.addEventListener('appearancechange',drawTree);
 new MutationObserver(drawTree).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme','data-layout']});
 on('body','click',e=>{const b=e.target.closest('[data-open-disk-map]');if(b){treePath=b.dataset.openDiskMap;treeOffset=0;showPage('disk');setDiskView('map');}});
}
if(typeof module!=='undefined')module.exports={layoutTreemap,treeKind,readableTreeItems,wrapTreeText};
