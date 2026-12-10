'use strict';

let crossActiveTab='exclude';
let optimizeSelected=new Set();
let optimizeMode='optimal'; // 'optimal' | 'target'
let optimizeMaxLossPct=5;
let optimizeTargetGiB=500;
let optimizeProtectRareOfficial=true;
let optimizeFilter='all'; // 'all' | 'recommended' | 'clean' | 'keep' | 'selected'
let optimizeSearch='';
let optimizeLastResult=null;
let optTable=null,optTableReady=false,optRenderedItems=null;
let optEvalCache={key:'',resources:null,sites:null,result:null};
let optSimCache={key:'',items:null,result:null};
let optSearchTimer=0;

const OPT_WEIGHTS_KEY='qbclean.optWeights';
const DEFAULT_OPT_WEIGHTS={bonus:40,reuse:25,upload:20,size:15};
let optimizeWeights=loadOptWeights();

function loadOptWeights(){
 try{
  const raw=JSON.parse(localStorage.getItem(OPT_WEIGHTS_KEY)||'null');
  if(raw&&typeof raw==='object'){
   return {
    bonus:Math.max(0,Math.min(100,Number(raw.bonus)??40)),
    reuse:Math.max(0,Math.min(100,Number(raw.reuse)??25)),
    upload:Math.max(0,Math.min(100,Number(raw.upload)??20)),
    size:Math.max(0,Math.min(100,Number(raw.size)??15)),
   };
  }
 }catch{}
 return {...DEFAULT_OPT_WEIGHTS};
}

function saveOptWeights(){
 try{localStorage.setItem(OPT_WEIGHTS_KEY,JSON.stringify(optimizeWeights));}catch{}
}

function resolveOptWeights(customWeights,singleSiteMode){
 const raw=customWeights||optimizeWeights||DEFAULT_OPT_WEIGHTS;
 let b=Math.max(0,Number(raw.bonus)||0);
 let r=singleSiteMode?0:Math.max(0,Number(raw.reuse)||0);
 let u=Math.max(0,Number(raw.upload)||0);
 let s=Math.max(0,Number(raw.size)||0);
 const total=b+r+u+s;
 if(total<=0){
  return singleSiteMode
   ?{bonus:0.55,reuse:0,upload:0.30,size:0.15,bonusMax:55,reuseMax:0,uploadMax:30,sizeMax:15}
   :{bonus:0.40,reuse:0.25,upload:0.20,size:0.15,bonusMax:40,reuseMax:25,uploadMax:20,sizeMax:15};
 }
 const bonus=b/total,reuse=r/total,upload=u/total,size=s/total;
 return {
  bonus,reuse,upload,size,
  bonusMax:Math.round(bonus*100),
  reuseMax:Math.round(reuse*100),
  uploadMax:Math.round(upload*100),
  sizeMax:Math.round(size*100),
 };
}

function clamp01(v){return Math.max(0,Math.min(1,Number.isFinite(v)?v:0));}

function calcSiteBonusB(aVal,rule){
 if(!rule||rule.formula==='hdarea_v2')return 0;
 const a=Math.max(0,Number(aVal)||0);
 if(a<=0)return 0;
 const b0=Number(rule.b0)||50;
 const l=Math.max(1,Number(rule.l)||300);
 const aShift=Number(rule.a_shift)||0;
 const bOff=Number(rule.b_offset)||0;
 return Math.max(0,b0*(2/Math.PI)*Math.atan(a/l-aShift)+bOff);
}

function calcSiteSaturationPct(aVal,rule){
 if(!rule||rule.formula==='hdarea_v2')return null;
 const b0=Number(rule.b0)||50,bOff=Number(rule.b_offset)||0;
 const ceiling=b0+bOff;
 if(ceiling<=0)return null;
 const b=calcSiteBonusB(aVal,rule);
 return Math.max(0,Math.min(100,(b/ceiling)*100));
}

