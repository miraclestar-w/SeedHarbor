'use strict';

let directory = null;
let directoryCatalog = new Map();
let directoryStatus = 'all';
let directoryPending = false;
const directorySelection = new Set();

let siteOps = {credentials: {}, detected_modes: {}, accounts: {}, checkins: {}};
let siteOpsView = 'directory';
let siteOpsBusy = false;
let siteSearchItems = [];
const siteSearchSelected = new Set();
let pluginsState = {installed: [], catalog: [], scheduler_running: false};
let pluginsSubTab = 'installed';

const ADAPTER_LABELS = {
  auto: '自动识别',
  mteam: 'M-Team API',
  rousipro: 'Rousi API',
  unit3d_api: 'Unit3D API',
  gazelle_api: 'Gazelle API',
  nexusphp: 'NexusPHP',
  torznab: 'Torznab',
};

function todayUtcPrefix() {
  return new Date().toISOString().slice(0, 10);
}

function siteAccountBadge(siteId) {
  const cred = siteOps.credentials?.[siteId];
  const acc = siteOps.accounts?.[siteId];
  const chk = siteOps.checkins?.[siteId];
  if (!cred?.configured && !acc) return '';
  const mode = ADAPTER_LABELS[siteOps.detected_modes?.[siteId] || cred?.auth_mode] || '已接入';
  const parts = cred?.configured ? [`<span class="site-ops-pill">${esc(mode)}</span>`] : [];
  if (acc && !acc.error) {
    if (acc.username) parts.push(esc(acc.username + (acc.user_class ? ` (${acc.user_class})` : '')));
    if (acc.uploaded != null && typeof bytes === 'function') parts.push(`↑ ${bytes(acc.uploaded)}`);
    if (acc.downloaded != null && typeof bytes === 'function') parts.push(`↓ ${bytes(acc.downloaded)}`);
    if (acc.ratio != null) parts.push(`率 ${Number(acc.ratio).toFixed(2)}`);
    if (acc.bonus != null) parts.push(`魔 ${number(Math.round(acc.bonus))}`);
    if (acc.bonus_per_hour != null) parts.push(`时魔 ${Number(acc.bonus_per_hour).toFixed(1)}`);
    if (acc.seeding != null) parts.push(`种 ${number(acc.seeding)}${acc.seeding_size && typeof bytes === 'function' ? ' / ' + bytes(acc.seeding_size) : ''}`);
  } else if (acc?.error) {
    parts.push(`<span class="warning-text" title="${esc(acc.error)}">同步异常</span>`);
  }
  if (chk?.checked_at?.startsWith(todayUtcPrefix()) && (chk.status === 'checked_in' || chk.status === 'already_checked_in')) {
    parts.push('<span class="site-ops-ok">今日已签</span>');
  }
  return parts.length ? `<div class="site-ops-meta">${parts.join(' · ')}</div>` : '';
}

function renderSiteOpsSummary() {
  const box = $('#site-ops-summary');
  if (!box || !directory) return;
  const creds = siteOps.credentials || {};
  const configuredIds = Object.keys(creds).filter(id => creds[id]?.configured);
  box.classList.toggle('hidden', !configuredIds.length);
  if (!configuredIds.length) return;
  let totalUp = 0, totalDown = 0, totalBonus = 0, totalBph = 0, checkedToday = 0;
  const today = todayUtcPrefix();
  for (const id of configuredIds) {
    const acc = siteOps.accounts?.[id];
    if (acc && !acc.error) {
      totalUp += Number(acc.uploaded || 0);
      totalDown += Number(acc.downloaded || 0);
      totalBonus += Number(acc.bonus || 0);
      totalBph += Number(acc.bonus_per_hour || 0);
    }
    const chk = siteOps.checkins?.[id];
    if (chk?.checked_at?.startsWith(today) && (chk.status === 'checked_in' || chk.status === 'already_checked_in')) {
      checkedToday += 1;
    }
  }
  box.innerHTML = `
    <div><span>已接入站点</span><strong>${number(configuredIds.length)} 站</strong></div>
    <div><span>累计上传 / 下载</span><strong>${bytes(totalUp)} / ${bytes(totalDown)}</strong></div>
    <div><span>总魔力 / 总时魔</span><strong>${number(Math.round(totalBonus))} · ${totalBph.toFixed(1)}/h</strong></div>
    <div><span>今日签到</span><strong>${number(checkedToday)} / ${number(configuredIds.length)}</strong></div>`;
}

