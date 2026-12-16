'use strict';

// Read results belong to the latest request for that resource. Mutations are
// never aborted: losing an HTTP response does not cancel a server operation.
const requestRevisions=new Map();
function latestRequest(key){
 const revision=(requestRevisions.get(key)||0)+1;requestRevisions.set(key,revision);
 return {current:()=>requestRevisions.get(key)===revision};
}
function dialogSession(){
 const revision=dialogRevision,dialog=$('#dialog');
 const current=()=>dialog.open&&dialogRevision===revision;
 return {current,close:()=>{if(current())dialog.close();}};
}
// A background result may open only while the user stays in its original view.
// Closing the source dialog is allowed; opening any other dialog invalidates it.
function backgroundView(){
 const revision=dialogRevision,view=page,navigation=pageRevision;
 return {current:()=>dialogRevision===revision&&page===view&&pageRevision===navigation&&!$('#dialog').open&&!$('#cross-coverage-panel')?.open};
}
const pendingDialogActions=new Set();
function dialogAction(selector,action,key=selector){
 const session=dialogSession();let pending=false;
 return async(...args)=>{
  if(pending||!session.current())return;
  if(busy)throw Error('请等待当前操作完成');
  if(pendingDialogActions.has(key))throw Error('上一项保存尚未完成，请稍候');
  const root=$(selector),controls=[...(root?.elements||[root])].filter(Boolean),disabled=controls.map(el=>el.disabled);
  pending=true;pendingDialogActions.add(key);controls.forEach(el=>el.disabled=true);
  try{return await action(session,...args);}
  finally{pending=false;pendingDialogActions.delete(key);controls.forEach((el,i)=>el.disabled=disabled[i]);}
 };
}
function pathCopyButton(path){return path?`<button type="button" class="text-button path-copy" data-copy-path="${esc(path)}" aria-label="复制路径 ${esc(path)}" title="复制完整路径">复制</button>`:'';}
async function copyPath(value){
 try{await navigator.clipboard.writeText(value);toast('完整路径已复制');}
 catch{
  // Clipboard APIs are unavailable on some LAN HTTP pages and WebViews.
  modal('复制完整路径','<p class="muted">当前环境不允许直接写入剪贴板，可复制下方已选中的完整路径。</p><textarea id="copy-path-value" readonly aria-label="完整路径"></textarea>');
  const field=$('#copy-path-value');field.value=value;field.focus();field.select();
 }
}
function editableTarget(target){return Boolean(target?.closest('input,textarea,select,[contenteditable]:not([contenteditable="false"]),[role="textbox"]'));}
function searchShortcut(event){
 if(event.key!=='/'||event.ctrlKey||event.metaKey||event.altKey||event.isComposing||editableTarget(event.target)||document.querySelector('dialog[open]'))return;
 const selector={crossseed:'#cross-task-search',sites:'#site-search','site-manager':'#directory-search',disk:'#disk-search'}[page];
 const input=selector&&$(selector);if(!input||input.disabled||!input.getClientRects().length)return;
 event.preventDefault();input.focus();input.select();
}
