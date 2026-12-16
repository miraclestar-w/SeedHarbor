'use strict';
const appearanceKey='seedharbor.appearance';
const ACCENT_CHOICES=[
 ['default','极简黑','qui 默认中性极简风','#fafafa','#09090b'],
 ['slate','午夜蓝','qui 蓝灰极简主题','#38bdf8','#082f49'],
 ['emerald','翡翠绿','qui 柔和翡翠主题','#34d399','#052e16'],
 ['violet','极光紫','qui 深邃紫调主题','#a78bfa','#1e1b4b'],
 ['amber','琥珀金','qui 暖调琥珀主题','#fbbf24','#451a03'],
 ['rose','玫瑰红','qui 现代玫瑰主题','#fb7185','#4c0519'],
];
const ACCENT_KEYS=ACCENT_CHOICES.map(x=>x[0]);
function normalizeAppearance(value){return {theme:['dark','light'].includes(value?.theme)?value.theme:'dark',layout:['compact','comfortable','focus'].includes(value?.layout)?value.layout:'compact',accent:ACCENT_KEYS.includes(value?.accent)?value.accent:'default'};}
function readAppearance(){try{return normalizeAppearance(JSON.parse(localStorage.getItem(appearanceKey)));}catch{return normalizeAppearance();}}
let appearance=readAppearance();
function applyAppearance(){
 document.documentElement.dataset.theme=appearance.theme;document.documentElement.dataset.layout=appearance.layout;document.documentElement.dataset.accent=appearance.accent;
 const themeMeta=document.querySelector('meta[name="theme-color"]');if(themeMeta)themeMeta.content=appearance.theme==='light'?'#f3f4f6':'#0d0e10';
 const schemeMeta=document.querySelector('meta[name="color-scheme"]');if(schemeMeta)schemeMeta.content=appearance.theme;
}
applyAppearance();
function chooseAppearance(key,value){
 appearance=normalizeAppearance({...appearance,[key]:value});applyAppearance();
 try{localStorage.setItem(appearanceKey,JSON.stringify(appearance));}catch{toast('外观已切换；浏览器禁止本地存储，下次打开将恢复默认。');}
 updateAppearanceChoices();
 requestAnimationFrame(()=>{if(typeof crossTableReady!=='undefined'&&crossTableReady){crossTable.redraw(true);for(const row of crossTable.getRows('visible'))row.normalizeHeight();}});
}
function updateAppearanceChoices(){
 for(const b of document.querySelectorAll('[data-appearance-key]'))b.setAttribute('aria-pressed',String(appearance[b.dataset.appearanceKey]===b.dataset.appearanceValue));
 const lang=typeof getLang==='function'?getLang():'zh-CN';
 for(const b of document.querySelectorAll('[data-lang-choice]'))b.setAttribute('aria-pressed',String(b.dataset.langChoice===lang));
}
function accentChoicesMarkup(){
 return ACCENT_CHOICES.map(([key,label,desc])=>`<button type="button" class="accent-choice-btn" data-appearance-key="accent" data-appearance-value="${key}" title="${desc}"><i class="accent-dot"></i><span>${label}</span></button>`).join('');
}
function openAppearance(){
 modal('界面外观',`<p class="muted">即时切换，自动记住。只调整显示，不改变筛选与清理设置。</p><section class="appearance-section"><h3>配色</h3><div class="theme-choices"><button type="button" data-appearance-key="theme" data-appearance-value="dark"><i class="theme-swatch swatch-dark"></i><span>曜石黑<small>低亮度 · 深色工作区</small></span></button><button type="button" data-appearance-key="theme" data-appearance-value="light"><i class="theme-swatch swatch-light"></i><span>月光白<small>柔和浅灰 · 清晰文字</small></span></button></div></section><section class="appearance-section"><h3>重点色</h3><div class="accent-choices">${accentChoicesMarkup()}</div></section><section class="appearance-section"><h3>版式</h3><div class="layout-choices">${[['compact','紧凑','窄侧栏、小卡片，适合批量整理'],['comfortable','舒展','标准侧栏、适度留白，便于浏览'],['focus','专注','图标侧栏、更宽工作区，适合筛选']].map(([key,label,description])=>`<button type="button" data-appearance-key="layout" data-appearance-value="${key}"><span class="layout-preview preview-${key}" aria-hidden="true"><i></i><span><b></b><b></b><b></b><b></b><b></b><b></b></span></span><strong>${label}</strong><small>${description}</small></button>`).join('')}</div></section><section class="appearance-section"><h3>语言 / Language</h3><div class="theme-choices"><button type="button" data-lang-choice="zh-CN"><span>简体中文<small>默认界面语言</small></span></button><button type="button" data-lang-choice="en"><span>English<small>English interface</small></span></button></div></section><p class="appearance-footnote">手机端统一使用紧凑排版与底部导航；配色仍可自由切换。</p><a class="text-button" href="/static/help.html" target="_blank" rel="noopener">打开使用说明 ↗</a>${accessMode==='password'?'<button id="appearance-logout" class="button secondary">退出登录</button>':''}`,'appearance-dialog');
 updateAppearanceChoices();if($('#appearance-logout'))on('#appearance-logout','click',logout);
}
function bindAppearance(){
 on('#appearance-button','click',openAppearance);
 const settingsAccents=$('#settings-accent-choices');
 if(settingsAccents){settingsAccents.innerHTML=accentChoicesMarkup();updateAppearanceChoices();settingsAccents.addEventListener('click',e=>{const b=e.target.closest('[data-appearance-key]');if(b)chooseAppearance(b.dataset.appearanceKey,b.dataset.appearanceValue);});}
 on('#dialog-body','click',e=>{const b=e.target.closest('[data-appearance-key]');if(b){chooseAppearance(b.dataset.appearanceKey,b.dataset.appearanceValue);return;}const lang=e.target.closest('[data-lang-choice]');if(lang&&typeof setLang==='function'){setLang(lang.dataset.langChoice);updateAppearanceChoices();}});
}