function renderSearchSiteChips() {
  const wrap = $('#site-ops-search-sites');
  if (!wrap || !directory) return;
  const configured = (directory.sites || []).filter(s => siteOps.credentials?.[s.site_id]?.configured);
  if (!configured.length) {
    wrap.innerHTML = '<span class="muted">请先在「站点与账号」中点击站点行的「接入」或「导入 PTD 备份」配置 API Key / Cookie。</span>';
    return;
  }
  if (!siteSearchSelected.size) {
    for (const s of configured) if (s.enabled) siteSearchSelected.add(s.site_id);
  }
  wrap.innerHTML = configured.map(s => `<label class="site-chip">
    <input type="checkbox" value="${esc(s.site_id)}" ${siteSearchSelected.has(s.site_id) ? 'checked' : ''}>
    <span>${esc(s.name)}</span>
  </label>`).join('');
}

function switchSiteOpsView(view) {
  siteOpsView = ['directory', 'search', 'plugins'].includes(view) ? view : 'directory';
  for (const btn of $$('#site-ops-mode-tabs [data-ops-view]')) {
    const active = btn.dataset.opsView === siteOpsView;
    btn.classList.toggle('active', active);
    btn.setAttribute('aria-selected', String(active));
  }
  $('#site-ops-directory-pane')?.classList.toggle('hidden', siteOpsView !== 'directory');
  $('#site-ops-search-pane')?.classList.toggle('hidden', siteOpsView !== 'search');
  $('#site-ops-plugins-pane')?.classList.toggle('hidden', siteOpsView !== 'plugins');
  if (siteOpsView === 'search') renderSearchSiteChips();
  if (siteOpsView === 'plugins') void loadPlugins();
}

async function loadPlugins() {
  try {
    const res = await api('plugins');
    if (res && typeof res === 'object') {
      pluginsState = res;
      renderPluginsGrid();
    }
  } catch (err) {
    const grid = $('#plugins-grid');
    if (grid) grid.innerHTML = `<div class="empty">加载插件中心失败：${esc(err.message)}</div>`;
  }
}

function renderPluginsGrid() {
  const grid = $('#plugins-grid');
  if (!grid) return;
  const badge = $('#plugins-scheduler-badge');
  if (badge) badge.textContent = pluginsState.scheduler_running ? '定时调度器运行中' : '调度器待命';
  for (const btn of $$('#plugins-sub-tabs [data-plugin-tab]')) {
    btn.classList.toggle('active', btn.dataset.pluginTab === pluginsSubTab);
  }
  const items = pluginsSubTab === 'store' ? (pluginsState.catalog || []) : (pluginsState.installed || []);
  if (!items.length) {
    grid.innerHTML = '<div class="empty">暂无已安装插件，可切换到「插件市场」安装。</div>';
    return;
  }
  grid.innerHTML = items.map(p => {
    const icon = esc(p.icon || 'sliders-horizontal');
    if (pluginsSubTab === 'store') {
      return `<article class="panel plugin-card">
        <div class="plugin-card-head">
          <span class="plugin-icon"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${icon}"></use></svg></span>
          <div class="plugin-title"><strong>${esc(p.name)}</strong><small>v${esc(p.version || '1.0.0')} · ${esc(p.category || '插件')} · ${esc(p.author || 'SeedHarbor')}</small></div>
        </div>
        <p class="plugin-desc">${esc(p.description || '')}</p>
        <div class="plugin-card-foot">
          <span class="site-ops-pill">Cron: ${esc(p.default_cron || '手动')}</span>
          <div class="actions">
            ${p.installed
              ? '<span class="site-ops-ok">已安装</span>'
              : `<button type="button" class="button primary small" data-plugin-install="${esc(p.id)}">安装</button>`}
          </div>
        </div>
      </article>`;
    }
    const statusCls = p.last_status === 'error' ? 'warning-text' : (p.last_status === 'ok' ? 'site-ops-ok' : 'muted');
    return `<article class="panel plugin-card ${p.enabled ? 'is-enabled' : ''}">
      <div class="plugin-card-head">
        <span class="plugin-icon"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#${icon}"></use></svg></span>
        <div class="plugin-title"><strong>${esc(p.name)}</strong><small>v${esc(p.version || '1.0.0')} · Cron: <code>${esc(p.cron || '未设')}</code></small></div>
        <span class="site-ops-pill ${p.enabled ? 'site-ops-ok' : ''}">${p.enabled ? '定时已开' : '未启用'}</span>
      </div>
      <p class="plugin-desc">${esc(p.description || '')}</p>
      <div class="plugin-last-run ${statusCls}">${p.last_run_at ? `${esc(p.last_run_at.replace('T', ' ').slice(0, 16))} · ${esc(p.last_message || p.last_status)}` : '尚未运行'}</div>
      <div class="plugin-card-foot">
        <div class="actions">
          <button type="button" class="button secondary small" data-plugin-config="${esc(p.id)}">配置</button>
          <button type="button" class="button primary small" data-plugin-run="${esc(p.id)}" ${p.running ? 'disabled' : ''}>${p.running ? '运行中…' : '立即运行'}</button>
        </div>
        <button type="button" class="text-button" data-plugin-uninstall="${esc(p.id)}">卸载</button>
      </div>
    </article>`;
  }).join('');
}

