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