function evaluateKeptResources(resources,selectedSites,sitesMeta,opts={}){
 const kept=selectedSites instanceof Set?selectedSites:new Set(selectedSites||[]);
 if(!kept.size)return [];
 const siteMap=new Map((sitesMeta||[]).map(s=>[s.id,s]));
 const now=Number(opts.now)||Math.floor(Date.now()/1000);
 const protectRareOfficial=opts.protectRareOfficial!==false;
 const includeNoReclaim=Boolean(opts.includeNoReclaim);
 const keptTotalCount=kept.size;
 const singleSiteMode=keptTotalCount===1;
 const weights=resolveOptWeights(opts.weights,singleSiteMode);
 const items=[];

 for(const g of (resources||[])){
  const hitSites=(g.sites||[]).filter(id=>kept.has(id));
  if(!hitSites.length)continue;

  const members=g.members||[];
  const keptMembers=members.filter(t=>(t.sites||[]).some(s=>kept.has(s)));
  const allocated=g.allocated!=null?Number(g.allocated):Number(g.logical_size||0);
  const reclaimBytes=g.estimated_reclaim!=null?Number(g.estimated_reclaim):allocated;
  const sizeGiB=Math.max(0.01,(reclaimBytes>0?reclaimBytes:allocated)/1073741824);
  const hasExternalHardlink=Number(g.retained_by_hardlinks||0)>0&&Number(g.estimated_reclaim||0)===0;
  const selectable=Boolean(g.selectable??g.eligible);

  // Aggregate strictly across selected kept sites (ignore unselected sites completely)
  const dropABySite={};
  const dropSeedBySite={};
  let totalKeptA=0,totalKeptMarginalB=0,keptOfficial=false,minKeptSeeders=Infinity;
  let keptActiveCount=0;
  let keptSeedBytes=0;
  for(const t of keptMembers){
   const tSize=Number(t.size)||allocated;
   keptSeedBytes+=tSize;
   const bMap=t.bonus||{};
   for(const sid of hitSites){
    if((t.sites||[]).includes(sid)){
     if(!dropSeedBySite[sid])dropSeedBySite[sid]={tasks:0,bytes:0};
     dropSeedBySite[sid].tasks+=1;
     dropSeedBySite[sid].bytes+=tSize;
    }
    const m=bMap[sid];
    if(!m)continue;
    if(m.active&&Number(m.a_value)>0){
     const a=Number(m.a_value)||0;
     dropABySite[sid]=(dropABySite[sid]||0)+a;
     totalKeptA+=a;
     totalKeptMarginalB+=Math.max(0,Number(m.marginal_b)||0);
     keptActiveCount++;
    }
    if(m.is_official)keptOfficial=true;
    if(m.seeders!=null&&Number.isFinite(Number(m.seeders))&&Number(m.seeders)>0){
     minKeptSeeders=Math.min(minKeptSeeders,Number(m.seeders));
    }
   }
  }
  const allSeedBytes=members.reduce((sum,t)=>sum+(Number(t.size)||allocated),0)||allocated;

  const keptAPerGiB=totalKeptA/sizeGiB;
  const keptMarginalBPerGiB=totalKeptMarginalB/sizeGiB;
  const allKeptAnomaly=keptMembers.length>0&&keptMembers.every(t=>(t.anomalies||[]).length>0);
  const keptUploaded=keptMembers.reduce((sum,t)=>sum+(Number(t.uploaded)||0),0);
  const keptUploadMultiple=allocated>0?keptUploaded/allocated:0;

  const activityTimes=keptMembers.map(t=>Number(t.last_activity)||0).filter(n=>n>0);
  const keptIdleDays=activityTimes.length?Math.max(0,(now-Math.max(...activityTimes))/86400):null;
  const seedTimes=keptMembers.map(t=>t.seeding_time).filter(n=>n!=null&&Number.isFinite(Number(n))&&Number(n)>=0);
  const keptSeedDays=seedTimes.length?Math.min(...seedTimes)/86400:null;

  const rareOfficial=keptOfficial&&minKeptSeeders<=3;

  // Hard protection redlines
  let blockReason='';
  if(!selectable){
   blockReason='任务未完成或状态不支持清理';
  }else if(hasExternalHardlink&&!includeNoReclaim){
   blockReason='存在外部硬链接，删任务无法释放空间';
  }else if(protectRareOfficial&&rareOfficial&&!allKeptAnomaly){
   blockReason=`稀缺官种保护（当前仅 ${minKeptSeeders} 人做种）`;
  }

  // 1. Bonus efficiency score (0..100)
  let bonusScore=0;
  if(!allKeptAnomaly){
   const aNorm=clamp01(keptAPerGiB/2.2);
   const mNorm=clamp01(keptMarginalBPerGiB/0.08);
   const sats=hitSites.map(sid=>{
    const s=siteMap.get(sid);
    return s?.bonus?.rule?calcSiteSaturationPct(s.bonus.a_total,s.bonus.rule):null;
   }).filter(v=>v!=null);
   const avgSat=sats.length?sats.reduce((a,b)=>a+b,0)/sats.length:null;
   const satFactor=avgSat!=null&&avgSat>=92?0.55:0.35;
   bonusScore=100*(aNorm*(1-satFactor)+mNorm*satFactor);
   if(keptOfficial)bonusScore=Math.min(100,bonusScore+16);
   if(keptActiveCount===0&&totalKeptA===0)bonusScore=0;
  }

  // 2. Selected-site reuse score (0..100; weight 0 when only 1 site selected)
  let reuseScore=0;
  if(!singleSiteMode){
   const denom=Math.max(1,Math.min(3,keptTotalCount-1));
   reuseScore=hitSites.length<=1?10:Math.min(100,10+90*((hitSites.length-1)/denom));
  }

  // 3. Upload return & activity score (0..100)
  const ratioNorm=clamp01(keptUploadMultiple/2.0);
  let activeBonus=0.25;
  if(keptIdleDays!=null){
   if(keptIdleDays<=7)activeBonus=1.0;
   else if(keptIdleDays<=30)activeBonus=0.5;
   else if(keptIdleDays<=90)activeBonus=0.15;
   else activeBonus=0;
  }
  const uploadScore=100*(ratioNorm*0.6+activeBonus*0.4);

  // 4. Space efficiency score (0..100): smaller torrents keep higher score to preserve seed-count bonuses
  const sizeGiBNorm=clamp01(Math.log10(Math.max(1,sizeGiB))/Math.log10(120));
  const sizeKeepScore=100*(1-sizeGiBNorm);

  const scoreBreakdown=allKeptAnomaly
   ?{bonus:0,reuse:0,upload:0,size:0,weights}
   :{
    bonus:Math.round(bonusScore*weights.bonus),
    reuse:Math.round(reuseScore*weights.reuse),
    upload:Math.round(uploadScore*weights.upload),
    size:Math.round(sizeKeepScore*weights.size),
    weights,
   };
  let valueScore=allKeptAnomaly?0:Math.min(100,scoreBreakdown.bonus+scoreBreakdown.reuse+scoreBreakdown.upload+scoreBreakdown.size);
  if(rareOfficial&&!allKeptAnomaly)valueScore=Math.max(valueScore,78);

  let tier='keep',tierLabel='建议保留';
  if(blockReason){
   tier='protected';tierLabel='受保护';
  }else if(allKeptAnomaly){
   tier='anomaly';tierLabel='优先清理 · 红种';
  }else if(valueScore<42){
   tier='clean';tierLabel='建议清理';
  }else if(valueScore<65){
   tier='borderline';tierLabel='可按需清理';
  }else{
   tier='keep';tierLabel='建议保留';
  }

  const reasons=[];
  if(allKeptAnomaly){
   reasons.push('所选站全部异常/红种');
  }else{
   if(!singleSiteMode){
    reasons.push(hitSites.length===1?'仅 1 个所选站':`${hitSites.length}/${keptTotalCount} 个所选站复用`);
   }
   if(keptOfficial)reasons.push(rareOfficial?`稀缺官种(${minKeptSeeders}人)`:'所选站官种');
   if(keptAPerGiB>=1.5)reasons.push(`高魔力 ${keptAPerGiB.toFixed(2)} A/GiB`);
   else if(keptAPerGiB<0.8)reasons.push(`低魔力 ${keptAPerGiB.toFixed(2)} A/GiB`);
   if(keptIdleDays!=null&&keptIdleDays>=30&&keptUploadMultiple<0.5){
    reasons.push(`${Math.round(keptIdleDays)}天无上传`);
   }else if(keptIdleDays!=null&&keptIdleDays<=7){
    reasons.push('近期活跃上传');
   }else if(keptUploadMultiple>=1.5){
    reasons.push(`高回报 ${keptUploadMultiple.toFixed(1)}×`);
   }
   if(sizeGiB>=30&&valueScore<50)reasons.push(`大体积可腾 ${sizeGiB.toFixed(1)} GiB`);
  }
  if(blockReason)reasons.unshift(blockReason);

  items.push({
   group:g,
   id:g.id,
   title:g.title||'未命名资源',
   search:g.search||String(g.title||'').toLowerCase(),
   hitSites,
   keptSiteCount:hitSites.length,
   keptTotalCount,
   taskCount:g.task_count||members.length,
   keptTaskCount:keptMembers.length,
   keptSeedBytes,
   allSeedBytes,
   dropSeedBySite,
   allocated,
   reclaimBytes,
   sizeGiB,
   hasExternalHardlink,
   selectable,
   cleanable:!blockReason,
   blockReason,
   allKeptAnomaly,
   keptOfficial,
   rareOfficial,
   minKeptSeeders:Number.isFinite(minKeptSeeders)?minKeptSeeders:null,
   dropABySite,
   totalKeptA,
   keptAPerGiB,
   totalKeptMarginalB,
   keptMarginalBPerGiB,
   keptUploaded,
   keptUploadMultiple,
   keptIdleDays,
   keptSeedDays,
   valueScore,
   scoreBreakdown,
   tier,
   tierLabel,
   reasons:reasons.slice(0,3),
  });
 }

 items.sort((a,b)=>{
  if(a.cleanable!==b.cleanable)return a.cleanable?-1:1;
  if(a.allKeptAnomaly!==b.allKeptAnomaly)return a.allKeptAnomaly?-1:1;
  if(a.valueScore!==b.valueScore)return a.valueScore-b.valueScore;
  if(b.reclaimBytes!==a.reclaimBytes)return b.reclaimBytes-a.reclaimBytes;
  return a.id.localeCompare(b.id);
 });
 return items;
}

