'use strict';

let directory = null;
let directoryCatalog = new Map();
let directoryStatus = 'all';
let directoryPending = false;
const directorySelection = new Set();

function directoryMatches(site, query, source) {
  const search = query.trim().toLowerCase();
  if (search.startsWith('id:')) {
    return (site.site_id || site.id).toLowerCase().includes(search.slice(3).trim());
  }
  return !search || [site.site_id || site.id, site.name, site.homepage, site.note, site.category, source?.name,
    ...(source?.aka || []), ...(source?.hosts || [])]
    .some(value => value && value.toLowerCase().includes(search));
}

function directorySources() {
  const sources = new Map(directoryCatalog);
  for (const site of data?.sites || []) {
    if (site.count > 0) sources.set(site.id, site);
  }
  return sources;
}

function directoryIcon(entry, source) {
  return siteIcon({name:entry.name, recognized:true, icon:source?.icon});
}

function renderSiteShortcuts() {
  const bar = $('#site-shortcuts');
  const entries = (directory || stationProfiles.directory)?.sites.filter(entry => entry.enabled) || [];
  const sources = new Map((data?.sites || []).map(site => [site.id, site]));
  bar.classList.toggle('hidden', !entries.length);
  bar.innerHTML = entries.map(entry => {
    const source = sources.get(entry.site_id);
    const label = directoryIcon(entry, source || directoryCatalog.get(entry.site_id)) + `<span data-no-i18n>${esc(entry.name)}</span>`;
    const url = safeHomepageUrl(entry.homepage);
    if (url) return `<a href="${esc(url)}" title="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    if (source) return `<button data-site-detail="${esc(entry.site_id)}">${label}</button>`;
    return `<button data-go="site-manager">${label}</button>`;
  }).join('');
}

function setDirectoryPending(pending) {
  directoryPending = pending;
  for (const id of ['directory-add','directory-custom','directory-reload']) {
    $('#'+id).disabled = pending || (!directory && id !== 'directory-reload');
  }
  $('#directory-list').inert = pending;
  $('#directory-batch').inert = pending;
}

async function loadSiteManager() {
  if (directoryPending) return;
  setDirectoryPending(true);
  $('#directory-info').textContent = '正在读取站点清单…';
  try {
    const {catalog, ...result} = await api('site-manager');
    directoryCatalog = new Map(catalog.map(site => [site.id, site]));
    applyDirectory(result);
  } catch (error) {
    $('#directory-info').textContent = error.message;
  } finally {
    setDirectoryPending(false);
  }
}

function applyDirectory(result) {
  directory = result;
  stationProfiles.directory = result;
  directorySelection.clear();
  const category = $('#directory-category');
  const categories = [...new Set(result.sites.map(entry => entry.category).filter(Boolean))].sort();
  const previous = category.value;
  category.innerHTML = '<option value="">全部分类</option>' +
    categories.map(name => `<option value="${esc(name)}">${esc(name)}</option>`).join('');
  category.value = categories.includes(previous) ? previous : '';
  renderSiteShortcuts();
  renderDirectory();
}

async function saveDirectory(sites, session, resetFilters = false) {
  if (directoryPending) return;
  setDirectoryPending(true);
  try {
    const result = await api('site-manager', {revision:directory.revision, sites});
    if (resetFilters) {
      directoryStatus = 'all';
      $('#directory-search').value = '';
      $('#directory-category').value = '';
    }
    applyDirectory(result);
    session?.close();
    toast('站点清单已保存');
  } catch (error) {
    if (session?.current()) $('#directory-error').textContent = error.message;
    else $('#directory-info').textContent = error.message;
  } finally {
    setDirectoryPending(false);
  }
}

function renderDirectorySelection() {
  const checks = $$('#directory-list [data-pick]');
  const all = $('#directory-all');
  if (all) {
    all.checked = checks.length > 0 && checks.every(box => box.checked);
    all.indeterminate = !all.checked && directorySelection.size > 0;
  }
  $('#directory-batch').classList.toggle('hidden', !directorySelection.size);
  $('#directory-count').textContent = `已选 ${number(directorySelection.size)} 个站点`;
}

function directoryRow(entry, source, index, count, canMove) {
  const id = esc(entry.site_id);
  const url = safeHomepageUrl(entry.homepage);
  const link = url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(url)}">${esc(url.replace(/^https?:\/\//i, '').replace(/\/$/, ''))} ↗</a>` : '<span class="muted">未设主页</span>';
  const tasks = source?.count ? `<button class="text-button" data-site-tasks="${id}">${number(source.count)} 个任务</button>` : '<span class="muted">暂无任务</span>';
  return `<div class="directory-row" data-entry="${id}">
    <input type="checkbox" data-pick="${id}" aria-label="选择 ${esc(entry.name)}" ${directorySelection.has(entry.site_id)?'checked':''}>
    <div class="directory-name">${directoryIcon(entry, source)}
      <div data-no-i18n><strong>${esc(entry.name)}</strong>${entry.note?`<small title="${esc(entry.note)}">${esc(entry.note)}</small>`:''}</div>
    </div>
    <div class="directory-address">${link}</div>
    <span class="directory-label">${esc(entry.category || '未分类')}</span>
    <div class="directory-tasks">${tasks}</div>
    <button class="directory-switch" role="switch" aria-label="${esc(entry.name)} 常用站点" aria-checked="${entry.enabled}" data-action="toggle">${entry.enabled?'已启用':'已停用'}</button>
    <div class="directory-actions">
      <button class="icon-button" data-action="up" aria-label="上移" title="${canMove?'上移':'清空筛选后排序'}" ${!canMove||!index?'disabled':''}>↑</button>
      <button class="icon-button" data-action="down" aria-label="下移" title="${canMove?'下移':'清空筛选后排序'}" ${!canMove||index===count-1?'disabled':''}>↓</button>
      <button class="text-button" data-action="edit">编辑</button>
      <button class="text-button" data-action="remove">移出</button>
    </div>
  </div>`;
}

function renderDirectory() {
  if (!directory) return;
  const entries = directory.sites;
  const query = $('#directory-search').value;
  const category = $('#directory-category').value;
  const sources = directorySources();
  const enabled = entries.filter(entry => entry.enabled).length;
  const counts = {all:entries.length, enabled, disabled:entries.length - enabled};
  for (const tab of $$('#directory-tabs button')) {
    const active = directoryStatus === tab.dataset.status;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-pressed', String(active));
    tab.querySelector('b')?.remove();
    tab.insertAdjacentHTML('beforeend', `<b class="tab-count">${number(counts[tab.dataset.status])}</b>`);
  }
  const rows = entries.filter(entry =>
    (directoryStatus === 'all' || entry.enabled === (directoryStatus === 'enabled')) &&
    (!category || entry.category === category) &&
    directoryMatches(entry, query, sources.get(entry.site_id)));
  const list = $('#directory-list');
  $('#directory-info').textContent = '';
  if (!rows.length) {
    list.innerHTML = entries.length ? '<div class="empty">没有匹配的站点</div>' :
      '<div class="empty"><strong>还没有常用站点</strong><button class="button secondary" data-import>从下载任务或站点库添加</button></div>';
  } else {
    list.innerHTML = `<div class="directory-row directory-heading">
      <input type="checkbox" id="directory-all" aria-label="全选筛选结果">
      <span>站点名称</span><span>主页</span><span>分类</span><span>下载任务</span><span>常用站点</span><span>操作</span>
    </div>` + rows.map((entry, index) => directoryRow(entry, sources.get(entry.site_id), index,
      rows.length, rows.length === entries.length)).join('');
  }
  renderDirectorySelection();
}

function bindDirectoryForm(submit) {
  const revision = directory.revision;
  const save = dialogAction('#directory-form', session => {
    if (revision !== directory.revision) {
      $('#directory-error').textContent = '站点清单已更新，请重新打开编辑窗口';
      return;
    }
    return submit(session);
  }, 'site-manager');
  on('#directory-form', 'submit', event => {
    event.preventDefault();
    return save();
  });
  on('#directory-cancel', 'click', () => $('#dialog').close());
}

function directoryFooter(label) {
  return `<p id="directory-error" role="alert"></p>
    <div class="actions">
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button class="button primary" id="directory-submit" type="submit">${esc(label)}</button>
    </div>`;
}

function openDirectoryImport() {
  const existing = new Set(directory.sites.map(entry => entry.site_id));
  const candidates = [...directorySources().values()].filter(site => !existing.has(site.id))
    .sort((a, b) => (b.count || 0) - (a.count || 0) || a.name.localeCompare(b.name, 'zh-CN'));
  const selectedIds = new Set();
  const observed = candidates.filter(site => site.count > 0);
  modal('添加站点', `<form id="directory-form">
    <div class="directory-tools">
      <input type="search" id="directory-lookup" aria-label="搜索站点库" placeholder="站名、别名、域名或 ID" autofocus>
      <select id="directory-source" aria-label="添加来源">
        <option value="observed" ${observed.length?'selected':''}>下载任务 (${observed.length})</option>
        <option value="all" ${observed.length?'':'selected'}>全部可添加 (${candidates.length})</option>
      </select>
    </div>
    <div class="directory-import-head">
      <label><input type="checkbox" id="directory-pick-all">全选当前结果</label>
      <span id="directory-picked" role="status"></span>
      <button type="button" class="text-button" id="directory-clear">清空</button>
    </div>
    <div id="directory-options"></div>
    ${directoryFooter('添加到清单')}
  </form>`, 'directory-dialog');
  let matching = [];
  const checkAll = $('#directory-pick-all');
  function updateCount() {
    const count = matching.filter(site => selectedIds.has(site.id)).length;
    checkAll.disabled = !matching.length;
    checkAll.checked = matching.length > 0 && count === matching.length;
    checkAll.indeterminate = count > 0 && count < matching.length;
    $('#directory-picked').textContent = `已选 ${number(selectedIds.size)} 个站点`;
    $('#directory-submit').disabled = !selectedIds.size;
    $('#directory-clear').disabled = !selectedIds.size;
  }
  function showOptions() {
    const source = $('#directory-source').value === 'observed' ? observed : candidates;
    matching = source.filter(site => directoryMatches(site, $('#directory-lookup').value, site));
    $('#directory-options').innerHTML = matching.map(site => `<label>
      <input type="checkbox" value="${esc(site.id)}" ${selectedIds.has(site.id)?'checked':''}>
      ${directoryIcon(site, site)}
      <span><strong>${esc(site.name)}</strong><small>${esc(site.homepage || site.hosts?.join(' · ') || site.id)}</small></span>
      ${site.count?`<small>${number(site.count)} 个任务</small>`:''}
    </label>`).join('') || '<div class="empty">没有可添加的站点</div>';
    updateCount();
  }
  on('#directory-lookup', 'input', showOptions);
  on('#directory-source', 'change', showOptions);
  on('#directory-options', 'change', event => {
    const box = event.target;
    if (box.checked) selectedIds.add(box.value);
    else selectedIds.delete(box.value);
    updateCount();
  });
  on('#directory-clear', 'click', () => {
    selectedIds.clear();
    showOptions();
  });
  on('#directory-pick-all', 'change', () => {
    for (const site of matching) {
      if (checkAll.checked) selectedIds.add(site.id);
      else selectedIds.delete(site.id);
    }
    showOptions();
  });
  showOptions();
  bindDirectoryForm(session => {
    const added = candidates.filter(site => selectedIds.has(site.id))
      .map(site => ({site_id:site.id, name:site.name, homepage:safeHomepageUrl(site.homepage)}));
    if (added.length) return saveDirectory([...directory.sites, ...added], session, true);
  });
}

function editDirectorySite(entry) {
  const categories = [...new Set(directory.sites.map(site => site.category).filter(Boolean))];
  const custom = !entry || entry.site_id.startsWith('local:');
  const linked = new Set(directory.sites.map(site => site.site_id));
  const available = (data?.sites || []).filter(site => site.count && !linked.has(site.id));
  const association = available.length ? `<label>关联下载任务
    <select id="directory-association">
      <option value="${esc(entry?.site_id)}">${custom?'仅保存主页':esc(siteName(entry.site_id))}</option>
      ${available.map(site =>
        `<option value="${esc(site.id)}">${esc(site.name)} · ${esc(site.hosts.join(', '))}</option>`).join('')}
    </select></label>` : '';
  modal(entry?'编辑站点':'自定义站点', `<form id="directory-form">
    <label>站点名称<input id="directory-name" required maxlength="256" autofocus value="${esc(entry?.name)}"></label>
    <label>主页地址<input id="directory-url" type="url" maxlength="1024" ${custom?'required':''}
      placeholder="https://example.org/" value="${esc(entry?.homepage)}"></label>
    ${association}
    <label>分类<input id="directory-group" maxlength="40" list="directory-groups" value="${esc(entry?.category)}"></label>
    <datalist id="directory-groups">${categories.map(name => `<option value="${esc(name)}"></option>`).join('')}</datalist>
    <label>备注<input id="directory-note" maxlength="200" value="${esc(entry?.note)}"></label>
    <label class="switch-label"><input type="checkbox" id="directory-enabled" ${entry?.enabled===false?'':'checked'}>显示在常用站点</label>
    ${directoryFooter('保存')}
  </form>`, 'directory-dialog');
  bindDirectoryForm(session => {
    const site = {
      site_id:$('#directory-association')?.value || entry?.site_id || '', name:$('#directory-name').value.trim(),
      homepage:$('#directory-url').value.trim(), category:$('#directory-group').value.trim(),
      note:$('#directory-note').value.trim(), enabled:$('#directory-enabled').checked
    };
    if (!site.name) {
      $('#directory-error').textContent = '请填写站点名称';
      return;
    }
    if ((custom || site.homepage) && !safeHomepageUrl(site.homepage)) {
      $('#directory-error').textContent = '请填写 HTTP 或 HTTPS 主页地址，去掉账号、参数和锚点';
      return;
    }
    const sites = entry ? directory.sites.map(item => item === entry ? site : item) : [...directory.sites, site];
    return saveDirectory(sites, session, !entry);
  });
}

function changeDirectorySites(ids, action) {
  const rows = directory.sites.filter(entry => ids.has(entry.site_id));
  if (!rows.length) return;
  if (action === 'remove') {
    modal('移出站点清单', `<form id="directory-form">
      <ul>${rows.map(entry => `<li>${esc(entry.name)} <small>${esc(entry.homepage || entry.site_id)}</small></li>`).join('')}</ul>
      <p>仅移除以上站点的清单记录，保留下载任务、Tracker 映射和保护规则。</p>
      ${directoryFooter('确认移出')}
    </form>`, 'directory-dialog');
    bindDirectoryForm(session => saveDirectory(directory.sites.filter(site => !ids.has(site.site_id)), session));
  } else {
    return saveDirectory(directory.sites.map(entry =>
      ids.has(entry.site_id) ? {...entry, enabled:action === 'enable'} : entry));
  }
}

function bindSiteManager() {
  on('#site-shortcuts', 'click', event => {
    const button = event.target.closest('[data-site-detail]');
    if (button) openSiteDetails(button.dataset.siteDetail);
  });
  on('#directory-add', 'click', openDirectoryImport);
  on('#directory-custom', 'click', () => editDirectorySite());
  on('#directory-reload', 'click', loadSiteManager);
  function filter() {
    directorySelection.clear();
    renderDirectory();
  }
  on('#directory-search', 'input', filter);
  on('#directory-category', 'change', filter);
  on('#directory-tabs', 'click', event => {
    const tab = event.target.closest('[data-status]');
    if (!tab) return;
    directoryStatus = tab.dataset.status;
    filter();
  });
  on('#directory-list', 'change', event => {
    const box = event.target;
    if (box.id === 'directory-all') {
      for (const check of $$('#directory-list [data-pick]')) check.checked = box.checked;
    }
    directorySelection.clear();
    for (const check of $$('#directory-list [data-pick]:checked')) directorySelection.add(check.dataset.pick);
    renderDirectorySelection();
  });
  on('#directory-batch', 'click', event => {
    const action = event.target.closest('[data-batch]')?.dataset.batch;
    if (!action || directoryPending) return;
    if (action === 'clear') return filter();
    return changeDirectorySites(new Set(directorySelection), action);
  });
  on('#directory-list', 'click', event => {
    if (directoryPending) return;
    if (event.target.closest('[data-import]')) return openDirectoryImport();
    const action = event.target.closest('[data-action]')?.dataset.action;
    if (!action) return;
    const id = event.target.closest('[data-entry]').dataset.entry;
    const sites = [...directory.sites];
    const index = sites.findIndex(entry => entry.site_id === id);
    const entry = sites[index];
    if (action === 'edit') return editDirectorySite(entry);
    if (action === 'remove') return changeDirectorySites(new Set([id]), action);
    if (action === 'toggle') return changeDirectorySites(new Set([id]), entry.enabled?'disable':'enable');
    const target = index + (action === 'up' ? -1 : 1);
    if (!sites[target]) return;
    [sites[index],sites[target]] = [sites[target],sites[index]];
    return saveDirectory(sites);
  });
}