function openPluginConfigModal(plugin) {
  const cfg = plugin.config || {};
  const schema = plugin.config_schema || [];
  const fieldsHtml = schema.map(f => {
    const val = cfg[f.key];
    if (f.type === 'boolean') {
      return `<label class="switch-label"><input type="checkbox" data-pcfg-key="${esc(f.key)}" data-pcfg-type="boolean" ${val ? 'checked' : ''}>${esc(f.label)}</label>`;
    }
    if (f.type === 'select') {
      return `<label>${esc(f.label)}<select data-pcfg-key="${esc(f.key)}" data-pcfg-type="text">${(f.options || []).map(([ov, ol]) => `<option value="${esc(ov)}" ${String(val ?? '') === String(ov) ? 'selected' : ''}>${esc(ol)}</option>`).join('')}</select></label>`;
    }
    if (f.type === 'number') {
      return `<label>${esc(f.label)}<input type="number" data-pcfg-key="${esc(f.key)}" data-pcfg-type="number" min="${f.min ?? ''}" max="${f.max ?? ''}" value="${esc(val ?? 0)}"></label>`;
    }
    return `<label>${esc(f.label)}<input type="text" data-pcfg-key="${esc(f.key)}" data-pcfg-type="text" value="${esc(val ?? '')}" placeholder="${esc(f.placeholder || '')}"></label>`;
  }).join('');
  modal(`插件配置 · ${plugin.name}`, `<form id="directory-form">
    <label class="switch-label"><input type="checkbox" id="plugin-cfg-enabled" ${plugin.enabled ? 'checked' : ''}>启用定时自动执行</label>
    <label>Cron 定时表达式（分 时 日 月 周）
      <input id="plugin-cfg-cron" type="text" value="${esc(plugin.cron || plugin.default_cron || '0 8 * * *')}" placeholder="0 8 * * *">
    </label>
    <div class="plugin-cron-presets">
      <button type="button" class="text-button" data-cron-preset="0 8 * * *">每天 08:00</button>
      <button type="button" class="text-button" data-cron-preset="0 */6 * * *">每 6 小时</button>
      <button type="button" class="text-button" data-cron-preset="*/30 * * * *">每 30 分钟</button>
      <button type="button" class="text-button" data-cron-preset="0 21 * * *">每天 21:00</button>
    </div>
    ${fieldsHtml}
    <p id="directory-error" role="alert"></p>
    <div class="actions">
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button type="submit" class="button primary">保存配置</button>
    </div>
  </form>`, 'directory-dialog');
  on('#directory-cancel', 'click', () => $('#dialog').close());
  on('#directory-form', 'click', e => {
    const p = e.target.closest('[data-cron-preset]');
    if (p) $('#plugin-cfg-cron').value = p.dataset.cronPreset;
  });
  on('#directory-form', 'submit', async event => {
    event.preventDefault();
    const nextCfg = {};
    for (const el of $$('#directory-form [data-pcfg-key]')) {
      const k = el.dataset.pcfgKey;
      const t = el.dataset.pcfgType;
      nextCfg[k] = t === 'boolean' ? el.checked : (t === 'number' ? Number(el.value || 0) : el.value.trim());
    }
    try {
      pluginsState = await api('plugins/config', {
        plugin_id: plugin.id,
        enabled: Boolean($('#plugin-cfg-enabled')?.checked),
        cron: $('#plugin-cfg-cron').value.trim(),
        config: nextCfg,
      });
      renderPluginsGrid();
      $('#dialog').close();
      toast(`已保存「${plugin.name}」配置`);
    } catch (err) {
      $('#directory-error').textContent = err.message;
    }
  });
}