function simulateOptimalCleanup(items,selectedSites,sitesMeta,opts={}){
 const kept=selectedSites instanceof Set?selectedSites:new Set(selectedSites||[]);
 const mode=opts.mode==='target'?'target':'optimal';
 const maxLossPct=Math.max(0.5,Math.min(50,Number(opts.maxLossPct)||5));
 const targetBytes=Math.max(0,(Number(opts.targetGiB)||0)*1073741824);
 const siteMap=new Map((sitesMeta||[]).map(s=>[s.id,s]));

 const baseline={};
 const simA={};
 const dropTasksBySite={};
 const dropBytesBySite={};
 for(const sid of kept){
  const s=siteMap.get(sid);
  const b=s?.bonus,r=b?.rule;
  const curA=Number(b?.a_total)||0;
  const curB=r&&r.formula!=='hdarea_v2'?calcSiteBonusB(curA,r):0;
  const sat=r&&r.formula!=='hdarea_v2'?calcSiteSaturationPct(curA,r):null;
  baseline[sid]={id:sid,name:s?.name||sid,rule:r||null,beforeA:curA,beforeB:curB,beforeSat:sat};
  simA[sid]=curA;
  dropTasksBySite[sid]=0;
  dropBytesBySite[sid]=0;
 }

 const recommendedIds=new Set();
 let totalReclaimBytes=0,totalAllocatedBytes=0,recommendedTaskCount=0,touchedHighValueCount=0;
 let keptRemovedTasks=0,keptRemovedBytes=0,allRemovedTasks=0,allRemovedBytes=0;
 let stopReason='';
 const cleanables=items.filter(item=>item.cleanable);

 for(const item of cleanables){
  if(mode==='target'&&targetBytes>0&&totalReclaimBytes>=targetBytes){
   stopReason=`已达到目标腾盘量（${(targetBytes/1073741824).toFixed(0)} GiB），共建议清理 ${recommendedIds.size} 份低性价比资源。`;
   break;
  }

  if(mode==='optimal'){
   if(!item.allKeptAnomaly&&item.valueScore>=65){
    stopReason='已达到最佳停手点：剩余资源均为所选站高性价比或高复用核心种子，继续清理不划算。';
    break;
   }
   let breachSite=null;
   for(const [sid,dropA]of Object.entries(item.dropABySite)){
    const base=baseline[sid];
    if(!base||!base.rule||base.beforeB<=0.01)continue;
    const nextA=Math.max(0,(simA[sid]||0)-dropA);
    const nextB=calcSiteBonusB(nextA,base.rule);
    const dropPct=((base.beforeB-nextB)/base.beforeB)*100;
    const nextSat=calcSiteSaturationPct(nextA,base.rule);
    const satBreach=maxLossPct<10&&base.beforeSat!=null&&base.beforeSat>=85&&nextSat!=null&&nextSat<85;
    if(dropPct>maxLossPct||satBreach){
     breachSite={name:base.name,dropPct,satBreach};
     break;
    }
   }
   if(breachSite&&!item.allKeptAnomaly){
    stopReason=breachSite.satBreach
     ?`已达到最佳停手点：继续清理将使「${breachSite.name}」跌破 85% 饱和甜点区。`
     :`已达到最佳停手点：继续清理将使「${breachSite.name}」基础时魔跌幅超过 ${maxLossPct}% 护栏。`;
    break;
   }
  }

  recommendedIds.add(item.id);
  totalReclaimBytes+=item.reclaimBytes;
  totalAllocatedBytes+=item.allocated;
  recommendedTaskCount+=item.taskCount;
  keptRemovedTasks+=item.keptTaskCount;
  keptRemovedBytes+=item.keptSeedBytes||0;
  allRemovedTasks+=item.taskCount;
  allRemovedBytes+=item.allSeedBytes||0;
  if(item.valueScore>=65&&!item.allKeptAnomaly)touchedHighValueCount++;
  for(const [sid,dropA]of Object.entries(item.dropABySite)){
   simA[sid]=Math.max(0,(simA[sid]||0)-dropA);
  }
  for(const [sid,seedDrop]of Object.entries(item.dropSeedBySite||{})){
   dropTasksBySite[sid]=(dropTasksBySite[sid]||0)+(seedDrop.tasks||0);
   dropBytesBySite[sid]=(dropBytesBySite[sid]||0)+(seedDrop.bytes||0);
  }
 }

 if(!stopReason){
  if(!cleanables.length){
   stopReason='当前所选保留站中没有可安全腾盘的资源（其余资源受保护或存在外部硬链接）。';
  }else if(mode==='target'&&totalReclaimBytes<targetBytes){
   stopReason=`全部可清理候选已选完，最多可腾出 ${bytes(totalReclaimBytes)}（仍低于目标 ${(targetBytes/1073741824).toFixed(0)} GiB）。`;
  }else if(!recommendedIds.size){
   stopReason='当前所选保留站的做种结构已经很健康，无需清理低效种子。';
  }else{
   stopReason=`已完成最佳评估：可安全清理 ${recommendedIds.size} 份低效资源，剩余资源均为高价值做种。`;
  }
 }

 const perSiteImpact=[];
 let totalDeltaB=0,totalBeforeB=0;
 for(const sid of kept){
  const base=baseline[sid];
  if(!base)continue;
  const afterA=simA[sid]||0;
  const afterB=base.rule&&base.rule.formula!=='hdarea_v2'?calcSiteBonusB(afterA,base.rule):0;
  const afterSat=base.rule&&base.rule.formula!=='hdarea_v2'?calcSiteSaturationPct(afterA,base.rule):null;
  const deltaB=Math.max(0,base.beforeB-afterB);
  const dropPct=base.beforeB>0.01?(deltaB/base.beforeB)*100:0;
  totalDeltaB+=deltaB;
  totalBeforeB+=base.beforeB;
  perSiteImpact.push({
   id:sid,name:base.name,beforeB:base.beforeB,afterB,deltaB,dropPct,
   beforeSat:base.beforeSat,afterSat,hasFormula:Boolean(base.rule&&base.rule.formula!=='hdarea_v2'),
   removedTasks:dropTasksBySite[sid]||0,removedBytes:dropBytesBySite[sid]||0,
  });
 }
 perSiteImpact.sort((a,b)=>b.deltaB-a.deltaB||b.removedBytes-a.removedBytes||a.name.localeCompare(b.name));

 return {
  items,
  recommendedIds,
  recommendedCount:recommendedIds.size,
  recommendedTaskCount,
  keptRemovedTasks,
  keptRemovedBytes,
  allRemovedTasks,
  allRemovedBytes,
  totalReclaimBytes,
  totalAllocatedBytes,
  totalDeltaB,
  totalDropPct:totalBeforeB>0.01?(totalDeltaB/totalBeforeB)*100:0,
  perSiteImpact,
  touchedHighValueCount,
  stopReason,
 };
}

