const assert=require('node:assert/strict'),test=require('node:test'),vm=require('node:vm'),fs=require('node:fs');
const context=vm.createContext({Set});
vm.runInContext(`const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));`+fs.readFileSync('qbclean/static/releases.js','utf8')+fs.readFileSync('qbclean/static/crossseed.js','utf8')+'\nglobalThis.logic={releasePresentation,officialBadge,officialOriginCell,releaseDetail,matchesCrossColumns,resourceFilterLabels,crossGridRows};',context);
const {releasePresentation,officialBadge,officialOriginCell,releaseDetail,matchesCrossColumns,resourceFilterLabels,crossGridRows}=context.logic;
const group=(id,label,name=label)=>({group:name,site_id:id,site_name:label,label,source:'catalog',evidence:[{name:'Movie.2024.1080p-'+name,source:'task'}]});
test('compact badge deduplicates station while retaining source groups in explanation',()=>{
 const r={groups:[group('a','A','GroupOne'),group('a','A','GroupTwo')],tags:['蓝光','1080p']},p=releasePresentation(r);
 assert.equal(p.label,'官种 · A');assert.deepEqual(Array.from(p.origin),['@matched','a']);assert.match(p.hint,/GroupOne.*GroupTwo/);
 assert.ok(!officialBadge(p).includes('蓝光'));assert.match(releaseDetail(r),/蓝光/);
});
test('mixed releases never claim a single originating station for an entire collection',()=>{
 const p=releasePresentation({groups:[group('a','A'),group('b','B')]});
 assert.equal(p.label,'含官种 · A / B');assert.ok(p.origin.includes('@mixed'));
});
test('unknown group is not labeled official, and evidence is escaped',()=>{
 const r={groups:[{group:'Unknown',site_id:'',evidence:[{name:'<img onerror=alert(1)>',source:'file'}]}]};
 assert.equal(officialBadge(releasePresentation(r)),'');assert.match(releaseDetail(r),/归属待确认/);assert.ok(!releaseDetail(r).includes('<img'));
});
test('official origin and format filters intersect with current station filters',()=>{
 const row={release_origin:['@matched','a'],release_tags:['蓝光','1080p'],sites:['b'],amount:4096};
 assert.equal(matchesCrossColumns(row,{release_origin:{values:['a']},release_tags:{values:['蓝光']},sites:{values:['b']}}),true);
 assert.equal(matchesCrossColumns(row,{release_origin:{values:['b']}}),false);
 assert.equal(matchesCrossColumns(row,{release_tags:{values:['Remux']}}),false);
 const labels=resourceFilterLabels({release_origin:{values:['@unmatched']},release_tags:{values:['蓝光']}},'','all',false,x=>x);
 assert.equal(labels[0].text,'官种归属：未识别官种');assert.equal(labels[1].text,'文件名标签：蓝光');
});
test('lightweight grid carries official filters without full evidence trees',()=>{
 const row=crossGridRows([{display:{save_path:'/nas'},releaseInfo:{label:'官种 · A'},release_origin:['@matched','a'],release_tags:['蓝光'],release:{groups:[{evidence:['heavy']}]} }])[0];
 assert.equal(row.releaseInfo.label,'官种 · A');assert.deepEqual(Array.from(row.release_tags),['蓝光']);assert.equal(row.release,undefined);
});

test('dedicated origin cell lists every site without collapsing names',()=>{
 const p=releasePresentation({groups:[group('a','HDHome'),group('b','CHDBits'),group('c','M-Team')]});
 const html=officialOriginCell(p);
 for(const name of ['HDHome','CHDBits','M-Team'])assert.ok(html.includes(name));
 assert.equal((html.match(/official-origin-chip/g)||[]).length,3);
 assert.ok(!html.includes('+2'));
});
