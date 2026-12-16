/* Bark Notification Settings + qB -> Transmission Safe Transfer Modal */
(() => {
  let notifyState = null;
  let transferEndpoints = { sources: [], targets: [], last_report: null, path_maps: [] };
  let transferPreview = null;
  let transferSelected = new Set();
  let previewSequence = 0;
  let probeSequence = 0;
  let previewLoading = false;
  let pathRefreshTimer;
  let previewRules = [];
  let matchingReady = [];
  let pageReady = [];
  let previewPage = 1;
  let reportPage = 1;
  let reportItems = [];
  let retryableHashes = new Set();
  let reportStart;
  const cleanedFailed = new Set();
  const cleanedSource = new Set();
  let selectionScope = null;
  let submitting = false;
  let transferContext = { hashes: [], resource_ids: [], site_id: '', label: '' };
  let transferIdleDays = 0;
  let transferDirFilter = '';
  let transferView = 'ready';
  let transferSearchQuery = '';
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
    row.querySelector('.transfer-rule-del')?.addEventListener('click', () => {
      row.remove();
      schedulePathPreview();
    });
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
    const source = srcSel.value;
    const target = dstSel.value;
    srcSel.innerHTML = sources.length
      ? sources.map(s => `<option value="${_esc(s.id)}">${_esc(s.name)} (${_esc(s.url)})</option>`).join('')
      : '<option value="">未启用 qBittorrent</option>';
    dstSel.innerHTML = targets.length
      ? targets.map(t => `<option value="${_esc(t.id)}">${_esc(t.name)} (${_esc(t.url)})</option>`).join('')
      : '<option value="">未启用 Transmission</option>';

    if (sources.some(s => s.id === source)) srcSel.value = source;
    if (targets.some(t => t.id === target)) dstSel.value = target;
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
        runTransferPreview();
      });
    } else {
      badge.classList.add('hidden');
      badge.innerHTML = '';
    }
  }

  function schedulePathPreview() {
    clearTimeout(pathRefreshTimer);
    // Invalidate in-flight reads before the debounce interval starts.
    previewSequence++;
    previewLoading = true;
    updateExecuteButtonState();
    pathRefreshTimer = setTimeout(runTransferPreview, 300);
  }

  function selectedMatches() {
    return matchingReady.filter(hash => transferSelected.has(hash));
  }

  function updateExecuteButtonState() {
    const btn = document.querySelector('#transfer-execute-btn');
    if (!btn) return;
    const n = selectedMatches().length;
    const outside = transferSelected.size - n;
    const onPage = pageReady.filter(hash => transferSelected.has(hash)).length;
    const pageCheck = document.querySelector('#transfer-select-all');
    if (pageCheck) {
      pageCheck.disabled = !pageReady.length || previewLoading;
      pageCheck.checked = onPage > 0 && onPage === pageReady.length;
      pageCheck.indeterminate = onPage > 0 && onPage < pageReady.length;
    }
    const selectReady = document.querySelector('#transfer-select-ready');
    if (selectReady) {
      selectReady.disabled = !matchingReady.length || previewLoading;
      selectReady.textContent = `全选匹配项 (${matchingReady.length})`;
    }
    const note = document.querySelector('#transfer-selection-info');
    if (note) {
      note.textContent = previewLoading ? '正在更新预览…' :
        `本页已选 ${onPage} 项，合计提交 ${n} 项` + (outside ? `，筛选外 ${outside} 项已排除` : '');
    }
    const isFast = Boolean(document.querySelector('#transfer-fast-mode')?.checked);
    btn.disabled = n === 0 || previewLoading || submitting || Boolean(transferPollTimer);
    const mode = document.querySelector('#transfer-switch-mode')?.value || 'pause_source';
    const strategy = {
      delete_source: ['转种并移除旧任务', 'TR 接管做种，移除 qB 旧任务并保留文件。'],
      pause_source: ['转种并暂停源任务', 'TR 接管做种，qB 旧任务保留并暂停。'],
      verify_only: [isFast ? '仅导入' : '仅校验', 'TR 任务保持暂停，qB 保持原状态。'],
    }[mode];
    const hint = document.querySelector('#transfer-strategy-info');
    if (hint) {
      hint.textContent = (isFast ? '极速模式核对文件大小并重启 TR。' : '校验通过后，') + strategy[1];
    }
    const action = (isFast ? '极速' : '') + strategy[0];
    btn.textContent = submitting ? '提交中…' : action + (n ? ` (${n} 项)` : '');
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

  function pageItems(kind, items, page) {
    const pages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
    const current = Math.max(1, Math.min(page, pages));
    const start = (current - 1) * PAGE_SIZE;
    const rows = items.slice(start, start + PAGE_SIZE);
    const pager = document.querySelector(`#transfer-${kind}-pages`);
    pager.classList.toggle('hidden', pages === 1);
    pager.querySelector('span').textContent = `${start + 1}–${start + rows.length} / ${items.length} 项`;
    pager.querySelector('[data-step="-1"]').disabled = current === 1;
    pager.querySelector('[data-step="1"]').disabled = current === pages;
    return { current, rows };
  }

  // Reuse rows only for the same preview objects. A fresh response replaces their data.
  function reconcileRows(tbody, items, cells, columns, empty) {
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="${columns}" class="muted">${empty}</td></tr>`;
      return;
    }
    const old = new Map(Array.from(tbody.children, row => [row.transferItem, row]));
    const wanted = new Set(items);
    for (const [item, row] of old) {
      if (!wanted.has(item)) row.remove();
    }
    items.forEach((item, index) => {
      let row = old.get(item);
      if (!row) {
        row = document.createElement('tr');
        row.transferItem = item;
        row.innerHTML = cells(item);
      }
      const atIndex = tbody.children[index];
      if (atIndex !== row) tbody.insertBefore(row, atIndex || null);
    });
  }

  function syncSelection() {
    document.querySelectorAll('#transfer-preview-tbody .transfer-row-check').forEach(cb => {
      cb.checked = transferSelected.has(cb.dataset.hash);
    });
    updateExecuteButtonState();
  }

  function renderTransferPreview() {
    if (!transferPreview) return;
    const summaryEl = document.querySelector('#transfer-preview-summary');
    const warnEl = document.querySelector('#transfer-preview-warnings');
    const tbody = document.querySelector('#transfer-preview-tbody');
    const c = transferPreview.counts || {};
    const pools = getBaseFilteredPools();
    const qbItems = pools.qb;
    const trOnly = pools.trOnly;
    let readyCount = 0;
    let readyBytes = 0;
    let skipExistsCount = 0;
    let skipCount = 0;
    for (const item of qbItems) {
      if (item.status === 'ready') {
        readyCount += 1;
        readyBytes += Number(item.size || 0);
      } else if (item.status === 'skip_exists') {
        skipExistsCount += 1;
      } else if (_isSkippedStatus(item.status)) {
        skipCount += 1;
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
    const staleLedgerHashes = visible.filter(i => i.status === 'skip_transferred').map(i => i.hash);
    const staleBtnHtml = transferView === 'skipped' && staleLedgerHashes.length
      ? `<button type="button" id="transfer-reset-all-ledger" class="button small">一键重置失效账本 (${staleLedgerHashes.length})</button>`
      : '';
    summaryEl.innerHTML = `
      <span class="transfer-pill tone-ok">匹配 ${visible.length} 个</span>
      <span id="transfer-selection-info" role="status" class="transfer-pill"></span>
      <span class="muted">待转种 ${readyCount} 个（${readySize}） · TR 总计 ${c.in_tr_total || 0} 个 · qB ${_esc(transferPreview.qb_version || '-')}</span>
      ${staleBtnHtml}
    `;
    summaryEl.querySelector('#transfer-reset-all-ledger')?.addEventListener('click', () => resetTransferLedger(staleLedgerHashes));

    if (warnEl) {
      const warns = transferPreview.warnings || [];
      warnEl.classList.toggle('hidden', !warns.length);
      warnEl.textContent = warns.join('；');
    }

    const { current, rows } = pageItems('preview', visible, previewPage);
    previewPage = current;
    matchingReady = visible.filter(i => i.status === 'ready').map(i => i.hash);
    pageReady = rows.filter(i => i.status === 'ready').map(i => i.hash);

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

    reconcileRows(tbody, rows, item => {
      const canSelect = item.status === 'ready';
      const [label, cls] = statusLabels[item.status] || [item.status, 'tone-muted'];
      const pathText = item.source_path === item.target_path
        ? _esc(item.target_path || '-')
        : `${_esc(item.source_path)} → ${_esc(item.target_path)}`;
      const displayTags = (item.tr_labels && item.tr_labels.length ? item.tr_labels : item.tags || []).slice(0, 6);
      const tagsHtml = displayTags.length
        ? `<div class="transfer-tags-inline">${displayTags.map(t => `<span class="transfer-tag-chip">${_esc(t)}</span>`).join('')}</div>`
        : '';
      const checkCell = canSelect
        ? `<input type="checkbox" class="transfer-row-check" data-hash="${_esc(item.hash)}" aria-label="选择 ${_esc(item.name || item.hash)}">`
        : '';
      let actionCell = `<span class="transfer-pill ${cls}">${label}</span>`;
      if (item.status === 'skip_transferred') {
        actionCell = `<button type="button" class="button small transfer-reset-one" data-hash="${_esc(item.hash)}">允许重转</button>`;
      } else if ((item.status === 'skip_incomplete' || item.status === 'skip_dead') && srcUrl) {
        actionCell = `<span class="transfer-pill ${cls}">${label}</span> <a class="text-button" href="${_esc(srcUrl)}" target="_blank" rel="noopener noreferrer">去 qB ↗</a>`;
      }
      return `
          <td>${checkCell}</td>
          <td class="transfer-name-cell"><div class="transfer-name" title="${_esc(item.name)}">${_esc(item.name)}</div><div class="muted transfer-sub">${_esc([item.site_name, canSelect ? '' : item.reason].filter(Boolean).join(' · '))}</div>${tagsHtml}</td>
          <td class="num">${_bytes(item.size)}</td>
          <td class="transfer-path-cell" title="${pathText}">${pathText}</td>
          <td>${actionCell}</td>
      `;
    }, 5, '没有匹配的任务');
    syncSelection();
  }

  function firstPreviewPage() {
    previewPage = 1;
    renderTransferPreview();
    document.querySelector('.transfer-page-table-scroll')?.scrollTo(0, 0);
  }

  function renderTransferReport(report, preview = null) {
    const box = document.querySelector('#transfer-report-box');
    const summaryEl = document.querySelector('#transfer-report-summary');
    const tbody = document.querySelector('#transfer-report-tbody');
    if (!box || !summaryEl || !tbody) return;
    if (!report) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    const s = report.summary || {};
    const pending = report.pending_source_hashes || [];
    const recovery = report.recovery_errors || [];
    const pausedBefore = new Set(report.originally_paused_hashes || []);
    summaryEl.innerHTML = `
      <span class="transfer-pill tone-ok">成功 ${s.ok || 0}</span>
      <span class="transfer-pill tone-muted">跳过 ${s.skip || 0}</span>
      <span class="transfer-pill tone-danger">校验未通过 ${s.verify_failed || 0}</span>
      <span class="transfer-pill tone-danger">错误 ${s.error || 0}</span>
      ${report.interrupted ? '<span class="transfer-pill tone-warn">意外中断</span>' : ''}
      ${pending.length ? `<span class="transfer-pill tone-warn">源任务待核对 ${pending.length} 个</span>` : ''}
      ${report.pending_tr_hashes?.length ? `<span class="transfer-pill tone-warn">TR 待恢复 ${report.pending_tr_hashes.length} 个</span>` : ''}
      ${recovery.map(message => `<span class="transfer-pill tone-danger">${_esc(message)}</span>`).join('')}
      ${report.cancelled ? '<span class="transfer-pill tone-warn">已中途取消</span>' : ''}
    `;

    const sameRoute = pending.length && preview && report.source_id === preview.source_id
      && report.target_id === preview.target_id;
    const tasks = new Map((sameRoute ? preview.items : []).map(item => [item.hash, item]));
    const targetOnly = new Map((sameRoute ? preview.transferred_items || [] : []).map(item => [item.hash, item]));
    const outstanding = pending.map(hash => {
      const task = tasks.get(hash);
      const original = pausedBefore.has(hash) ? '原已暂停' : '原在运行';
      let status = '请核对两端状态';
      if (task?.status === 'skip_exists') status = '两端均有任务，请核对 TR 做种状态';
      else if (targetOnly.has(hash)) status = '仅 TR 有任务，请核对加载结果';
      else if (task?.status === 'ready') status = '仅 qB 有任务，可重试';
      return { hash, status: 'pending', name: task?.name || targetOnly.get(hash)?.name || hash,
               message: `${original} · ${status}` };
    });
    retryableHashes = new Set(pending.filter(hash => tasks.get(hash)?.status === 'ready'));
    if (reportStart !== report.started_at) {
      reportStart = report.started_at;
      cleanedFailed.clear();
      cleanedSource.clear();
      reportPage = 1;
      document.querySelector('#transfer-report-filter').value = 'all';
      document.querySelector('#transfer-report-search').value = '';
    }
    reportItems = outstanding.concat(report.items || []);
    const zeroHint = document.querySelector('#transfer-zero-hint');
    if (zeroHint) {
      const zeroItems = reportItems.filter(i => i.status === 'verify_failed' && Number(i.percent_done) < 0.001);
      if (zeroItems.length) {
        const sampleDir = String(zeroItems[0].target_path || '').replace(/"/g, '\\"');
        const cmd = sampleDir ? `sudo chmod -R a+rX "${sampleDir}"` : 'sudo chmod -R a+rX "/你的PT目录"';
        zeroHint.innerHTML = `<div><strong>校验进度为 0%</strong>　请核对目标路径和 TR 的读取权限。下列命令会递归为所有用户开放目录读取和访问权限。<br><code>${_esc(cmd)}</code></div><button type="button" id="transfer-copy-chmod" class="button small">复制命令</button>`;
        zeroHint.classList.remove('hidden');
        zeroHint.querySelector('#transfer-copy-chmod')?.addEventListener('click', () => {
          navigator.clipboard?.writeText(cmd).then(() => _toast('已复制权限修复命令')).catch(() => _toast(cmd));
        });
      } else {
        zeroHint.classList.add('hidden');
        zeroHint.innerHTML = '';
      }
    }
    renderReportRows();
  }

  function updateReportActions(matches) {
    const report = transferEndpoints.last_report;
    const hashes = new Set(matches.map(item => item.hash));
    const failed = (report.failed_tr_hashes || []).filter(hash => hashes.has(hash) && !cleanedFailed.has(hash));
    const paused = (report.paused_source_hashes || []).filter(hash => hashes.has(hash) && !cleanedSource.has(hash));
    const clean = document.querySelector('#transfer-cleanup-failed-btn');
    const source = document.querySelector('#transfer-cleanup-source-btn');
    clean.classList.toggle('hidden', !failed.length);
    clean.dataset.targetId = report.target_id || 'transmission';
    clean.dataset.hashes = JSON.stringify(failed);
    clean.textContent = `移除 TR 失败任务 (${failed.length} 项，保留文件)`;
    source.classList.toggle('hidden', !paused.length);
    source.dataset.sourceId = report.source_id || 'qb';
    source.dataset.hashes = JSON.stringify(paused);
    source.textContent = `移除 qB 已停任务 (${paused.length} 项，保留文件)`;
    const retry = document.querySelector('#transfer-retry');
    const retryable = [...retryableHashes].filter(hash => hashes.has(hash));
    retry.classList.toggle('hidden', !retryable.length);
    retry.textContent = `仅勾选可重试任务 (${retryable.length})`;
    retry.onclick = () => {
      transferSelected = new Set(retryable);
      pruneSelectedToCurrentFilters();
      syncSelection();
    };
  }

  function renderReportRows() {
    const filter = document.querySelector('#transfer-report-filter').value;
    const query = document.querySelector('#transfer-report-search').value.trim().toLowerCase();
    const matches = reportItems.filter(item => {
      if (filter === 'failed') {
        if (item.status !== 'error' && item.status !== 'verify_failed') return false;
      } else if (filter !== 'all' && filter !== item.status) return false;
      return !query || [item.name, item.hash, item.message].join(' ').toLowerCase().includes(query);
    });
    updateReportActions(matches);
    const { current, rows } = pageItems('report', matches, reportPage);
    reportPage = current;
    document.querySelector('#transfer-report-count').textContent = `匹配 ${matches.length} 项`;
    const toneMap = { pending: 'tone-warn', ok: 'tone-ok', skip: 'tone-muted', verify_failed: 'tone-danger', error: 'tone-danger' };
    const textMap = { pending: '待核对', ok: '成功', skip: '跳过', verify_failed: '校验未过', error: '错误' };
    reconcileRows(document.querySelector('#transfer-report-tbody'), rows, item => `
      <td><span class="transfer-pill ${toneMap[item.status] || 'tone-muted'}">${_esc(textMap[item.status] || item.status)}</span></td>
      <td class="transfer-name-cell"><div class="transfer-name" title="${_esc(item.name)}">${_esc(item.name)}</div></td>
      <td class="muted">${_esc(item.message || '')}</td>
    `, 3, '没有匹配的结果');
    document.querySelector('.transfer-table-scroll')?.scrollTo(0, 0);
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
    clearTimeout(pathRefreshTimer);
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    if (!srcId || !dstId) return;
    const tagFilter = (document.querySelector('#transfer-tag-filter')?.value || '').trim();
    const skipTransferred = Boolean(document.querySelector('#transfer-skip-transferred')?.checked);
    const skipDeadEl = document.querySelector('#transfer-skip-dead');
    const skipDead = skipDeadEl ? Boolean(skipDeadEl.checked) : true;
    const sequence = ++previewSequence;
    const rules = collectPathRules();
    const report = transferEndpoints.last_report;
    const recovering = report?.pending_source_hashes?.length && report.source_id === srcId && report.target_id === dstId;
    const scope = JSON.stringify([srcId, dstId, transferContext.hashes, transferContext.resource_ids,
      transferContext.site_id, recovering ? report.started_at ?? true : null]);
    previewLoading = true;
    if (report?.pending_source_hashes?.length) renderTransferReport(report);
    updateExecuteButtonState();
    const btn = document.querySelector('#transfer-preview-btn');
    if (btn) { btn.disabled = true; btn.textContent = '刷新中…'; }
    try {
      const next = await api('transfer/preview', {
        source_id: srcId,
        target_id: dstId,
        hashes: transferContext.hashes,
        resource_ids: transferContext.resource_ids,
        site_id: transferContext.site_id,
        tag_filter: tagFilter,
        dir_filter: '',
        min_idle_days: 0,
        path_rules: rules,
        skip_transferred: skipTransferred,
        skip_dead: skipDead,
      });
      if (sequence !== previewSequence) return;
      transferPreview = next;
      previewRules = rules;
      renderClientStats();
      renderTransferDirOptions();
      if (scope !== selectionScope) {
        selectionScope = scope;
        transferSelected.clear();
        previewPage = 1;
      } else {
        pruneSelectedToCurrentFilters();
      }
      renderTransferPreview();
      renderTransferReport(transferEndpoints.last_report, transferPollTimer ? null : next);
    } catch (err) {
      if (sequence !== previewSequence) return;
      transferPreview = null;
      matchingReady = [];
      pageReady = [];
      renderClientStats();
      document.querySelector('#transfer-preview-pages')?.classList.add('hidden');
      const summary = document.querySelector('#transfer-preview-summary');
      const tbody = document.querySelector('#transfer-preview-tbody');
      if (summary) summary.textContent = '读取失败，请刷新列表';
      if (tbody) tbody.replaceChildren();
      _toast(err.message || '读取转种列表失败', true);
    } finally {
      if (sequence !== previewSequence) return;
      previewLoading = false;
      updateExecuteButtonState();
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
    const cancelBtn = document.querySelector('#transfer-cancel-btn');
    if (cancelBtn) cancelBtn.disabled = false;
    const progBox = document.querySelector('#transfer-progress-box');
    const progBar = document.querySelector('#transfer-progress-bar');
    const progText = document.querySelector('#transfer-progress-text');
    if (progBox) progBox.classList.remove('hidden');

    let reading = false;
    const timer = setInterval(async () => {
      if (reading) return;
      reading = true;
      try {
        const job = await api('job');
        if (timer !== transferPollTimer) return;
        if (!job || job.kind !== 'transfer') {
          stopTransferPoll();
          updateExecuteButtonState();
          if (progBox) progBox.classList.add('hidden');
          return;
        }
        const total = Number(job.total || 0);
        const done = Number(job.done || 0);
        const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
        if (progBar) progBar.value = pct;
        if (cancelBtn) cancelBtn.disabled = Boolean(job.cancelling);
        if (progText) progText.textContent = job.cancelling
          ? '正在中断，等待当前操作和服务恢复完成…'
          : job.message || `已处理 ${done}/${total}`;

        if (job.status !== 'running') {
          const ep = await api('transfer/endpoints');
          if (timer !== transferPollTimer) return;
          stopTransferPoll();
          if (progBox) progBox.classList.add('hidden');
          transferEndpoints = ep;
          renderTransferReport(ep.last_report);
          runTransferPreview();
          if (job.status === 'error') {
            _toast(job.message || '转种迁移出错', true);
          } else if (ep.last_report?.recovery_errors?.length || ep.last_report?.pending_tr_hashes?.length) {
            _toast('Transmission 恢复未确认，请查看转种报告', true);
          } else if (job.status === 'cancelled') {
            _toast(ep.last_report?.pending_source_hashes?.length ? '转种已中断，请核对源任务' : '转种已中断（已完成部分已保留）');
          } else {
            _toast('转种处理结束，请查看结果');
          }
        }
      } catch {
        if (timer === transferPollTimer && progText) progText.textContent = '正在重新连接转种任务…';
      } finally {
        reading = false;
      }
    }, 1000);
    transferPollTimer = timer;
    updateExecuteButtonState();
  }

  async function runTransferExecute() {
    if (submitting || previewLoading || transferPollTimer) return;
    if (!transferPreview) return;
    if (JSON.stringify(collectPathRules()) !== JSON.stringify(previewRules)) {
      await runTransferPreview();
      return;
    }
    const hashes = selectedMatches();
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

    submitting = true;
    updateExecuteButtonState();
    try {
      await api('transfer/execute', {
        source_id: srcId,
        target_id: dstId,
        hashes,
        path_rules: previewRules,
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
    } finally {
      submitting = false;
      updateExecuteButtonState();
    }
  }

  async function probeFastTransferEnv() {
    const sequence = ++probeSequence;
    const box = document.querySelector('#transfer-fast-probe-box');
    const wrap = document.querySelector('#transfer-fast-toggle-wrap');
    const toggle = document.querySelector('#transfer-fast-mode');
    const cfgBox = document.querySelector('#transfer-fast-config');
    const srcId = document.querySelector('#transfer-source')?.value || 'qb';
    const dstId = document.querySelector('#transfer-target')?.value || 'transmission';
    if (box) box.textContent = '正在自动检测 NAS 系统、qB 与 Transmission 部署方式…';
    try {
      const res = await api('transfer/fast-probe?source_id=' + encodeURIComponent(srcId) + '&target_id=' + encodeURIComponent(dstId));
      if (sequence !== probeSequence) return;
      if (res && res.supported) {
        if (wrap) wrap.classList.remove('hidden');
        if (box) box.textContent = `${res.summary || '当前环境支持极速免校验模式'}`;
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
      if (sequence !== probeSequence) return;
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
      if (transferEndpoints.running) {
        startTransferJobPoll();
        return;
      }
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

    // Load on demand after the app has initialized.
    document.querySelectorAll('[data-settings-tab="notifications"]').forEach(btn => {
      btn.addEventListener('click', loadNotificationSettings);
    });

    // Transfer page bindings
    document.querySelector('#transfer-add-rule')?.addEventListener('click', () => addPathRuleRow());
    document.querySelector('#transfer-path-rules')?.addEventListener('input', schedulePathPreview);
    document.querySelector('#transfer-switch-mode')?.addEventListener('change', updateExecuteButtonState);
    document.querySelector('#transfer-preview-btn')?.addEventListener('click', runTransferPreview);
    document.querySelector('#transfer-execute-btn')?.addEventListener('click', runTransferExecute);
    function changeEndpoint() {
      renderTransferEndpoints();
      if (fastToggle) fastToggle.checked = false;
      fastBox?.classList.add('hidden');
      document.querySelector('#transfer-fast-toggle-wrap')?.classList.add('hidden');
      probeFastTransferEnv();
      runTransferPreview();
    }
    document.querySelector('#transfer-source')?.addEventListener('change', changeEndpoint);
    document.querySelector('#transfer-target')?.addEventListener('change', changeEndpoint);
    document.querySelector('#transfer-dir-filter')?.addEventListener('change', e => {
      transferDirFilter = (e.target.value || '').trim();
      pruneSelectedToCurrentFilters();
      firstPreviewPage();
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
      firstPreviewPage();
    });
    document.querySelector('#transfer-search-input')?.addEventListener('input', e => {
      transferSearchQuery = e.target.value || '';
      firstPreviewPage();
    });
    document.querySelectorAll('[data-transfer-view]').forEach(btn => {
      btn.addEventListener('click', () => {
        transferView = btn.dataset.transferView || 'ready';
        document.querySelectorAll('[data-transfer-view]').forEach(b => {
          b.classList.toggle('active', b === btn);
          b.setAttribute('aria-selected', String(b === btn));
        });
        firstPreviewPage();
      });
    });
    document.querySelector('#transfer-select-ready')?.addEventListener('click', () => {
      transferSelected = new Set(matchingReady);
      syncSelection();
    });
    document.querySelector('#transfer-clear-select')?.addEventListener('click', () => {
      transferSelected.clear();
      syncSelection();
    });
    document.querySelector('#transfer-select-all')?.addEventListener('change', e => {
      for (const hash of pageReady) {
        if (e.target.checked) transferSelected.add(hash);
        else transferSelected.delete(hash);
      }
      syncSelection();
    });
    const previewRows = document.querySelector('#transfer-preview-tbody');
    previewRows.addEventListener('change', e => {
      const cb = e.target;
      if (!cb.matches('.transfer-row-check')) return;
      if (cb.checked) transferSelected.add(cb.dataset.hash);
      else transferSelected.delete(cb.dataset.hash);
      updateExecuteButtonState();
    });
    previewRows.addEventListener('click', e => {
      const reset = e.target.closest('.transfer-reset-one');
      if (reset) resetTransferLedger([reset.dataset.hash]);
    });
    document.querySelector('#transfer-preview-pages').addEventListener('click', e => {
      const step = e.target.closest('[data-step]')?.dataset.step;
      if (!step) return;
      previewPage += Number(step);
      renderTransferPreview();
      document.querySelector('.transfer-page-table-scroll')?.scrollTo(0, 0);
    });
    function filterReport() {
      reportPage = 1;
      renderReportRows();
    }
    document.querySelector('#transfer-report-search').addEventListener('input', filterReport);
    document.querySelector('#transfer-report-filter').addEventListener('change', filterReport);
    document.querySelector('#transfer-report-pages').addEventListener('click', e => {
      const step = e.target.closest('[data-step]')?.dataset.step;
      if (!step) return;
      reportPage += Number(step);
      renderReportRows();
    });
    document.querySelector('#transfer-cancel-btn')?.addEventListener('click', async e => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await api('transfer/cancel', {});
        _toast(res.message || '已发送取消请求');
      } catch (err) {
        btn.disabled = false;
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
        const started = reportStart;
        const res = await api('transfer/cleanup-failed', {
          target_id: btn.dataset.targetId || 'transmission',
          hashes,
        });
        _toast(`已从 Transmission 移除 ${res.removed || 0} 个失败任务（硬盘文件已保留）`);
        if (started === reportStart) {
          hashes.forEach(hash => cleanedFailed.add(hash));
          renderReportRows();
          if (transferPreview) runTransferPreview();
        }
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
      const ok = typeof quiConfirm === 'function'
        ? await quiConfirm({
            title: '移除已迁移的旧任务',
            message: `确认从源 qBittorrent 移除这 ${hashes.length} 个已迁移并暂停的旧任务吗？`,
            note: '仅移除下载器任务记录，绝不删除硬盘上的物理文件。',
            confirmText: '确认移除',
            danger: true,
          })
        : window.confirm(`确认从源 qBittorrent 移除这 ${hashes.length} 个已迁移并暂停的旧任务吗？（仅移除任务，绝不删除硬盘文件）`);
      if (!ok) return;
      btn.disabled = true;
      try {
        const started = reportStart;
        const res = await api('transfer/cleanup-source', {
          source_id: btn.dataset.sourceId || 'qb',
          hashes,
        });
        _toast(`已从 qBittorrent 移除 ${res.removed || 0} 个旧任务（硬盘文件已保留）`);
        if (started === reportStart) {
          hashes.forEach(hash => cleanedSource.add(hash));
          renderReportRows();
          if (transferPreview) runTransferPreview();
        }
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