function getCachedEvaluation(resources,kept,sites,now){
 const keptKey=[...kept].sort().join('|');
 const wKey=`${optimizeWeights.bonus},${optimizeWeights.reuse},${optimizeWeights.upload},${optimizeWeights.size}`;
 const key=`${keptKey}#${optimizeProtectRareOfficial}#${wKey}#${now||0}`;
 if(optEvalCache.key===key&&optEvalCache.resources===resources&&optEvalCache.sites===sites&&optEvalCache.result){
  return optEvalCache.result;
 }
 const result=evaluateKeptResources(resources,kept,sites,{now,protectRareOfficial:optimizeProtectRareOfficial,weights:optimizeWeights});
 optEvalCache={key,resources,sites,result};
 return result;
}

function getCachedSimulation(items,kept,sites){
 const key=`${[...kept].sort().join('|')}#${optimizeMode}#${optimizeMaxLossPct}#${optimizeTargetGiB}`;
 if(optSimCache.key===key&&optSimCache.items===items&&optSimCache.result){
  return optSimCache.result;
 }
 const result=simulateOptimalCleanup(items,kept,sites,{
  mode:optimizeMode,maxLossPct:optimizeMaxLossPct,targetGiB:optimizeTargetGiB,
 });
 optSimCache={key,items,result};
 return result;
}

function updateCrossTabBadges(){
 const exBadge=$('#cross-tab-exclude-badge');
 const optBadge=$('#cross-tab-optimize-badge');
 if(exBadge){
  const n=typeof crossSelected!=='undefined'?crossSelected.size:0;
  exBadge.textContent=n?`已选 ${n}`:'';
  exBadge.classList.toggle('hidden',!n);
 }
 if(optBadge){
  const n=optimizeSelected.size;
  optBadge.textContent=n?`已选 ${n}`:'';
  optBadge.classList.toggle('hidden',!n);
 }
}

function setCrossActiveTab(tab){
 if(tab==='orphans'){
  showPage('disk');
  if(typeof setDiskView==='function')setDiskView('files');
  return;
 }
 crossActiveTab=tab==='optimize'?'optimize':'exclude';
 for(const btn of $$('#cross-mode-tabs [data-cross-tab]')){
  const active=btn.dataset.crossTab===crossActiveTab;
  btn.classList.toggle('active',active);
  btn.setAttribute('aria-selected',String(active));
 }
 $('#cross-exclude-pane')?.classList.toggle('hidden',crossActiveTab!=='exclude');
 $('#cross-optimize-pane')?.classList.toggle('hidden',crossActiveTab!=='optimize');
 const pickerTitle=$('#cross-picker-title');
 if(pickerTitle)pickerTitle.textContent=crossActiveTab==='optimize'?'评估范围（保留站）':'保留站点';
 const pickerNote=$('#cross-picker-subtitle');
 if(pickerNote){
  pickerNote.textContent=crossActiveTab==='optimize'
   ?'点击站点：仅对已选保留站点做综合价值评估（忽略未勾选站点）'
   :'点击站点，筛除关联资源';
 }
 updateCrossTabBadges();
 if(crossActiveTab==='optimize'){
  renderKeepOptimizer();
 }else{
  updateCrossSummary();
 }
}

