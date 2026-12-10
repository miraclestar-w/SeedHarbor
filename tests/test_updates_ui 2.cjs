const {test}=require('node:test');
const assert=require('node:assert/strict');
const {updateView}=require('../qbclean/static/updates.js');
test('only a verified available desktop package exposes installation',()=>{
 for(const info of [{status:'error'}, {status:'available',can_install:false,release:{version:'1.0.0',installable:true}}, {status:'available',can_install:true,release:{installable:false}}, {status:'downloading',can_install:true,release:{installable:true}}])assert.equal(updateView(info).canInstall,false);
 assert.equal(updateView({status:'available',can_install:true,release:{version:'1.0.0',installable:true}}).canInstall,true);
});
test('private release errors never appear as the latest version',()=>{
 const view=updateView({status:'error',version:'0.1.0rc2',message:'仓库可能为私有'});
 assert.equal(view.available,false);assert.equal(view.canInstall,false);assert.equal(view.label,'v0.1.0rc2');
});
test('check download and install all have progress states',()=>{
 for(const status of ['checking','downloading','installing'])assert.equal(updateView({status}).working,true);
 for(const status of ['idle','error','available','current'])assert.equal(updateView({status}).working,false);
});

const vm=require('node:vm'),fs=require('node:fs');
function updatesHarness(){
 const nodes=new Map(),handlers=new Map(),calls=[];
 const node=key=>{if(!nodes.has(key))nodes.set(key,{value:'',checked:false,disabled:false,open:false,textContent:'',classList:{toggle(){}},close(){this.open=false}});return nodes.get(key);};
 const context=vm.createContext({$:node,busy:false,dialogRevision:0,page:'settings',pageRevision:0,jobGeneration:0,jobResultView:null,lastJobId:'',setTimeout:()=>0,clearTimeout(){},siteRulesDirty:()=>false,toast:()=>{},notice:()=>{},poll:async()=>{},on:(key,event,fn)=>handlers.set(key+':'+event,fn),api:async path=>{calls.push(path);return {version:'0.1.0rc2',status:'idle',desktop:true};}});
 context.submitJobRequest=(...args)=>context.api(...args);
 context.setBusy=value=>context.busy=value;
 context.modal=(title,html)=>{context.dialogRevision++;node('#dialog').open=true;node('#dialog-title').textContent=title;node('#dialog-body').innerHTML=html;};
 vm.runInContext(fs.readFileSync('qbclean/static/ui-state.js','utf8')+fs.readFileSync('qbclean/static/updates.js','utf8'),context);
 return {context,node,calls,event:(key,event)=>handlers.get(key+':'+event)(),run:code=>vm.runInContext(code,context)};
}
test('update status loading does not replace a dialog opened later',async()=>{
 const h=updatesHarness();let finish;h.context.api=()=>new Promise(r=>finish=r);
 const pending=h.context.openUpdates();assert.match(h.node('#dialog-body').innerHTML,/正在读取/);
 h.context.modal('站点设置','未保存');finish({version:'new',status:'idle'});await pending;
 assert.equal(h.node('#dialog-title').textContent,'站点设置');assert.equal(h.node('#dialog-body').innerHTML,'未保存');
 assert.equal(h.node('#update-version').textContent,'vnew');
});
test('update preference save invalidates older reads and serializes further changes',async()=>{
 const h=updatesHarness();await h.context.openUpdates();let finishRead,finishSave;const calls=[];
 h.context.api=path=>{calls.push(path);return new Promise(r=>{if(path==='updates')finishRead=r;else finishSave=r})};
 const reading=h.context.refreshUpdates();h.node('#update-prerelease').checked=true;
 const saving=h.event('#update-prerelease','change');await h.event('#update-automatic','change');assert.deepEqual(calls,['updates','updates/settings']);assert.equal(h.node('#update-check').disabled,true);
 finishSave({version:'new',status:'idle',desktop:true,prereleases:true});await saving;
 finishRead({version:'old',status:'available',prereleases:false});await reading;
 assert.equal(h.run('updateInfo.version'),'new');assert.equal(h.node('#update-prerelease').checked,true);assert.equal(h.node('#update-check').disabled,false);
});
test('update installation locks immediately across repeated clicks and reopened windows',async()=>{
 const h=updatesHarness();const available={version:'old',status:'available',can_install:true,desktop:true,release:{version:'new',installable:true}};
 h.context.api=async()=>available;await h.context.openUpdates();let finish;const calls=[];
 h.context.api=path=>{calls.push(path);return path==='updates/install'?new Promise(r=>finish=r):Promise.resolve({status:'downloading',version:'old'})};
 const installing=h.event('#update-install','click');assert.equal(h.context.busy,true);
 await h.event('#update-install','click');await h.context.openUpdates();await h.event('#update-install','click');assert.deepEqual(calls,['updates/install']);
 finish({id:'install'});await installing;assert.equal(h.context.lastJobId,'install');assert.equal(h.node('#update-install').disabled,true);
});
test('failed update preferences restore the saved checkbox values and remain retryable',async()=>{
 const h=updatesHarness();await h.context.openUpdates();h.context.api=async()=>{const e=Error('rejected');e.status=409;throw e;};
 h.node('#update-prerelease').checked=true;await assert.rejects(h.event('#update-prerelease','change'),/rejected/);
 assert.equal(Boolean(h.node('#update-prerelease').checked),false);assert.equal(h.node('#update-prerelease').disabled,false);
});
