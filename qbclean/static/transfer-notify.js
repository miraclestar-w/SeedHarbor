/* Bark Notification Settings + qB -> Transmission Safe Transfer Modal */
(() => {
  let notifyState = null;
  let transferEndpoints = { sources: [], targets: [], last_report: null, path_maps: [] };
  let transferPreview = null;
  let transferSelected = new Set();
  let transferContext = { hashes: [], resource_ids: [], site_id: '', label: '' };
  let transferIdleDays = 0;
  let transferDirFilter = '';
  let transferView = 'ready';
  let transferSearchQuery = '';
  let transferSearchTimer = null;
  let transferPollTimer = null;

  function _esc(v) {
    return typeof esc === 'function' ? esc(v) : String(v ?? '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
  }
  function _bytes(v) {
    return typeof bytes === 'function' ? bytes(v) : `${(Number(v || 0) / (1024 ** 3)).toFixed(2)} GiB`;
  }
  function _toast(msg, err) {
    if (typeof toast === 'function') toast(msg, err);
  }

  /* ==================== Bark Notifications ==================== */

  function renderNotificationForm(payload) {
    const form = document.querySelector('#notification-form');
    if (!form || !payload) return;
    notifyState = payload.settings || payload;
    const status = payload.status || {};
    const setCheck = (name, val) => { const el = form.elements[name]; if (el) el.checked = Boolean(val); };
    const setVal = (name, val) => { const el = form.elements[name]; if (el) el.value = val ?? ''; };

    setCheck('bark_enabled', notifyState.bark_enabled);
    setVal('bark_url', '');
    const urlInput = form.elements['bark_url'];
    if (urlInput) {
      urlInput.placeholder = notifyState.has_bark_url
        ? `已保存：${notifyState.bark_url_masked || '••••••'}（留空保持不变）`
        : 'https://api.day.app/你的DeviceKey';
    }
    const clearBtn = document.querySelector('#notify-clear-key');
    if (clearBtn) clearBtn.classList.toggle('hidden', !notifyState.has_bark_url);
    setVal('bark_group', notifyState.bark_group || 'SeedHarbor');
    setVal('bark_sound', notifyState.bark_sound || '');
    setCheck('bark_urgent_on_error', notifyState.bark_urgent_on_error !== false);
    setCheck('notify_cleanup_done', notifyState.notify_cleanup_done !== false);
    setCheck('notify_transfer_done', notifyState.notify_transfer_done !== false);
    setCheck('notify_move_done', notifyState.notify_move_done !== false);
    setCheck('notify_scan_done', Boolean(notifyState.notify_scan_done));
    setCheck('notify_on_error', notifyState.notify_on_error !== false);

    const statusEl = document.querySelector('#notify-last-status');
    if (statusEl) {
      if (status.last_error) {
        statusEl.textContent = `最近推送失败：${status.last_error}`;
        statusEl.dataset.tone = 'danger';
      } else if (status.last_sent_at) {
        const dt = new Date(status.last_sent_at * 1000).toLocaleString();
        statusEl.textContent = `最近推送成功：${status.last_title || '通知'}（${dt}）`;
        statusEl.dataset.tone = 'ok';
      } else if (notifyState.bark_enabled && notifyState.has_bark_url) {
        statusEl.textContent = 'Bark 通知已启用，点击“发送测试通知”可立即验证。';
        statusEl.dataset.tone = 'neutral';
      } else {
        statusEl.textContent = '填写 Bark 推送地址后即可启用；Device Key 将在本机加密保存。';
        statusEl.dataset.tone = 'neutral';
      }
    }
  }

  async function loadNotificationSettings() {
    try {
      const res = await api('notifications');
      renderNotificationForm(res);
    } catch {
      // Ignore if server not ready yet
    }
  }

  function collectNotificationPayload(clearKey = false) {
    const form = document.querySelector('#notification-form');
    if (!form) return {};
    return {
      bark_enabled: Boolean(form.elements['bark_enabled']?.checked),
      bark_url: clearKey ? '' : String(form.elements['bark_url']?.value || '').trim(),
      clear_bark_url: Boolean(clearKey),
      bark_group: String(form.elements['bark_group']?.value || 'SeedHarbor').trim() || 'SeedHarbor',
      bark_sound: String(form.elements['bark_sound']?.value || '').trim(),
      bark_urgent_on_error: Boolean(form.elements['bark_urgent_on_error']?.checked),
      notify_cleanup_done: Boolean(form.elements['notify_cleanup_done']?.checked),
      notify_transfer_done: Boolean(form.elements['notify_transfer_done']?.checked),
      notify_move_done: Boolean(form.elements['notify_move_done']?.checked),
      notify_scan_done: Boolean(form.elements['notify_scan_done']?.checked),
      notify_on_error: Boolean(form.elements['notify_on_error']?.checked),
    };
  }

  async function saveNotificationSettings(clearKey = false) {
    try {
      const res = await api('notifications', collectNotificationPayload(clearKey));
      renderNotificationForm(res);
      _toast(clearKey ? '已清除 Bark 推送地址' : '通知设置已保存');
    } catch (err) {
      _toast(err.message || '保存通知设置失败', true);
    }
  }

  async function testBarkNotification() {
    const form = document.querySelector('#notification-form');
    if (!form) return;
    const btn = document.querySelector('#notify-test-btn');
    if (btn) btn.disabled = true;
    try {
      const res = await api('notifications/test', {
        bark_url: String(form.elements['bark_url']?.value || '').trim(),
        bark_group: String(form.elements['bark_group']?.value || 'SeedHarbor').trim(),
        bark_sound: String(form.elements['bark_sound']?.value || '').trim(),
      });
      _toast(res.message || '测试通知已发送');
      await loadNotificationSettings();
    } catch (err) {
      _toast(err.message || 'Bark 测试推送失败', true);
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  /* ==================== qB -> TR Transfer Modal ==================== */

  function addPathRuleRow(rule = { mode: 'replace', source_prefix: '', target_prefix: '' }) {
    const list = document.querySelector('#transfer-path-rules');
    if (!list) return;
    const row = document.createElement('div');
    row.className = 'transfer-rule-row';
    row.innerHTML = `
      <select class="transfer-rule-mode" aria-label="转换方式">
        <option value="replace"${rule.mode === 'replace' ? ' selected' : ''}>替换前缀 (replace)</option>
        <option value="add"${rule.mode === 'add' ? ' selected' : ''}>增加前缀 (add)</option>
        <option value="sub"${rule.mode === 'sub' ? ' selected' : ''}>去掉前缀 (sub)</option>
        <option value="eq"${rule.mode === 'eq' ? ' selected' : ''}>保持原样 (eq)</option>
      </select>
      <input class="transfer-rule-src" type="text" placeholder="qB 路径前缀，如 /downloads" value="${_esc(rule.source_prefix || '')}">
      <span class="transfer-rule-arrow" aria-hidden="true">→</span>
      <input class="transfer-rule-dst" type="text" placeholder="TR 路径前缀，如 /data" value="${_esc(rule.target_prefix || '')}">
      <button type="button" class="text-button transfer-rule-del" aria-label="删除规则">移除</button>
    `;
    row.querySelector('.transfer-rule-del')?.addEventListener('click', () => row.remove());
    list.appendChild(row);
  }

  function collectPathRules() {
    const rows = document.querySelectorAll('#transfer-path-rules .transfer-rule-row');
    const out = [];
    for (const row of rows) {
      const mode = row.querySelector('.transfer-rule-mode')?.value || 'replace';
      const source_prefix = (row.querySelector('.transfer-rule-src')?.value || '').trim();
      const target_prefix = (row.querySelector('.transfer-rule-dst')?.value || '').trim();
      if (mode === 'eq' || source_prefix || target_prefix) {
        out.push({ mode, source_prefix, target_prefix });
      }
    }
    return out;
  }

  function renderTransferEndpoints() {
    const srcSel = document.querySelector('#transfer-source');
    const dstSel = document.querySelector('#transfer-target');
    const emptyNotice = document.querySelector('#transfer-endpoints-empty');
    if (!srcSel || !dstSel) return;

    const sources = transferEndpoints.sources || [];
    const targets = transferEndpoints.targets || [];
    srcSel.innerHTML = sources.length
      ? sources.map(s => `<option value="${_esc(s.id)}">${_esc(s.name)} (${_esc(s.url)})</option>`).join('')
      : '<option value="">未启用 qBittorrent</option>';
    dstSel.innerHTML = targets.length
      ? targets.map(t => `<option value="${_esc(t.id)}">${_esc(t.name)} (${_esc(t.url)})</option>`).join('')
      : '<option value="">未启用 Transmission</option>';

    const missing = !sources.length || !targets.length;
    if (emptyNotice) {
      emptyNotice.classList.toggle('hidden', !missing);
    }
    const routeBadge = document.querySelector('#transfer-route-badge');
    if (routeBadge) {
      if (missing) {
        routeBadge.textContent = '需同时启用 qB 与 TR';
        routeBadge.className = 'transfer-pill tone-warn';
      } else {
        const sName = sources.find(x => x.id === srcSel.value)?.name || sources[0].name;
        const tName = targets.find(x => x.id === dstSel.value)?.name || targets[0].name;
        routeBadge.textContent = `${sName} → ${tName}`;
        routeBadge.className = 'transfer-pill tone-ok';
      }
    }
    const previewBtn = document.querySelector('#transfer-preview-btn');
    if (previewBtn) previewBtn.disabled = missing;
  }

  function renderTransferScopeBadge() {
    const badge = document.querySelector('#transfer-scope-badge');
    if (!badge) return;
    if (transferContext.hashes.length || transferContext.resource_ids.length || transferContext.site_id) {
      const count = transferContext.hashes.length || transferContext.resource_ids.length;
      badge.innerHTML = `<span>已限定范围：${_esc(transferContext.label || `已选 ${count} 项`)}</span><button type="button" id="transfer-clear-scope" class="text-button">改为全部任务</button>`;
      badge.classList.remove('hidden');
      badge.querySelector('#transfer-clear-scope')?.addEventListener('click', () => {
        transferContext = { hashes: [], resource_ids: [], site_id: '', label: '' };
        renderTransferScopeBadge();
      });
    } else {
      badge.classList.add('hidden');
      badge.innerHTML = '';
    }
  }

  function updateExecuteButtonState() {
    const btn = document.querySelector('#transfer-execute-btn');
    if (!btn) return;
    const n = transferSelected.size;
    const isFast = Boolean(document.querySelector('#transfer-fast-mode')?.checked);
    btn.disabled = n === 0;
    const prefix = isFast ? '⚡ 极速免校验转种' : '一键全自动转种';
    btn.textContent = n > 0 ? `${prefix} (${n} 个)` : prefix;
  }

  function renderClientStats() {
    const box = document.querySelector('#transfer-client-stats');
    if (!box) return;
    const stats = transferPreview?.client_stats;
    if (!stats) {
      box.innerHTML = '';
      return;
    }
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    const srcName = (transferEndpoints.sources || []).find(s => s.id === srcId)?.name || 'qBittorrent';
    const dstName = (transferEndpoints.targets || []).find(t => t.id === dstId)?.name || 'Transmission';
    const s = stats.source || {};
    const t = stats.target || {};
    const card = (badge, cls, name, st) => `
      <article class="panel transfer-client-card">
        <div class="transfer-client-head">
          <div class="transfer-client-title"><span class="service-icon ${cls}">${badge}</span><strong>${_esc(name)}</strong></div>
          <span class="muted">做种体积 ${_bytes(st.size || 0)}</span>
        </div>
        <div class="transfer-client-metrics">
          <div><span>总任务</span><b>${Number(st.total || 0).toLocaleString()}</b></div>
          <div><span>做种 / 活动</span><b class="tone-ok">${Number(st.active || 0).toLocaleString()}</b></div>
          <div><span>暂停</span><b class="${st.paused ? 'tone-warn' : ''}">${Number(st.paused || 0).toLocaleString()}</b></div>
          <div><span>错误</span><b class="${st.error ? 'tone-danger' : ''}">${Number(st.error || 0).toLocaleString()}</b></div>
        </div>
      </article>
    `;
    box.innerHTML = `${card('qB', 'qb', srcName, s)}<div class="transfer-client-arrow" aria-hidden="true">→</div>${card('TR', 'tr', dstName, t)}`;
  }

  function _normPath(value) {
    const text = String(value || '').trim().replace(/\\/g, '/');
    if (text === '/') return '/';
    return text.replace(/\/+$/, '');
  }

  function _matchesDirFilter(item, dirQ) {
    if (!dirQ) return true;
    const src = _normPath(item.source_path);
    const dst = _normPath(item.target_path);
    const matchOne = p => Boolean(p && (p === dirQ || (dirQ === '/' ? p.startsWith('/') : p.startsWith(dirQ + '/'))));
    return matchOne(src) || matchOne(dst);
  }

  function _matchesIdleFilter(item, minIdleSec, nowTs) {
    if (minIdleSec <= 0) return true;
    const lastAct = Number(item.last_activity || 0);
    if (!Number.isFinite(lastAct) || lastAct <= 0) return true;
    return (nowTs - lastAct) >= minIdleSec;
  }

  function _isSkippedStatus(status) {
    return status === 'skip_incomplete' || status === 'skip_transferred' || status === 'skip_dead';
  }

  function getBaseFilteredPools() {
    if (!transferPreview) return { qb: [], trOnly: [] };
    const dirQ = _normPath(transferDirFilter);
    const minIdleSec = Math.max(0, Number(transferIdleDays || 0)) * 86400;
    const nowTs = Date.now() / 1000;
    const qbItems = transferPreview.items || [];
    const trItems = transferPreview.transferred_items || [];
    if (!dirQ && minIdleSec <= 0) {
      return { qb: qbItems, trOnly: trItems };
    }
    const matchBase = i => _matchesDirFilter(i, dirQ) && _matchesIdleFilter(i, minIdleSec, nowTs);
    return {
      qb: qbItems.filter(matchBase),
      trOnly: trItems.filter(matchBase),
    };
  }

  function getFilteredViewItems(pools) {
    if (!transferPreview) return [];
    const { qb: qbItems, trOnly } = pools || getBaseFilteredPools();
    let pool = [];
    if (transferView === 'ready') {
      pool = qbItems.filter(i => i.status === 'ready');
    } else if (transferView === 'done') {
      pool = [
        ...trOnly,
        ...qbItems.filter(i => i.status === 'skip_exists'),
      ];
    } else if (transferView === 'skipped') {
      pool = qbItems.filter(i => _isSkippedStatus(i.status));
    } else {
      pool = [...qbItems, ...trOnly];
    }
    const q = transferSearchQuery.trim().toLowerCase();
    if (!q) return pool;
    return pool.filter(i => {
      if (i._search === undefined) {
        i._search = [i.name, i.site_name, i.source_path, i.target_path, ...(i.tags || []), ...(i.tr_labels || []), i.category].join(' ').toLowerCase();
      }
      return i._search.includes(q);
    });
  }

  function renderTransferDirOptions() {
    const dirSel = document.querySelector('#transfer-dir-filter');
    if (!dirSel || !Array.isArray(transferPreview?.directories)) return;
    const dirs = transferPreview.directories;
    if (transferDirFilter && !dirs.includes(transferDirFilter)) {
      transferDirFilter = '';
    }
    dirSel.innerHTML = '<option value="">目录：全部目录</option>' + dirs.map(d => `<option value="${_esc(d)}"${d === transferDirFilter ? ' selected' : ''}>${_esc(d)}</option>`).join('');
    dirSel.value = transferDirFilter;
  }

  function pruneSelectedToCurrentFilters() {
    if (!transferPreview) return;
    const { qb } = getBaseFilteredPools();
    const allowedReady = new Set();
    for (const item of qb) {
      if (item.status === 'ready') allowedReady.add(item.hash);
    }
    for (const h of Array.from(transferSelected)) {
      if (!allowedReady.has(h)) transferSelected.delete(h);
    }
  }

  function renderTransferPreview() {
    const box = document.querySelector('#transfer-preview-box');
    const summaryEl = document.querySelector('#transfer-preview-summary');
    const warnEl = document.querySelector('#transfer-preview-warnings');
    const tbody = document.querySelector('#transfer-preview-tbody');
    if (!box || !summaryEl || !tbody) return;

    if (!transferPreview) {
      return;
    }
    renderClientStats();
    const c = transferPreview.counts || {};
    const pools = getBaseFilteredPools();
    const qbItems = pools.qb;
    const trOnly = pools.trOnly;
    let readyCount = 0;
    let readyBytes = 0;
    let skipExistsCount = 0;
    let skipCount = 0;
    const staleLedgerHashes = [];
    for (const item of qbItems) {
      if (item.status === 'ready') {
        readyCount += 1;
        readyBytes += Number(item.size || 0);
      } else if (item.status === 'skip_exists') {
        skipExistsCount += 1;
      } else if (_isSkippedStatus(item.status)) {
        skipCount += 1;
        if (item.status === 'skip_transferred') staleLedgerHashes.push(item.hash);
      }
    }
    const doneCount = trOnly.length + skipExistsCount;
    const setTabCount = (id, val) => { const el = document.querySelector(id); if (el) el.textContent = String(val); };
    setTabCount('#tr-tab-ready', readyCount);
    setTabCount('#tr-tab-done', doneCount);
    setTabCount('#tr-tab-skipped', skipCount);
    setTabCount('#tr-tab-all', qbItems.length + trOnly.length);

    const readySize = _bytes(readyBytes);
    const visible = getFilteredViewItems(pools);
    const staleBtnHtml = transferView === 'skipped' && staleLedgerHashes.length
      ? `<button type="button" id="transfer-reset-all-ledger" class="button small">一键重置失效账本 (${staleLedgerHashes.length})</button>`
      : '';
    summaryEl.innerHTML = `
      <span class="transfer-pill tone-ok">当前视图显示 ${visible.length} 个</span>
      <span class="muted">待转种 ${readyCount} 个（${readySize}） · TR 总计 ${c.in_tr_total || 0} 个 · qB ${_esc(transferPreview.qb_version || '-')}</span>
      ${staleBtnHtml}
    `;
    summaryEl.querySelector('#transfer-reset-all-ledger')?.addEventListener('click', () => resetTransferLedger(staleLedgerHashes));

    if (warnEl) {
      const warns = transferPreview.warnings || [];
      warnEl.classList.toggle('hidden', !warns.length);
      warnEl.textContent = warns.join('；');
    }

    const selectAllEl = document.querySelector('#transfer-select-all');
    const visibleReady = visible.filter(i => i.status === 'ready');
    if (selectAllEl) {
      selectAllEl.classList.toggle('hidden', !visibleReady.length);
      selectAllEl.checked = visibleReady.length > 0 && visibleReady.every(i => transferSelected.has(i.hash));
    }

    if (!visible.length) {
      tbody.innerHTML = '<tr><td colspan="5" class="muted">当前视图或筛选条件下没有匹配的任务。</td></tr>';
      updateExecuteButtonState();
      return;
    }

    const statusLabels = {
      ready: ['待转种', 'tone-ok'],
      transferred_in_tr: ['已在 TR', 'tone-ok'],
      skip_exists: ['TR 已存在', 'tone-muted'],
      skip_incomplete: ['未就绪', 'tone-warn'],
      skip_transferred: ['已迁移', 'tone-muted'],
      skip_dead: ['死种', 'tone-danger'],
    };

    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const srcUrl = (transferEndpoints.sources || []).find(s => s.id === srcId)?.url || '';

    tbody.innerHTML = visible.slice(0, 300).map(item => {
      const canSelect = item.status === 'ready';
      const checked = canSelect && transferSelected.has(item.hash);
      const [label, cls] = statusLabels[item.status] || [item.status, 'tone-muted'];
      const pathText = item.source_path === item.target_path
        ? _esc(item.target_path || '-')
        : `${_esc(item.source_path)} → ${_esc(item.target_path)}`;
      const displayTags = (item.tr_labels && item.tr_labels.length ? item.tr_labels : item.tags || []).slice(0, 6);
      const tagsHtml = displayTags.length
        ? `<div class="transfer-tags-inline">${displayTags.map(t => `<span class="transfer-tag-chip">${_esc(t)}</span>`).join('')}</div>`
        : '';
      const checkCell = canSelect
        ? `<input type="checkbox" class="transfer-row-check" data-hash="${_esc(item.hash)}" ${checked ? 'checked' : ''}>`
        : '';
      let actionCell = `<span class="transfer-pill ${cls}">${label}</span>`;
      if (item.status === 'skip_transferred') {
        actionCell = `<button type="button" class="button small transfer-reset-one" data-hash="${_esc(item.hash)}">允许重转</button>`;
      } else if ((item.status === 'skip_incomplete' || item.status === 'skip_dead') && srcUrl) {
        actionCell = `<span class="transfer-pill ${cls}">${label}</span> <a class="text-button" href="${_esc(srcUrl)}" target="_blank" rel="noopener noreferrer">去 qB ↗</a>`;
      }
      return `
        <tr>
          <td>${checkCell}</td>
          <td class="transfer-name-cell"><div class="transfer-name" title="${_esc(item.name)}">${_esc(item.name)}</div><div class="muted transfer-sub">${item.site_name ? _esc(item.site_name) + ' · ' : ''}${_esc(item.reason || '')}</div>${tagsHtml}</td>
          <td class="num">${_bytes(item.size)}</td>
          <td class="transfer-path-cell" title="${pathText}">${pathText}</td>
          <td>${actionCell}</td>
        </tr>
      `;
    }).join('') + (visible.length > 300 ? `<tr><td colspan="5" class="muted">列表仅展示前 300 条，共 ${visible.length} 条；可用上方搜索框或目录筛选快速定位。</td></tr>` : '');

    tbody.querySelectorAll('.transfer-reset-one').forEach(btn => {
      btn.addEventListener('click', () => resetTransferLedger([btn.dataset.hash]));
    });
    tbody.querySelectorAll('.transfer-row-check').forEach(cb => {
      cb.addEventListener('change', () => {
        const h = cb.dataset.hash;
        if (cb.checked) transferSelected.add(h);
        else transferSelected.delete(h);
        if (selectAllEl) {
          selectAllEl.checked = visibleReady.length > 0 && visibleReady.every(i => transferSelected.has(i.hash));
        }
        updateExecuteButtonState();
      });
    });
    updateExecuteButtonState();
  }

  function renderTransferReport(report) {
    const box = document.querySelector('#transfer-report-box');
    const summaryEl = document.querySelector('#transfer-report-summary');
    const tbody = document.querySelector('#transfer-report-tbody');
    const cleanBtn = document.querySelector('#transfer-cleanup-failed-btn');
    if (!box || !summaryEl || !tbody) return;
    if (!report) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    const s = report.summary || {};
    summaryEl.innerHTML = `
      <span class="transfer-pill tone-ok">成功 ${s.ok || 0}</span>
      <span class="transfer-pill tone-muted">跳过 ${s.skip || 0}</span>
      <span class="transfer-pill tone-danger">校验未通过 ${s.verify_failed || 0}</span>
      <span class="transfer-pill tone-danger">错误 ${s.error || 0}</span>
      ${report.cancelled ? '<span class="transfer-pill tone-warn">已中途取消</span>' : ''}
    `;

    const failedHashes = report.failed_tr_hashes || [];
    if (cleanBtn) {
      cleanBtn.classList.toggle('hidden', !failedHashes.length);
      cleanBtn.dataset.targetId = report.target_id || 'transmission';
      cleanBtn.dataset.hashes = JSON.stringify(failedHashes);
      cleanBtn.textContent = `一键清理 TR 失败任务 (${failedHashes.length} 个，不删文件)`;
    }
    const cleanSrcBtn = document.querySelector('#transfer-cleanup-source-btn');
    const pausedSourceHashes = report.paused_source_hashes || [];
    if (cleanSrcBtn) {
      cleanSrcBtn.classList.toggle('hidden', !pausedSourceHashes.length);
      cleanSrcBtn.dataset.sourceId = report.source_id || 'qb';
      cleanSrcBtn.dataset.hashes = JSON.stringify(pausedSourceHashes);
      cleanSrcBtn.textContent = `一键移除 qB 已停旧任务 (${pausedSourceHashes.length} 个，不删文件)`;
    }

    const items = report.items || [];
    const zeroHint = document.querySelector('#transfer-zero-hint');
    if (zeroHint) {
      const zeroItems = items.filter(i => i.status === 'verify_failed' && Number(i.percent_done || 0) < 0.001);
      if (zeroItems.length) {
        const sampleDir = String(zeroItems[0].target_path || '').replace(/"/g, '\\"');
        const cmd = sampleDir ? `sudo chmod -R a+rX "${sampleDir}"` : 'sudo chmod -R a+rX "/你的PT目录"';
        zeroHint.innerHTML = `<div><strong>校验为 0% 常见原因（飞牛 fnOS / 群晖 / Docker）：</strong><br>1. 目标路径映射与 TR 实际目录不一致；<br>2. qB 创建的文件默认仅 qB 账号可读（如 <code>0700</code>），TR 账号无读权限会秒报 0%。可在 NAS SSH 执行 <code>${_esc(cmd)}</code> 后重跑（不改属主、不影响 qB 做种）。</div><button type="button" id="transfer-copy-chmod" class="button small">复制命令</button>`;
        zeroHint.classList.remove('hidden');
        zeroHint.querySelector('#transfer-copy-chmod')?.addEventListener('click', () => {
          navigator.clipboard?.writeText(cmd).then(() => _toast('已复制权限修复命令')).catch(() => _toast(cmd));
        });
      } else {
        zeroHint.classList.add('hidden');
        zeroHint.innerHTML = '';
      }
    }
    const toneMap = { ok: 'tone-ok', skip: 'tone-muted', verify_failed: 'tone-danger', error: 'tone-danger' };
    const textMap = { ok: '成功', skip: '跳过', verify_failed: '校验未过', error: '错误' };
    tbody.innerHTML = items.slice(0, 200).map(item => `
      <tr>
        <td><span class="transfer-pill ${toneMap[item.status] || 'tone-muted'}">${textMap[item.status] || item.status}</span></td>
        <td class="transfer-name-cell"><div class="transfer-name" title="${_esc(item.name)}">${_esc(item.name)}</div></td>
        <td class="muted">${_esc(item.message || '')}</td>
      </tr>
    `).join('');
  }

  async function resetTransferLedger(hashes) {
    if (!hashes || !hashes.length) return;
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    try {
      const res = await api('transfer/reset-ledger', {
        source_id: srcId,
        target_id: dstId,
        hashes,
      });
      _toast(`已重置 ${res.removed || hashes.length} 条账本记录，任务已回到「待转种」`);
      await runTransferPreview();
    } catch (err) {
      _toast(err.message || '重置账本失败', true);
    }
  }

  async function runTransferPreview() {
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    if (!srcId || !dstId) return;
    const tagFilter = (document.querySelector('#transfer-tag-filter')?.value || '').trim();
    const skipTransferred = Boolean(document.querySelector('#transfer-skip-transferred')?.checked);
    const skipDeadEl = document.querySelector('#transfer-skip-dead');
    const skipDead = skipDeadEl ? Boolean(skipDeadEl.checked) : true;
    const btn = document.querySelector('#transfer-preview-btn');
    if (btn) { btn.disabled = true; btn.textContent = '刷新中…'; }
    try {
      transferPreview = await api('transfer/preview', {
        source_id: srcId,
        target_id: dstId,
        hashes: transferContext.hashes,
        resource_ids: transferContext.resource_ids,
        site_id: transferContext.site_id,
        tag_filter: tagFilter,
        dir_filter: '',
        min_idle_days: 0,
        path_rules: collectPathRules(),
        skip_transferred: skipTransferred,
        skip_dead: skipDead,
      });
      renderTransferDirOptions();
      const pools = getBaseFilteredPools();
      transferSelected = new Set(pools.qb.filter(i => i.status === 'ready').map(i => i.hash));
      renderTransferPreview();
    } catch (err) {
      _toast(err.message || '读取转种列表失败', true);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = '↻ 刷新列表'; }
    }
  }

  function stopTransferPoll() {
    if (transferPollTimer) {
      clearInterval(transferPollTimer);
      transferPollTimer = null;
    }
  }

  function startTransferJobPoll() {
    stopTransferPoll();
    const progBox = document.querySelector('#transfer-progress-box');
    const progBar = document.querySelector('#transfer-progress-bar');
    const progText = document.querySelector('#transfer-progress-text');
    if (progBox) progBox.classList.remove('hidden');

    transferPollTimer = setInterval(async () => {
      try {
        const job = await api('job');
        if (!job || job.kind !== 'transfer') {
          stopTransferPoll();
          if (progBox) progBox.classList.add('hidden');
          return;
        }
        const total = Number(job.total || 0);
        const done = Number(job.done || 0);
        const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
        if (progBar) progBar.value = pct;
        if (progText) progText.textContent = job.message || `已处理 ${done}/${total}`;

        if (job.status !== 'running') {
          stopTransferPoll();
          if (progBox) progBox.classList.add('hidden');
          const ep = await api('transfer/endpoints');
          transferEndpoints = ep;
          renderTransferReport(ep.last_report);
          runTransferPreview();
          if (job.status === 'error') {
            _toast(job.message || '转种迁移出错', true);
          } else if (job.status === 'cancelled') {
            _toast('转种已安全中断（已完成部分已保留）');
          } else {
            _toast('qB → TR 全自动转种已完成');
          }
        }
      } catch {
        stopTransferPoll();
      }
    }, 1000);
  }

  async function runTransferExecute() {
    const hashes = Array.from(transferSelected);
    if (!hashes.length) return;
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    const switchMode = document.querySelector('#transfer-switch-mode')?.value || 'pause_source';
    const concurrency = Number(document.querySelector('#transfer-concurrency')?.value || 2);
    const syncTags = Boolean(document.querySelector('#transfer-sync-tags')?.checked);
    const syncCategory = Boolean(document.querySelector('#transfer-sync-category')?.checked);
    const extraLabel = (document.querySelector('#transfer-extra-label')?.value || '').trim();
    const skipTransferred = Boolean(document.querySelector('#transfer-skip-transferred')?.checked);
    const fastMode = Boolean(document.querySelector('#transfer-fast-mode')?.checked);
    const trConfigDir = (document.querySelector('#transfer-tr-config-dir')?.value || '').trim();
    const trStopCmd = (document.querySelector('#transfer-tr-stop-cmd')?.value || '').trim();
    const trStartCmd = (document.querySelector('#transfer-tr-start-cmd')?.value || '').trim();
    if (fastMode && !trConfigDir) {
      _toast('极速免校验模式请先填写 Transmission 配置目录（可点预设一键填入）', true);
      return;
    }
    if (fastMode) {
      try {
        localStorage.setItem('qbclean.fastTrCfg', JSON.stringify({ trConfigDir, trStopCmd, trStartCmd }));
      } catch {}
    }

    try {
      await api('transfer/execute', {
        source_id: srcId,
        target_id: dstId,
        hashes,
        path_rules: collectPathRules(),
        switch_mode: switchMode,
        sync_tags: syncTags,
        sync_category_as_label: syncCategory,
        extra_label: extraLabel,
        verify_concurrency: concurrency,
        skip_transferred: skipTransferred,
        fast_mode: fastMode,
        tr_config_dir: trConfigDir,
        tr_stop_cmd: trStopCmd,
        tr_start_cmd: trStartCmd,
      });
      if (typeof pollJob === 'function') pollJob();
      startTransferJobPoll();
    } catch (err) {
      _toast(err.message || '启动转种迁移失败', true);
    }
  }

  async function probeFastTransferEnv() {
    const box = document.querySelector('#transfer-fast-probe-box');
    const wrap = document.querySelector('#transfer-fast-toggle-wrap');
    const toggle = document.querySelector('#transfer-fast-mode');
    const cfgBox = document.querySelector('#transfer-fast-config');
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    if (box) box.textContent = '正在自动检测 NAS 系统、qB 与 Transmission 部署方式…';
    try {
      const res = await api('transfer/fast-probe?source_id=' + encodeURIComponent(srcId) + '&target_id=' + encodeURIComponent(dstId));
      if (res && res.supported) {
        if (wrap) wrap.classList.remove('hidden');
        if (box) box.textContent = `✅ ${res.summary || '当前环境支持极速免校验模式'}`;
        const dEl = document.querySelector('#transfer-tr-config-dir');
        const sEl = document.querySelector('#transfer-tr-stop-cmd');
        const stEl = document.querySelector('#transfer-tr-start-cmd');
        if (dEl) dEl.value = res.tr_config_dir || '';
        if (sEl) sEl.value = res.tr_stop_cmd || '';
        if (stEl) stEl.value = res.tr_start_cmd || '';
      } else {
        if (toggle) toggle.checked = false;
        if (wrap) wrap.classList.add('hidden');
        if (cfgBox) cfgBox.classList.add('hidden');
        if (box) box.textContent = `ℹ️ 暂未开放极速免校验：${res?.summary || '当前环境不满足安全前置条件，请使用标准校验模式'}`;
      }
      updateExecuteButtonState();
    } catch (err) {
      if (toggle) toggle.checked = false;
      if (wrap) wrap.classList.add('hidden');
      if (cfgBox) cfgBox.classList.add('hidden');
      if (box) box.textContent = `ℹ️ 极速免校验环境检测未通过：${err.message || '请使用标准校验模式'}`;
      updateExecuteButtonState();
    }
  }

  async function onEnterTransferPage() {
    renderTransferScopeBadge();
    try {
      transferEndpoints = await api('transfer/endpoints');
      renderTransferEndpoints();
      renderTransferReport(transferEndpoints.last_report);
      if ((transferEndpoints.sources || []).length && (transferEndpoints.targets || []).length) {
        probeFastTransferEnv();
        await runTransferPreview();
      }
    } catch (err) {
      _toast(err.message || '读取下载器列表失败', true);
    }
  }

  function openTransferModal(opts = {}) {
    transferContext = {
      hashes: Array.isArray(opts.hashes) ? opts.hashes : [],
      resource_ids: Array.isArray(opts.resource_ids) ? opts.resource_ids : [],
      site_id: opts.site_id || '',
      label: opts.label || '',
    };
    if (typeof showPage === 'function') showPage('transfer');
    else onEnterTransferPage();
  }

  function initTransferAndNotify() {
    const notifyForm = document.querySelector('#notification-form');
    if (notifyForm) {
      notifyForm.addEventListener('submit', e => {
        e.preventDefault();
        saveNotificationSettings(false);
      });
    }
    document.querySelector('#notify-test-btn')?.addEventListener('click', testBarkNotification);
    document.querySelector('#notify-clear-key')?.addEventListener('click', () => saveNotificationSettings(true));

    // Load notification settings when entering Notifications tab or after bootstrap
    document.querySelectorAll('[data-settings-tab="notifications"]').forEach(btn => {
      btn.addEventListener('click', loadNotificationSettings);
    });
    setTimeout(loadNotificationSettings, 600);

    // Transfer page bindings
    document.querySelector('#transfer-add-rule')?.addEventListener('click', () => addPathRuleRow());
    document.querySelector('#transfer-preview-btn')?.addEventListener('click', runTransferPreview);
    document.querySelector('#transfer-execute-btn')?.addEventListener('click', runTransferExecute);
    document.querySelector('#transfer-source')?.addEventListener('change', () => { renderTransferEndpoints(); runTransferPreview(); });
    document.querySelector('#transfer-target')?.addEventListener('change', () => { renderTransferEndpoints(); runTransferPreview(); });
    document.querySelector('#transfer-dir-filter')?.addEventListener('change', e => {
      transferDirFilter = (e.target.value || '').trim();
      pruneSelectedToCurrentFilters();
      renderTransferPreview();
    });
    document.querySelector('#transfer-skip-transferred')?.addEventListener('change', runTransferPreview);
    document.querySelector('#transfer-skip-dead')?.addEventListener('change', runTransferPreview);
    const fastToggle = document.querySelector('#transfer-fast-mode');
    const fastBox = document.querySelector('#transfer-fast-config');
    if (fastToggle && fastBox) {
      fastToggle.addEventListener('change', () => {
        fastBox.classList.toggle('hidden', !fastToggle.checked);
        updateExecuteButtonState();
      });
    }
    document.querySelector('#transfer-fast-reprobe')?.addEventListener('click', probeFastTransferEnv);
    document.querySelector('#transfer-idle-select')?.addEventListener('change', e => {
      transferIdleDays = Number(e.target.value || 0);
      pruneSelectedToCurrentFilters();
      renderTransferPreview();
    });
    document.querySelector('#transfer-search-input')?.addEventListener('input', e => {
      transferSearchQuery = e.target.value || '';
      clearTimeout(transferSearchTimer);
      transferSearchTimer = setTimeout(renderTransferPreview, 120);
    });
    document.querySelectorAll('[data-transfer-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        transferView = btn.dataset.transferView || 'ready';
        document.querySelectorAll('[data-transfer-view]').forEach(b => b.classList.toggle('active', b === btn));
        renderTransferPreview();
      });
    });
    document.querySelector('#transfer-select-ready')?.addEventListener('click', () => {
      const visibleReady = getFilteredViewItems().filter(i => i.status === 'ready');
      transferSelected = new Set(visibleReady.map(i => i.hash));
      renderTransferPreview();
    });
    document.querySelector('#transfer-clear-select')?.addEventListener('click', () => {
      transferSelected = new Set();
      renderTransferPreview();
    });
    document.querySelector('#transfer-select-all')?.addEventListener('change', e => {
      const checked = e.target.checked;
      const visibleReady = getFilteredViewItems().filter(i => i.status === 'ready');
      transferSelected = checked ? new Set(visibleReady.map(i => i.hash)) : new Set();
      renderTransferPreview();
    });
    document.querySelector('#transfer-cancel-btn')?.addEventListener('click', async () => {
      try {
        const res = await api('transfer/cancel', {});
        _toast(res.message || '已发送取消请求');
      } catch (err) {
        _toast(err.message || '取消失败', true);
      }
    });
    document.querySelector('#transfer-cleanup-failed-btn')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      let hashes = [];
      try { hashes = JSON.parse(btn.dataset.hashes || '[]'); } catch { hashes = []; }
      if (!hashes.length) return;
      btn.disabled = true;
      try {
        const res = await api('transfer/cleanup-failed', {
          target_id: btn.dataset.targetId || 'transmission',
          hashes,
        });
        _toast(`已从 Transmission 移除 ${res.removed || 0} 个失败任务（硬盘文件已保留）`);
        btn.classList.add('hidden');
      } catch (err) {
        _toast(err.message || '清理失败任务出错', true);
      } finally {
        btn.disabled = false;
      }
    });

    // Global job cancel button in top progress banner
    document.querySelector('#job-cancel')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = '正在中断…';
      try {
        const res = await api('job/cancel', {});
        _toast(res.message || '已请求中断，当前步骤结束后将停止');
      } catch (err) {
        _toast(err.message || '中断失败', true);
        btn.disabled = false;
        btn.textContent = '中断';
      }
    });

    document.querySelector('#transfer-cleanup-source-btn')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      let hashes = [];
      try { hashes = JSON.parse(btn.dataset.hashes || '[]'); } catch { hashes = []; }
      if (!hashes.length) return;
      if (!window.confirm(`确认从源 qBittorrent 移除这 ${hashes.length} 个已迁移并暂停的旧任务吗？（仅移除任务，绝不删除硬盘文件）`)) return;
      btn.disabled = true;
      try {
        const res = await api('transfer/cleanup-source', {
          source_id: btn.dataset.sourceId || 'qb',
          hashes,
        });
        _toast(`已从 qBittorrent 移除 ${res.removed || 0} 个旧任务（硬盘文件已保留）`);
        btn.classList.add('hidden');
      } catch (err) {
        _toast(err.message || '移除 qB 旧任务失败', true);
      } finally {
        btn.disabled = false;
      }
    });

    // Entry points: Settings button & Cross-seed more actions button (#nav-transfer uses data-page="transfer")
    document.querySelector('#open-transfer-modal-btn')?.addEventListener('click', () => openTransferModal());
    document.querySelector('#cross-batch-transfer')?.addEventListener('click', () => {
      const ids = typeof selectedResources !== 'undefined' ? Array.from(selectedResources) : [];
      openTransferModal({
        resource_ids: ids,
        label: ids.length ? `已勾选的 ${ids.length} 份资源` : '',
      });
    });
  }

  window.openTransferModal = openTransferModal;
  window.onEnterTransferPage = onEnterTransferPage;
  window.loadNotificationSettings = loadNotificationSettings;
  document.addEventListener('DOMContentLoaded', initTransferAndNotify);
})();