function openCustomPluginImportModal() {
  const sample = JSON.stringify({
    id: 'my-webhook-job',
    name: '自定义 Webhook 巡检',
    version: '1.0.0',
    category: '自定义插件',
    description: '按 Cron 定时触发外部 MoviePilot / NAS Webhook 接口',
    default_cron: '0 9 * * *',
    webhook_url: 'http://192.168.1.27:3000/api/v1/webhook',
    method: 'POST',
    notify_bark: true,
  }, null, 2);
  modal('导入自定义插件（JSON 清单）', `<form id="directory-form">
    <label>粘贴插件清单 JSON（支持单个对象或 {"plugins": [...]} 仓库清单）
      <textarea id="plugin-repo-json" rows="10" placeholder="${esc(sample)}"></textarea>
    </label>
    <p id="directory-error" role="alert"></p>
    <div class="actions">
      <button type="button" class="text-button" id="plugin-fill-sample">填入示例</button>
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button type="submit" class="button primary">导入到插件市场</button>
    </div>
  </form>`, 'directory-dialog');
  on('#directory-cancel', 'click', () => $('#dialog').close());
  on('#plugin-fill-sample', 'click', () => { $('#plugin-repo-json').value = sample; });
  on('#directory-form', 'submit', async event => {
    event.preventDefault();
    try {
      const res = await api('plugins/repo', {manifest_json: $('#plugin-repo-json').value.trim()});
      pluginsState = res;
      pluginsSubTab = 'store';
      renderPluginsGrid();
      $('#dialog').close();
      toast(`已导入 ${res.added || 1} 个自定义插件到插件市场`);
    } catch (err) {
      $('#directory-error').textContent = err.message;
    }
  });
}

async function loadSiteOpsStatus() {
  try {
    const res = await api('site-ops/status');
    if (res && typeof res === 'object') {
      siteOps = res;
      renderSiteOpsSummary();
      renderSearchSiteChips();
      renderDirectory();
    }
  } catch (_) {}
}