function optimizeSelection(){
 const groups=crossResources(),chosen=groups.filter(g=>optimizeSelected.has(g.id));
 return {
  resource_ids:chosen.map(g=>g.id),
  keep_sites:[],
  hashes:[],
  orphan_paths:[],
  allow_protected:true,
 };
}

function optScoreTip(item){
 const sb=item.scoreBreakdown||{bonus:0,reuse:0,upload:0,size:0};
 const w=sb.weights||{bonusMax:40,reuseMax:25,uploadMax:20,sizeMax:15};
 const parts=[`魔力 ${sb.bonus}/${w.bonusMax}`];
 if(w.reuseMax>0)parts.push(`所选站复用 ${sb.reuse}/${w.reuseMax}`);
 parts.push(`上传活跃 ${sb.upload}/${w.uploadMax}`,`体积效率 ${sb.size}/${w.sizeMax}`);
 return `保留价值分（越高越值得留）：${parts.join(' · ')}`;
}

function optGridRow(item,isRec){
 return {
  id:item.id,
  title:item.title,
  search:item.search,
  hitSites:item.hitSites,
  keptSiteCount:item.keptSiteCount,
  keptTotalCount:item.keptTotalCount,
  valueScore:item.valueScore,
  tier:item.tier,
  tierLabel:item.tierLabel,
  scoreTip:optScoreTip(item),
  reasons:item.reasons,
  keptAPerGiB:item.keptAPerGiB,
  totalKeptMarginalB:item.totalKeptMarginalB,
  keptUploaded:item.keptUploaded,
  keptUploadMultiple:item.keptUploadMultiple,
  keptIdleDays:item.keptIdleDays,
  reclaimBytes:item.reclaimBytes,
  hasExternalHardlink:item.hasExternalHardlink,
  selectable:item.selectable,
  isRec,
 };
}

function applyOptTableFilter(){
 if(!optTableReady||!optTable)return;
 const q=optimizeSearch.trim().toLowerCase();
 optTable.setFilter(row=>{
  if(optimizeFilter==='recommended'&&!row.isRec)return false;
  if(optimizeFilter==='clean'&&!['anomaly','clean','borderline'].includes(row.tier))return false;
  if(optimizeFilter==='keep'&&row.tier!=='keep')return false;
  if(optimizeFilter==='selected'&&!optimizeSelected.has(row.id))return false;
  if(q&&!row.search.includes(q))return false;
  return true;
 });
 const total=optimizeLastResult?.items?.length||0;
 const active=optTable.getDataCount('active');
 $('#opt-list-count').textContent=`显示 ${number(active)} / ${number(total)} 份`;
}

function refreshOptRowStates(){
 if(!optTableReady)return;
 for(const input of $$('#opt-resource-table [data-opt-pick]')){
  const id=input.dataset.optPick;
  const checked=optimizeSelected.has(id);
  if(input.checked!==checked)input.checked=checked;
  input.closest('.tabulator-row')?.classList.toggle('cross-selected-row',checked);
 }
}

function ensureOptTable(rowsData){
 const host=$('#opt-resource-table');
 if(!host||typeof Tabulator==='undefined')return;
 if(optTable){
  if(optRenderedItems!==rowsData){
   optRenderedItems=rowsData;
   optTable.replaceData(rowsData).then(()=>{applyOptTableFilter();refreshOptRowStates();});
  }else{
   applyOptTableFilter();
   refreshOptRowStates();
  }
  return;
 }
 optRenderedItems=rowsData;
 optTable=new Tabulator(host,{
  data:rowsData,
  index:'id',
  layout:'fitColumns',
  height:'min(62vh, 560px)',
  placeholder:'当前筛选下没有匹配的资源。',
  rowFormatter:row=>{
   const d=row.getData(),el=row.getElement();
   el.classList.toggle('cross-selected-row',optimizeSelected.has(d.id));
   el.classList.toggle('opt-recommended-row',Boolean(d.isRec));
  },
  columns:[
   {title:'',field:'pick',width:42,minWidth:36,hozAlign:'center',headerSort:false,resizable:false,
    formatter:cell=>{
     const d=cell.getRow().getData(),checked=optimizeSelected.has(d.id);
     return `<input type="checkbox" data-opt-pick="${esc(d.id)}" ${checked?'checked':''} ${busy||!d.selectable?'disabled':''} aria-label="勾选 ${esc(d.title)}">`;
    }},
   {title:'资源与评估理由',field:'title',minWidth:220,widthGrow:2.4,
    formatter:cell=>{
     const d=cell.getRow().getData();
     const tags=(d.reasons||[]).map(r=>`<span class="ui-pill">${esc(r)}</span>`).join('');
     return `<button type="button" class="link-button opt-title-btn" data-opt-detail="${esc(d.id)}">${esc(d.title)}</button><div class="opt-reasons">${d.isRec?'<span class="ui-pill warn">推荐清理</span>':''}${tags}</div>`;
    }},
   {title:'所选站覆盖',field:'keptSiteCount',width:130,minWidth:105,sorter:'number',
    formatter:cell=>{
     const d=cell.getRow().getData();
     const chips=(d.hitSites||[]).map(sid=>`<span class="ui-pill subtle">${esc(siteName(sid))}</span>`).join('');
     return `<div class="site-chips">${chips}</div><small class="muted">${d.keptSiteCount}/${d.keptTotalCount} 所选站</small>`;
    }},
   {title:'保留价值 <small class="th-sub">越高越留</small>',field:'valueScore',width:145,minWidth:125,sorter:'number',
    formatter:cell=>{
     const d=cell.getRow().getData();
     const cls=d.tier==='anomaly'||d.tier==='clean'?'warn':d.tier==='borderline'?'':'good';
     return `<span class="ui-pill ${cls}" title="${esc(d.scoreTip)}">${d.valueScore} 分 · ${esc(d.tierLabel)}</span>`;
    }},
   {title:'魔力性价比',field:'keptAPerGiB',width:115,minWidth:95,sorter:'number',hozAlign:'right',
    formatter:cell=>{
     const d=cell.getRow().getData();
     const aStr=d.keptAPerGiB>0?`${d.keptAPerGiB.toFixed(2)} A/GiB`:'—';
     const mStr=d.totalKeptMarginalB>0.004?`-${d.totalKeptMarginalB.toFixed(2)}/h`:'~0/h';
     return `<span class="mono">${esc(aStr)}</span><br><small class="muted mono">${esc(mStr)}</small>`;
    }},
   {title:'所选站上传 / 静默',field:'keptUploaded',width:130,minWidth:105,sorter:'number',hozAlign:'right',
    formatter:cell=>{
     const d=cell.getRow().getData();
     const idle=d.keptIdleDays!=null?`${Math.round(d.keptIdleDays)}天静默`:'—';
     return `<span class="mono">${esc(bytes(d.keptUploaded))}</span><br><small class="muted mono">${d.keptUploadMultiple.toFixed(1)}× · ${esc(idle)}</small>`;
    }},
   {title:'可腾空间',field:'reclaimBytes',width:105,minWidth:88,sorter:'number',hozAlign:'right',
    formatter:cell=>{
     const d=cell.getRow().getData();
     return `<span class="mono">${esc(bytes(d.reclaimBytes))}</span>${d.hasExternalHardlink?'<br><small class="muted">有硬链</small>':''}`;
    }},
  ],
 });
 optTable.on('tableBuilt',()=>{optTableReady=true;applyOptTableFilter();refreshOptRowStates();});
 optTable.on('renderComplete',refreshOptRowStates);
}

