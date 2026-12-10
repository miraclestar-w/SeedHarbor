const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const {translateText}=require('../qbclean/static/i18n.js');

function harness(){
 const nodes=new Map(),tabs=['all','known','pending','manual'].map(siteView=>({dataset:{siteView}}));
 const node=s=>{if(!nodes.has(s))nodes.set(s,{value:'',innerHTML:'',classList:{toggle(){}},addEventListener(){},showModal(){this.open=true}});return nodes.get(s);};
 const context=vm.createContext({URL,Date,structuredClone,Set,window:{addEventListener(){}},document:{querySelector:node,querySelectorAll:s=>s==='#site-view-tabs [data-site-view]'?tabs:[]},setTimeout(){},clearTimeout(){}});
 const app=fs.readFileSync('qbclean/static/app.js','utf8');
 vm.runInContext(app.slice(0,app.indexOf("on('body'")),context);
 return {run:code=>vm.runInContext(code,context),node,tabs};
}
const source='https://site.invalid/news/anniversary';
test('anniversaries use calendar days across year rollover and daylight saving time',()=>{
 const h=harness();
 const info=(date,now,founded=2000)=>h.run(`anniversaryInfo({anniversary:${JSON.stringify(date)},founded:${founded},anniversary_source:${JSON.stringify(source)}},new Date(${now}))`);
 assert.equal(info('01-01','2026,11,31,23,59').days,1);
 assert.equal(info('01-01','2026,11,31').years,27);
 assert.equal(info('12-08','2026,11,8,23,59').days,0);
 assert.equal(info('01-07','2026,11,8').soon,true);
 assert.equal(info('01-08','2026,11,8').soon,false);
 const old=process.env.TZ;
 try{
  process.env.TZ='America/New_York';
  assert.equal(info('03-09','2026,2,7').days,2);
  assert.equal(info('11-02','2026,9,31').days,2);
 }finally{if(old===undefined)delete process.env.TZ;else process.env.TZ=old;}
});
test('Feb 29 is never silently celebrated on March 1 and invalid dates stay hidden',()=>{
 const h=harness();
 const leap=h.run(`anniversaryInfo({anniversary:'02-29',founded:2000,anniversary_source:'${source}'},new Date(2026,1,28))`);
 assert.equal(leap.days,731);assert.equal(leap.years,28);assert.equal(leap.soon,false);
 for(const date of ['02-30','04-31','00-01','01-00','13-01','1-01']){
  assert.equal(h.run(`anniversaryInfo({anniversary:'${date}',anniversary_source:'${source}'})`),null);
 }
 assert.equal(h.run("anniversaryInfo({anniversary:'12-08',founded:2010},new Date(2026,11,8))"),null);
 assert.equal(h.run(`anniversaryInfo({anniversary:'12-08',anniversary_source:'${source}'},new Date('invalid'))`),null);
 assert.equal(h.run(`anniversaryInfo({anniversary:'12-08',founded:9999,anniversary_source:'${source}'},new Date(2026,11,8)).years`),0);
});
test('homepage links reject credentials, query tokens, malformed addresses and script protocols',()=>{
 const h=harness();
 for(const url of [null,12,'javascript:alert(1)','//site.invalid','https://[broken/','https://site.invalid:99999/',
  'https://user:secret@site.invalid','https://@site.invalid','https://site.invalid/?token=secret',
  'https://site.invalid/#secret','https://site.invalid/\npath','https://site.invalid\\@other.invalid']){
  assert.equal(h.run(`safeHomepageUrl(${JSON.stringify(url)})`),'',String(url));
 }
 assert.equal(h.run("safeHomepageUrl(' https://site.invalid/path ')"),'https://site.invalid/path');
 assert.equal(h.run("safeHomepageUrl('http://site.invalid:8080/')"),'http://site.invalid:8080/');
});
test('site tabs count only active sites and specialty searches find matching cards',()=>{
 const h=harness();
 h.run(`visibleStorageSite=s=>s.count>0;stationProfile=s=>s.profile;profileBadge=()=>'';
  measuredStorage=()=>null;occupancyText=()=>'-';compareStations=()=>0;renderSiteSaveState=()=>{};
  policy={sites:{},aliases:{}};data={summary:{trackers:3},sites:[
   {id:'a',name:'Music',count:1,recognized:true,matches:[],hosts:[],aka:[],profile:{tags:['音乐']}},
   {id:'b',name:'Films',count:1,recognized:false,matches:[{match:'manual'}],hosts:[],aka:[],profile:{tags:['影视']}},
   {id:'c',name:'Empty',count:0,recognized:true,matches:[],hosts:[],aka:[],profile:{tags:[]}}
  ]};`);
 h.node('#site-group').value='all';h.node('#site-search').value='音乐';h.run('renderSites(false)');
 assert.match(h.node('#site-cards').innerHTML,/Music/);assert.doesNotMatch(h.node('#site-cards').innerHTML,/Films|Empty/);
 assert.match(h.tabs[0].innerHTML,/>2</);assert.match(h.tabs[1].innerHTML,/>1</);
 assert.match(h.tabs[2].innerHTML,/>1</);assert.match(h.tabs[3].innerHTML,/>1</);
});
test('anniversary text and source affordances translate without leaving Chinese fragments',()=>{
 for(const [zh,en] of [['今天站庆 · 10 周年','Anniversary Today · 10 years'],
  ['30 天后站庆 · 20 周年','Anniversary in 30 days · 20 years'],
  ['1 天后站庆','Anniversary in 1 day'],['来源 ↗','Source ↗']])assert.equal(translateText(zh),en);
});
