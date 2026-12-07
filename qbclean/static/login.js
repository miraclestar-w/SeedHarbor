'use strict';
document.querySelector('#login-form').addEventListener('submit', async event => {
 event.preventDefault();
 const button=event.target.querySelector('button'),error=document.querySelector('#login-error');
 button.disabled=true;button.textContent='正在登录…';error.textContent='';
 try{
  const response=await fetch('/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:event.target.elements.password.value})});
  const result=await response.json();
  if(!response.ok)throw Error(result.detail||'暂时无法登录');
  event.target.reset();location.replace('/');
 }catch(e){error.textContent=e.message||'连接失败，请稍后重试';}
 finally{button.disabled=false;button.textContent='进入工作台';}
});