function updateOptimizeMetricsUI(sim,evaluated,kept){
 const chosenItems=evaluated.filter(item=>optimizeSelected.has(item.id));
 const isSelectedView=chosenItems.length>0;
 const displaySim=isSelectedView
  ?simulateOptimalCleanup(chosenItems.map(i=>({...i,cleanable:true,valueScore:0})),kept,data?.sites||[],{mode:'target',targetGiB:9999999})
  :sim;

 $('#opt-kpi-count-label').textContent=isSelectedView?'已勾选清理':'建议清理';
 $('#opt-kpi-count').textContent=`${number(displaySim.recommendedCount)} 份`;
 $('#opt-kpi-count-sub').textContent=isSelectedView
  ?`方案建议 ${number(sim.recommendedCount)} 份 · 共 ${number(evaluated.length)} 份`
  :`共 ${number(evaluated.length)} 份在所选 ${kept.size} 站内`;
 $('#opt-kpi-reclaim').textContent=bytes(displaySim.totalReclaimBytes);
 $('#opt-kpi-reclaim-sub').textContent=isSelectedView
  ?'已勾选资源预计释放空间'
  :(optimizeMode==='target'?`目标 ${optimizeTargetGiB} GiB`:'预计释放真实磁盘空间');
 $('#opt-kpi-seeding').textContent=`所选站 -${number(displaySim.keptRemovedTasks)} 种 / -${bytes(displaySim.keptRemovedBytes)}`;
 $('#opt-kpi-seeding-sub').textContent=`全站 -${number(displaySim.allRemovedTasks)} 种 / -${bytes(displaySim.allRemovedBytes)}`;
 $('#opt-kpi-bonus').textContent=displaySim.totalDeltaB>0?`-${displaySim.totalDeltaB.toFixed(2)}/h`:'几乎无损';
 $('#opt-kpi-bonus-sub').textContent=displaySim.totalDropPct>0?`所选站合计基础时魔 -${displaySim.totalDropPct.toFixed(1)}%`:'所选站时魔保持稳定';

 const verdictEl=$('#opt-verdict');
 verdictEl.textContent=isSelectedView
  ?`当前按你的 ${chosenItems.length} 份勾选实时统计（取消勾选可切回自动方案建议）。`
  :sim.stopReason+(sim.touchedHighValueCount?`（注意：为凑够目标空间，其中 ${sim.touchedHighValueCount} 份已触及高价值建议保留区）`:'');
 verdictEl.classList.toggle('warning-text',!isSelectedView&&sim.touchedHighValueCount>0);

 const impBox=$('#opt-site-impacts');
 if(impBox){
  const maxGuard=Math.max(1,Number(optimizeMaxLossPct)||5);
  impBox.innerHTML=displaySim.perSiteImpact.map(p=>{
   const dropPct=Math.max(0,Number(p.dropPct)||0);
   const near=dropPct>=maxGuard*0.8;
   const deltaText=p.hasFormula?(p.deltaB>0.005?`-${p.deltaB.toFixed(2)}/h (-${dropPct.toFixed(1)}%)`:'无变化'):'无公式';
   const seedText=p.removedTasks>0?`-${number(p.removedTasks)} 种 · ${bytes(p.removedBytes)}`:'无减少';
   const satText=p.beforeSat!=null&&p.afterSat!=null?`饱和 ${Math.round(p.beforeSat)}%→${Math.round(p.afterSat)}%`:'';
   return `<div class="opt-impact-card${near?' near-limit':''}"><div class="opt-impact-top"><strong title="${esc(p.name)}">${esc(p.name)}</strong><span class="${p.deltaB>0.005?'has-drop':''}">${esc(deltaText)}</span></div><div class="opt-impact-sub"><span>${esc(seedText)}</span><span>${esc(satText)}</span></div></div>`;
  }).join('');
 }

 // Lean bottom action bar (no duplicate 4-card metrics)
 const bar=$('#optimize-cleanup');
 $('#cross-optimize-pane')?.classList.toggle('has-opt-selection',isSelectedView);
 $('#opt-clear-selection')?.classList.toggle('hidden',!isSelectedView);
 if(bar){
  bar.classList.toggle('hidden',!isSelectedView);
  if(isSelectedView){
   const summary=$('#optimize-sticky-summary');
   if(summary)summary.textContent=`已选 ${number(chosenItems.length)} 份 · 预计腾出 ${bytes(displaySim.totalReclaimBytes)} · 所选站 -${number(displaySim.keptRemovedTasks)} 种 / 全站 -${number(displaySim.allRemovedTasks)} 种`;
   const dis=busy||previewPending||!data?.files_complete||Boolean(data?.cache?.needs_refresh);
   $('#optimize-preview-tasks').disabled=dis;
   $('#optimize-preview-files').disabled=dis;
  }
 }
 updateCrossTabBadges();
}