function openSiteCredentialModal(entry) {
  const cred = siteOps.credentials?.[entry.site_id] || {};
  const mode = cred.auth_mode || 'auto';
  modal(`配置站点接入 · ${entry.name}`, `<form id="directory-form">
    <label>接入协议
      <select id="site-cred-mode">
        ${Object.entries(ADAPTER_LABELS).map(([k, v]) =>
          `<option value="${k}" ${mode === k ? 'selected' : ''}>${v}</option>`).join('')}
      </select>
    </label>
    <label>API Key / Token（M-Team、Rousi、Unit3D、Gazelle、Torznab）
      <input id="site-cred-apikey" type="password" autocomplete="off"
        placeholder="${cred.has_api_key ? '已保存（留空保持不变）' : '输入 x-api-key / Bearer Token'}">
    </label>
    <label>浏览器 Cookie（NexusPHP / 网页版站点）
      <textarea id="site-cred-cookie" rows="3"
        placeholder="${cred.has_cookie ? '已保存（留空保持不变）' : '粘贴完整 Cookie 字符串'}"></textarea>
    </label>
    <label>自定义签到路径（可选，默认 /attendance.php）
      <input id="site-cred-att" maxlength="256" placeholder="/attendance.php" value="${esc(cred.attendance_path || '')}">
    </label>
    <p class="muted">凭据使用本机 0600 密钥加密存储，不会随配置导出或回传明文。</p>
    <p id="directory-error" role="alert"></p>
    <div class="actions">
      ${cred.configured ? '<button type="button" class="text-button" id="site-cred-clear">清除凭据</button>' : ''}
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button type="submit" class="button primary">保存接入</button>
    </div>
  </form>`, 'directory-dialog');
  on('#directory-cancel', 'click', () => $('#dialog').close());
  on('#site-cred-clear', 'click', async () => {
    try {
      siteOps = await api('site-ops/config', {site_id: entry.site_id, clear: true});
      $('#dialog').close();
      renderSiteOpsSummary();
      renderSearchSiteChips();
      renderDirectory();
      toast('已清除站点凭据');
    } catch (err) {
      $('#directory-error').textContent = err.message;
    }
  });
  on('#directory-form', 'submit', async event => {
    event.preventDefault();
    try {
      const apiKeyVal = $('#site-cred-apikey').value.trim();
      const cookieVal = $('#site-cred-cookie').value.trim();
      siteOps = await api('site-ops/config', {
        site_id: entry.site_id,
        auth_mode: $('#site-cred-mode').value,
        api_key: apiKeyVal || null,
        cookie: cookieVal || null,
        attendance_path: $('#site-cred-att').value.trim(),
      });
      $('#dialog').close();
      renderSiteOpsSummary();
      renderSearchSiteChips();
      renderDirectory();
      toast('站点接入配置已加密保存');
    } catch (err) {
      $('#directory-error').textContent = err.message;
    }
  });
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const str = String(reader.result || '');
      const idx = str.indexOf(',');
      resolve(idx >= 0 ? str.slice(idx + 1) : str);
    };
    reader.onerror = () => reject(new Error('读取备份文件失败'));
    reader.readAsDataURL(file);
  });
}