function renderKeepOptimizer(){
 const page=$('#page-crossseed'),pane=$('#cross-optimize-pane');
 if(!pane||crossActiveTab!=='optimize'||page?.classList.contains('hidden')){
  updateCrossTabBadges();
  return;
 }
 const kept=crossSites||new Set();
 const complete=Boolean(data?.files_complete);
 const emptyEl=$('#optimize-empty');
 const bodyEl=$('#optimize-content');

 if(!complete||!kept.size){
  emptyEl.classList.remove('hidden');
  bodyEl.classList.add('hidden');
  const savedCount=(policy?.resource_keep_sites||[]).length;
  emptyEl.innerHTML=!complete
   ?'<span>请先读取任务文件明细，再进行保留站精简评估。</span>'
   :`<span>请先在上方「01 评估范围（保留站）」勾选 1 个或多个你想重点保留的站点。</span><div class="actions">${savedCount?'<button type="button" id="opt-use-saved-sites" class="button small">沿用已记住的保留站</button>':''}<button type="button" id="opt-open-picker" class="button small">展开站点选择器</button></div>`;
  $('#optimize-cleanup')?.classList.add('hidden');
  updateCrossTabBadges();
  return;
 }

 emptyEl.classList.add('hidden');
 bodyEl.classList.remove('hidden');

 const resources=crossResources();
 const evaluated=getCachedEvaluation(resources,kept,data?.sites||[],data?.captured_at);
 const sim=getCachedSimulation(evaluated,kept,data?.sites||[]);
 optimizeLastResult=sim;

 const validIds=new Set(evaluated.filter(x=>x.selectable).map(x=>x.id));
 for(const id of [...optimizeSelected])if(!validIds.has(id))optimizeSelected.delete(id);

 const applyBtn=$('#opt-apply-recommended');
 applyBtn.disabled=busy||!sim.recommendedCount;
 applyBtn.textContent=sim.recommendedCount?`一键勾选建议的 ${sim.recommendedCount} 份`:'当前无需清理';

 updateOptimizeMetricsUI(sim,evaluated,kept);

 const rowsData=evaluated.map(item=>optGridRow(item,sim.recommendedIds.has(item.id)));
 ensureOptTable(rowsData);
}

function toggleOptimizeItem(id){
 if(!optimizeLastResult||busy)return;
 const item=optimizeLastResult.items.find(x=>x.id===id);
 if(!item||!item.selectable)return;
 if(optimizeSelected.has(id))optimizeSelected.delete(id);else optimizeSelected.add(id);
 if(optimizeFilter==='selected')applyOptTableFilter();
 refreshOptRowStates();
 updateOptimizeMetricsUI(optimizeLastResult,optimizeLastResult.items,crossSites||new Set());
}

function syncOptWeightControls(){
 const w=resolveOptWeights(optimizeWeights,false);
 for(const k of ['bonus','reuse','upload','size']){
  const input=$(`#opt-w-${k}`);if(input&&Number(input.value)!==optimizeWeights[k])input.value=String(optimizeWeights[k]);
  const pct=$(`#opt-w-${k}-pct`);if(pct)pct.textContent=`${w[k+'Max']}%`;
 }
}

function openOptWeightsModal(){
 const w=resolveOptWeights(optimizeWeights,false);
 modal('保留价值权重与评分说明',`<div class="opt-weight-box">
  <div class="opt-weight-head">
   <strong>自定义 4 维权重（自动归一化为 100%，改动即时生效）</strong>
   <div id="opt-weight-presets" class="opt-preset-chips">
    <button type="button" class="text-button" data-weight-preset="default">均衡默认</button>
    <button type="button" class="text-button" data-weight-preset="bonus">魔力优先</button>
    <button type="button" class="text-button" data-weight-preset="reuse">复用优先</button>
    <button type="button" class="text-button" data-weight-preset="upload">上传优先</button>
   </div>
  </div>
  <div id="opt-weight-editor" class="opt-weight-grid">
   <label><span>魔力性价比 <b id="opt-w-bonus-pct">${w.bonusMax}%</b></span><input id="opt-w-bonus" data-opt-weight="bonus" type="range" min="0" max="100" step="5" value="${optimizeWeights.bonus}"></label>
   <label><span>所选站复用 <b id="opt-w-reuse-pct">${w.reuseMax}%</b></span><input id="opt-w-reuse" data-opt-weight="reuse" type="range" min="0" max="100" step="5" value="${optimizeWeights.reuse}"></label>
   <label><span>上传与活跃 <b id="opt-w-upload-pct">${w.uploadMax}%</b></span><input id="opt-w-upload" data-opt-weight="upload" type="range" min="0" max="100" step="5" value="${optimizeWeights.upload}"></label>
   <label><span>体积效率 <b id="opt-w-size-pct">${w.sizeMax}%</b></span><input id="opt-w-size" data-opt-weight="size" type="range" min="0" max="100" step="5" value="${optimizeWeights.size}"></label>
  </div>
  <div class="opt-guide-rules muted">
   <p><strong>1. 硬保护红线（不参与自动清理）：</strong>未完成/检查中任务、存在外部硬链接且可腾空间为 0 的资源、以及勾选保护时的稀缺官种（做种 ≤3 人）。</p>
   <p><strong>2. 四维打分（0～100 分，越高越值得留，仅统计已选保留站）：</strong>① <b>魔力性价比</b>：综合所选站合计 A/GiB 与边际时魔（≥92% 饱和站更侧重边际时魔），官种额外 +16 分；② <b>所选站复用</b>：跨越多站保留分越高（单站时自动按比例分给其余项）；③ <b>上传与活跃</b>：综合所选站分享率与最近活跃天数；④ <b>体积效率</b>：优先清理大体积低效种，留住小种吃满做种数加成。</p>
   <p><strong>3. 分级与最佳停手点：</strong>0 分红种置顶 · <b>&lt;42 分</b>建议清理 · <b>42～64 分</b>可按需清理 · <b>≥65 分</b>建议保留（稀缺官种保底 78 分）。自动模式实时扣减各站 A 值，触及魔力跌幅护栏（3%/5%/10%）、跌破 85% 饱和甜点区或碰到 ≥65 分资源即自动停手。</p>
  </div>
 </div>`,'bonus-rule-dialog');
 on('#opt-weight-editor','input',e=>{
  const k=e.target.dataset?.optWeight;if(!k)return;
  optimizeWeights={...optimizeWeights,[k]:Math.max(0,Math.min(100,Number(e.target.value)||0))};
  saveOptWeights();syncOptWeightControls();renderKeepOptimizer();
 });
 on('#opt-weight-presets','click',e=>{
  const btn=e.target.closest('[data-weight-preset]');if(!btn)return;
  const presets={default:{bonus:40,reuse:25,upload:20,size:15},bonus:{bonus:60,reuse:15,upload:15,size:10},reuse:{bonus:30,reuse:45,upload:15,size:10},upload:{bonus:25,reuse:20,upload:45,size:10}};
  const next=presets[btn.dataset.weightPreset];if(!next)return;
  optimizeWeights={...next};saveOptWeights();syncOptWeightControls();renderKeepOptimizer();
 });
}

function initKeepOptimizerEvents(){
 on('#opt-open-weights','click',openOptWeightsModal);
 on('#cross-mode-tabs','click',e=>{
  const btn=e.target.closest('[data-cross-tab]');
  if(btn)setCrossActiveTab(btn.dataset.crossTab);
 });
 on('#optimize-empty','click',e=>{
  if(e.target.closest('#opt-open-picker')){
   const details=$('.cross-picker-options');if(details)details.open=true;
   $('#cross-site-search')?.focus();
  }else if(e.target.closest('#opt-use-saved-sites')){
   crossSites=new Set(policy?.resource_keep_sites||[]);
   crossSelectionChanged();
  }
 });
 on('#opt-mode-toggle','click',e=>{
  const btn=e.target.closest('[data-opt-mode]');
  if(!btn)return;
  optimizeMode=btn.dataset.optMode;
  for(const b of $$('#opt-mode-toggle [data-opt-mode]'))b.classList.toggle('active',b.dataset.optMode===optimizeMode);
  $('#opt-guardrail-wrap')?.classList.toggle('hidden',optimizeMode!=='optimal');
  $('#opt-target-wrap')?.classList.toggle('hidden',optimizeMode!=='target');
  renderKeepOptimizer();
 });
 on('#opt-guardrail','change',e=>{optimizeMaxLossPct=Number(e.target.value)||5;renderKeepOptimizer();});
 on('#opt-target-gib','input',e=>{const v=Number(e.target.value);if(Number.isFinite(v)&&v>0){optimizeTargetGiB=v;renderKeepOptimizer();}});
 on('#opt-target-presets','click',e=>{
  const btn=e.target.closest('[data-opt-target]');
  if(!btn)return;
  optimizeTargetGiB=Number(btn.dataset.optTarget)||500;
  const input=$('#opt-target-gib');if(input)input.value=String(optimizeTargetGiB);
  renderKeepOptimizer();
 });
 on('#opt-protect-rare','change',e=>{optimizeProtectRareOfficial=e.target.checked;renderKeepOptimizer();});
 on('#opt-filter','change',e=>{optimizeFilter=e.target.value;applyOptTableFilter();});
 on('#opt-search','input',e=>{
  optimizeSearch=e.target.value;
  clearTimeout(optSearchTimer);
  optSearchTimer=setTimeout(()=>applyOptTableFilter(),150);
 });
 on('#opt-apply-recommended','click',()=>{
  if(!optimizeLastResult)return;
  optimizeSelected=new Set(optimizeLastResult.recommendedIds);
  if(optimizeFilter==='selected')applyOptTableFilter();
  refreshOptRowStates();
  updateOptimizeMetricsUI(optimizeLastResult,optimizeLastResult.items,crossSites||new Set());
  if(optimizeSelected.size)toast(`已勾选建议清理的 ${optimizeSelected.size} 份资源，请点击底部预览核对后再执行`);
 });
 on('#opt-clear-selection','click',()=>{
  optimizeSelected.clear();
  if(optimizeFilter==='selected')applyOptTableFilter();
  refreshOptRowStates();
  if(optimizeLastResult)updateOptimizeMetricsUI(optimizeLastResult,optimizeLastResult.items,crossSites||new Set());
 });
 on('#optimize-clear-sticky','click',()=>{
  optimizeSelected.clear();
  if(optimizeFilter==='selected')applyOptTableFilter();
  refreshOptRowStates();
  if(optimizeLastResult)updateOptimizeMetricsUI(optimizeLastResult,optimizeLastResult.items,crossSites||new Set());
 });
 on('#opt-resource-table','click',e=>{
  const detailBtn=e.target.closest('[data-opt-detail]');
  if(detailBtn){openCrossGroup(detailBtn.dataset.optDetail);return;}
  const box=e.target.closest('[data-opt-pick]');
  if(box){e.stopPropagation();toggleOptimizeItem(box.dataset.optPick);return;}
  if(e.target.closest('button,a,select,input'))return;
  const row=e.target.closest('.tabulator-row');
  const pick=row?.querySelector('[data-opt-pick]');
  if(pick)toggleOptimizeItem(pick.dataset.optPick);
 });
 on('#optimize-preview-tasks','click',()=>previewSelection(false,optimizeSelection()));
 on('#optimize-preview-files','click',()=>previewSelection(true,optimizeSelection()));
}