function openPtdImportModal() {
  modal('从 PTD 备份导入配置', `<form id="directory-form">
    <label>选择 PT-Depiler / PT-Plugin-Plus 备份文件（.zip 或 .json）
      <input id="ptd-backup-file" type="file" accept=".zip,.json,application/zip,application/json" required>
    </label>
    <label class="switch-label"><input type="checkbox" id="ptd-opt-dir" checked>导入站点清单与主页地址</label>
    <label class="switch-label"><input type="checkbox" id="ptd-opt-cred" checked>导入站点 Cookie 与 API Key（本机加密保存）</label>
    <label class="switch-label"><input type="checkbox" id="ptd-opt-snap" checked>导入已有账号统计快照（上传/魔力）</label>
    <label class="switch-label"><input type="checkbox" id="ptd-opt-overwrite" checked>覆盖已有站点的旧 Cookie / API Key</label>
    <p class="muted">支持未加密的 PT-Depiler 备份压缩包（含 metadata.json / cookies.json / userInfo.json）或导出的 JSON 配置；所有凭据仅在服务端加密写入本地 site-credentials.enc。</p>
    <p id="directory-error" role="alert"></p>
    <div class="actions">
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button type="submit" class="button primary" id="ptd-import-submit">开始导入</button>
    </div>
  </form>`, 'directory-dialog');
  on('#directory-cancel', 'click', () => $('#dialog').close());
  on('#directory-form', 'submit', async event => {
    event.preventDefault();
    const input = $('#ptd-backup-file');
    const file = input?.files?.[0];
    if (!file) {
      $('#directory-error').textContent = '请先选择一个 PTD 备份文件（.zip 或 .json）';
      return;
    }
    if (file.size > 20 * 1024 * 1024) {
      $('#directory-error').textContent = '备份文件超过 20 MiB 大小限制';
      return;
    }
    const submitBtn = $('#ptd-import-submit');
    if (submitBtn) submitBtn.disabled = true;
    $('#directory-error').textContent = '';
    try {
      const contentBase64 = await readFileAsBase64(file);
      const res = await api('site-ops/import-ptd', {
        filename: file.name || 'ptd-backup.zip',
        content_base64: contentBase64,
        import_directory: Boolean($('#ptd-opt-dir')?.checked),
        import_credentials: Boolean($('#ptd-opt-cred')?.checked),
        import_snapshots: Boolean($('#ptd-opt-snap')?.checked),
        overwrite_credentials: Boolean($('#ptd-opt-overwrite')?.checked),
      });
      siteOps = {
        credentials: res.credentials,
        detected_modes: res.detected_modes,
        accounts: res.accounts,
        checkins: res.checkins,
      };
      if (res.directory) applyDirectory(res.directory);
      else renderDirectory();
      renderSiteOpsSummary();
      renderSearchSiteChips();
      $('#dialog').close();
      const s = res.summary || {};
      toast(`PTD 导入完成：新增站点 ${s.sites_added || 0} 个，导入凭据 ${s.credentials_imported || 0} 个，快照 ${s.snapshots_imported || 0} 个`);
    } catch (err) {
      $('#directory-error').textContent = err.message || '导入失败';
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  });
}

async function runSiteOpsAction(endpoint, siteIds, label) {
  if (siteOpsBusy) return;
  siteOpsBusy = true;
  $('#directory-info').textContent = `正在${label}…`;
  try {
    const res = await api(`site-ops/${endpoint}`, {site_ids: siteIds});
    siteOps = {
      credentials: res.credentials,
      detected_modes: res.detected_modes,
      accounts: res.accounts,
      checkins: res.checkins,
    };
    renderSiteOpsSummary();
    renderDirectory();
    if (endpoint === 'checkin' && siteIds.length === 1) {
      toast(res.results?.[siteIds[0]]?.message || `${label}完成`);
    } else if (endpoint === 'sync') {
      toast(`${label}完成（成功 ${res.synced}/${res.total}）`);
    } else {
      toast(`${label}完成`);
    }
  } catch (err) {
    toast(`${label}失败：${err.message}`);
  } finally {
    siteOpsBusy = false;
    $('#directory-info').textContent = '';
  }
}

function renderSiteSearchResults(items, errors) {
  const box = $('#site-ops-search-results');
  const status = $('#site-ops-search-status');
  if (!box || !status) return;
  const errNote = errors?.length
    ? ' · 部分站点异常：' + errors.map(e => `${e.site_name}(${e.error})`).join('；')
    : '';
  status.textContent = `共找到 ${number(items.length)} 条结果${errNote}`;
  box.classList.toggle('hidden', !items.length);
  if (!items.length) {
    box.innerHTML = '';
    return;
  }
  box.innerHTML = `<div class="site-search-table">
    <div class="site-search-row site-search-head">
      <span>站点</span><span>资源标题</span><span>优惠</span><span>体积</span><span>做种/下载</span><span>操作</span>
    </div>
    ${items.map((item, idx) => `<div class="site-search-row">
      <span class="site-search-site">${esc(item.site_name)}</span>
      <div class="site-search-title" data-no-i18n>
        ${item.details_url ? `<a href="${esc(item.details_url)}" target="_blank" rel="noopener noreferrer"><strong>${esc(item.title)}</strong></a>` : `<strong>${esc(item.title)}</strong>`}
        ${item.subtitle ? `<small>${esc(item.subtitle)}</small>` : ''}
      </div>
      <span><b class="promo-badge ${item.is_free ? 'free' : ''}">${esc(item.discount || 'NORMAL')}</b></span>
      <span>${bytes(item.size || 0)}</span>
      <span>${number(item.seeders || 0)} / ${number(item.leechers || 0)}</span>
      <span><button type="button" class="button small primary" data-push-idx="${idx}">推送</button></span>
    </div>`).join('')}
  </div>`;
}

async function runSiteSearch() {
  const query = $('#site-ops-query')?.value.trim();
  if (!query || siteOpsBusy) return;
  const siteIds = [...siteSearchSelected];
  if (!siteIds.length) {
    toast('请至少勾选一个已接入站点');
    return;
  }
  siteOpsBusy = true;
  $('#site-ops-search-submit').disabled = true;
  $('#site-ops-search-status').textContent = `正在跨 ${siteIds.length} 个站点搜索 “${query}”…`;
  try {
    const res = await api('site-ops/search', {
      query,
      site_ids: siteIds,
      free_only: Boolean($('#site-ops-free-only')?.checked),
    });
    siteSearchItems = res.items || [];
    renderSiteSearchResults(siteSearchItems, res.errors || []);
  } catch (err) {
    $('#site-ops-search-status').textContent = `搜索失败：${err.message}`;
  } finally {
    siteOpsBusy = false;
    $('#site-ops-search-submit').disabled = false;
  }
}

function openPushTorrentDialog(item) {
  const defaultClient = $('#site-ops-push-client')?.value || 'qb';
  modal('推送种子到下载器', `<form id="directory-form">
    <p><strong>${esc(item.title)}</strong></p>
    <label>目标下载器
      <select id="site-push-dl">
        <option value="qb" ${defaultClient === 'qb' ? 'selected' : ''}>qBittorrent</option>
        <option value="transmission" ${defaultClient === 'transmission' ? 'selected' : ''}>Transmission</option>
      </select>
    </label>
    <label>保存路径（留空使用下载器默认路径）
      <input id="site-push-path" maxlength="1024" placeholder="/vol1/1000/PT">
    </label>
    <label>分类（仅 qBittorrent）
      <input id="site-push-cat" maxlength="256" placeholder="可选">
    </label>
    <label>标签（逗号分隔，默认附带站点名）
      <input id="site-push-tags" maxlength="256" value="${esc(item.site_name)}">
    </label>
    <label class="switch-label"><input type="checkbox" id="site-push-paused">添加后先暂停</label>
    <p id="directory-error" role="alert"></p>
    <div class="actions">
      <button type="button" class="button secondary" id="directory-cancel">取消</button>
      <button type="submit" class="button primary">确认推送</button>
    </div>
  </form>`, 'directory-dialog');
  on('#directory-cancel', 'click', () => $('#dialog').close());
  on('#directory-form', 'submit', async event => {
    event.preventDefault();
    try {
      const tags = $('#site-push-tags').value.split(',').map(s => s.trim()).filter(Boolean);
      await api('site-ops/push', {
        site_id: item.site_id,
        download_token: item.download_token,
        downloader: $('#site-push-dl').value,
        save_path: $('#site-push-path').value.trim(),
        category: $('#site-push-cat').value.trim(),
        tags,
        paused: $('#site-push-paused').checked,
      });
      $('#dialog').close();
      toast(`已推送至 ${$('#site-push-dl').value === 'qb' ? 'qBittorrent' : 'Transmission'}`);
    } catch (err) {
      $('#directory-error').textContent = err.message;
    }
  });
}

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
    void loadSiteOpsStatus();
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
      <div data-no-i18n><strong>${esc(entry.name)}</strong>${entry.note?`<small title="${esc(entry.note)}">${esc(entry.note)}</small>`:''}${siteAccountBadge(entry.site_id)}</div>
    </div>
    <div class="directory-address">${link}</div>
    <span class="directory-label">${esc(entry.category || '未分类')}</span>
    <div class="directory-tasks">${tasks}</div>
    <button class="directory-switch" role="switch" aria-label="${esc(entry.name)} 常用站点" aria-checked="${entry.enabled}" data-action="toggle">${entry.enabled?'已启用':'已停用'}</button>
    <div class="directory-actions">
      <button class="icon-button" data-action="up" aria-label="上移" title="${canMove?'上移':'清空筛选后排序'}" ${!canMove||!index?'disabled':''}>↑</button>
      <button class="icon-button" data-action="down" aria-label="下移" title="${canMove?'下移':'清空筛选后排序'}" ${!canMove||index===count-1?'disabled':''}>↓</button>
      <button class="text-button" data-action="config">${siteOps.credentials?.[entry.site_id]?.configured?'已接入':'接入'}</button>
      ${siteOps.credentials?.[entry.site_id]?.configured?'<button class="text-button" data-action="sync">同步</button><button class="text-button" data-action="checkin">签到</button>':''}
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
    (directoryMatches(entry, query, sources.get(entry.site_id)) ||
      (query.trim() && String(siteOps.accounts?.[entry.site_id]?.username || '').toLowerCase().includes(query.trim().toLowerCase()))));
  const sortMode = $('#site-data-sort')?.value || 'default';
  if (sortMode !== 'default') {
    const metric = entry => Number(siteOps.accounts?.[entry.site_id]?.[sortMode] ?? -1);
    rows.sort((a, b) => metric(b) - metric(a));
  }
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
    if (action === 'config') return openSiteCredentialModal(entry);
    if (action === 'sync') return runSiteOpsAction('sync', [id], `同步 ${entry.name}`);
    if (action === 'checkin') return runSiteOpsAction('checkin', [id], `${entry.name} 签到`);
    if (action === 'edit') return editDirectorySite(entry);
    if (action === 'remove') return changeDirectorySites(new Set([id]), action);
    if (action === 'toggle') return changeDirectorySites(new Set([id]), entry.enabled?'disable':'enable');
    const target = index + (action === 'up' ? -1 : 1);
    if (!sites[target]) return;
    [sites[index],sites[target]] = [sites[target],sites[index]];
    return saveDirectory(sites);
  });
  on('#site-ops-mode-tabs', 'click', event => {
    const btn = event.target.closest('[data-ops-view]');
    if (btn) switchSiteOpsView(btn.dataset.opsView);
  });
  on('#site-ops-import-ptd', 'click', () => openPtdImportModal());
  on('#site-ops-sync-all', 'click', () => runSiteOpsAction('sync', [], '同步全部已接入站点'));
  on('#site-ops-checkin-all', 'click', () => runSiteOpsAction('checkin', [], '批量签到'));
  on('#site-ops-search-sites', 'change', event => {
    const box = event.target;
    if (box.checked) siteSearchSelected.add(box.value);
    else siteSearchSelected.delete(box.value);
  });
  on('#site-search-form', 'submit', event => {
    event.preventDefault();
    return runSiteSearch();
  });
  on('#site-ops-search-results', 'click', event => {
    const btn = event.target.closest('[data-push-idx]');
    if (!btn) return;
    const item = siteSearchItems[Number(btn.dataset.pushIdx)];
    if (item) openPushTorrentDialog(item);
  });
  on('#site-data-sort', 'change', () => renderDirectory());
  on('#plugins-sub-tabs', 'click', event => {
    const btn = event.target.closest('[data-plugin-tab]');
    if (!btn) return;
    pluginsSubTab = btn.dataset.pluginTab;
    renderPluginsGrid();
  });
  on('#plugins-import-custom', 'click', () => openCustomPluginImportModal());
  on('#plugins-grid', 'click', async event => {
    const instBtn = event.target.closest('[data-plugin-install]');
    if (instBtn) {
      try {
        pluginsState = await api('plugins/install', {plugin_id: instBtn.dataset.pluginInstall});
        pluginsSubTab = 'installed';
        renderPluginsGrid();
        toast('插件已安装');
      } catch (err) { toast('安装失败：' + err.message); }
      return;
    }
    const uninstBtn = event.target.closest('[data-plugin-uninstall]');
    if (uninstBtn) {
      try {
        pluginsState = await api('plugins/uninstall', {plugin_id: uninstBtn.dataset.pluginUninstall});
        renderPluginsGrid();
        toast('插件已卸载');
      } catch (err) { toast('卸载失败：' + err.message); }
      return;
    }
    const cfgBtn = event.target.closest('[data-plugin-config]');
    if (cfgBtn) {
      const p = (pluginsState.installed || []).find(x => x.id === cfgBtn.dataset.pluginConfig);
      if (p) openPluginConfigModal(p);
      return;
    }
    const runBtn = event.target.closest('[data-plugin-run]');
    if (runBtn) {
      runBtn.disabled = true;
      runBtn.textContent = '运行中…';
      try {
        const res = await api('plugins/run', {plugin_id: runBtn.dataset.pluginRun});
        pluginsState = res;
        renderPluginsGrid();
        void loadSiteOpsStatus();
        toast(res.run?.message || '插件执行完成');
      } catch (err) {
        toast('运行失败：' + err.message);
        void loadPlugins();
      }
    }
  });
}
