'use strict';

let clientData = null;
let clientActiveId = 'all';
let clientStatusSet = new Set();
let clientTrackerSet = new Set();
let clientTagSet = new Set();
let clientDirSet = new Set();
let clientSearchQuery = '';
let clientTrackerQuery = '';
let clientTagQuery = '';
let clientPage = 1;
let clientLimit = 100;
let clientSortField = 'added_on';
let clientSortDir = 'desc';
let clientRequestSeq = 0;
let clientSelected = new Set();
let clientFocusedHash = '';
let clientFocusedRow = null;
let clientDetailTab = 'general';
let clientDetailCache = new Map();
let clientDetailLoading = false;
let clientTable = null;
const CLIENT_COLS_KEY = 'seedharbor.client.cols.v2';
let clientTableReady = false;
let clientTableBuilt = false;
let pendingClientRows = null;
let clientLoading = false;
let clientSearchTimer = null;
let clientAutoTimer = null;
let clientAutoEnabled = true;
let clientCtxRow = null;
let _trackerSiteIndex = null;
let _trackerSiteSource = null;

function getTrackerSiteIndex() {
  const src = typeof data !== 'undefined' ? data : null;
  if (_trackerSiteIndex && _trackerSiteSource === src) return _trackerSiteIndex;
  const map = new Map();
  const addSite = s => {
    if (!s) return;
    const entry = { name: s.name || '', icon: s.icon || '' };
    const hosts = [...(s.hosts || []), ...(s.domains || []), ...(s.tracker_hosts || [])];
    for (const h of hosts) {
      const k = String(h || '').toLowerCase().trim();
      if (!k) continue;
      if (!map.has(k) || (!map.get(k).icon && entry.icon)) map.set(k, entry);
      const parts = k.split('.');
      if (parts.length >= 2) {
        const root = parts.slice(-2).join('.');
        if (!map.has(root) || (!map.get(root).icon && entry.icon)) map.set(root, entry);
      }
    }
  };
  for (const s of (src?.sites || [])) addSite(s);
  for (const s of (src?.site_catalog?.definitions || [])) addSite(s);
  _trackerSiteIndex = map;
  _trackerSiteSource = src;
  return map;
}

function trackerSiteInfo(host) {
  const k = String(host || '').toLowerCase().trim();
  if (!k) return null;
  const idx = getTrackerSiteIndex();
  if (idx.has(k)) return idx.get(k);
  const parts = k.split('.');
  if (parts.length >= 2) {
    const root = parts.slice(-2).join('.');
    if (idx.has(root)) return idx.get(root);
  }
  return null;
}

function trackerIconHtml(host) {
  const info = trackerSiteInfo(host);
  if (info?.icon) {
    return `<img class="qui-trk-icon" src="${esc(info.icon)}" alt="" loading="lazy">`;
  }
  const ch = String(info?.name || host || '?').replace(/^tracker\./i, '').slice(0, 1).toUpperCase();
  return `<span class="qui-trk-mono">${esc(ch)}</span>`;
}

function trackerDisplayLabel(host) {
  const info = trackerSiteInfo(host);
  return info?.name || host || '—';
}

function formatSpeed(bps) {
  const n = Number(bps || 0);
  if (n <= 0) return '0 B/s';
  if (n < 1024) return `${n} B/s`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KiB/s`;
  if (n < 1073741824) return `${(n / 1048576).toFixed(2)} MiB/s`;
  return `${(n / 1073741824).toFixed(2)} GiB/s`;
}

function ratioClass(r) {
  const v = Number(r || 0);
  if (v < 0.5) return 'ratio-bad';
  if (v < 1.0) return 'ratio-almost';
  if (v >= 5.0) return 'ratio-best';
  return 'ratio-good';
}

function clientStateLabel(row) {
  if (row.error_code === 3) return { text: '本地错误', cls: 'err' };
  if (row.error_code === 1 || row.error_code === 2) return { text: 'Tracker 提示', cls: 'warn' };
  if (row.bucket === 'downloading') return { text: row.dlspeed > 0 ? '下载中' : '等待下载', cls: 'dl' };
  if (row.bucket === 'checking') return { text: '校验中', cls: 'warn' };
  if (row.bucket === 'paused') return { text: '已暂停', cls: 'muted' };
  if (row.upspeed > 0) return { text: '上传中', cls: 'ok' };
  return { text: '做种中', cls: 'ok' };
}

function syncSidebarInstanceActive() {
  const onClient = typeof page !== 'undefined' && page === 'client';
  $$('#sidebar-instances [data-instance-open]').forEach(btn => {
    btn.classList.toggle('active', onClient && btn.dataset.instanceOpen === clientActiveId);
  });
  if (!onClient) stopClientAutoRefresh();
}

function stopClientAutoRefresh() {
  if (clientAutoTimer) {
    clearInterval(clientAutoTimer);
    clientAutoTimer = null;
  }
}

function syncAutoRefreshBtn() {
  const btn = $('#client-auto-refresh');
  if (!btn) return;
  btn.setAttribute('aria-pressed', String(clientAutoEnabled));
  btn.classList.toggle('active-toggle', clientAutoEnabled);
  const sp = btn.querySelector('span');
  if (sp) sp.textContent = clientAutoEnabled ? '3s' : '关';
  else btn.textContent = clientAutoEnabled ? '3s' : '关';
}

function ensureClientAutoRefresh() {
  stopClientAutoRefresh();
  if (!clientAutoEnabled) return;
  clientAutoTimer = setInterval(() => {
    if (typeof page !== 'undefined' && page === 'client' && !document.hidden) {
      refreshClientTorrents(false, true, false);
    }
  }, 3000);
}

function toggleClientAutoRefresh() {
  clientAutoEnabled = !clientAutoEnabled;
  syncAutoRefreshBtn();
  ensureClientAutoRefresh();
}

function openClientManager(clientId = 'all') {
  const nextId = String(clientId || 'all');
  const alreadyOnClient = typeof page !== 'undefined' && page === 'client';
  clientActiveId = nextId;
  clientPage = 1;
  clientSelected.clear();
  clientFocusedHash = '';
  clientFocusedRow = null;
  closeClientDetails();
  if (typeof showPage === 'function') showPage('client');
  if (alreadyOnClient) {
    syncSidebarInstanceActive();
    renderClientTabs();
    refreshClientTorrents(false, true, false);
  }
}

function onEnterClientPage() {
  syncSidebarInstanceActive();
  syncAutoRefreshBtn();
  ensureClientAutoRefresh();
  renderClientTabs();
  if (clientData) renderClientView();
  refreshClientTorrents(false, Boolean(clientData), false);
}

function buildClientQuery(force = false) {
  const qs = new URLSearchParams();
  qs.set('client_id', clientActiveId || 'all');
  if (clientStatusSet.size) qs.set('status', [...clientStatusSet].join(','));
  if (clientTrackerSet.size) qs.set('tracker', [...clientTrackerSet].join(','));
  if (clientTagSet.size) qs.set('tag', [...clientTagSet].join(','));
  if (clientDirSet.size) qs.set('dir', [...clientDirSet].join(','));
  if (clientSearchQuery.trim()) qs.set('q', clientSearchQuery.trim());
  qs.set('sort', clientSortField || 'added_on');
  qs.set('order', clientSortDir || 'desc');
  qs.set('page', String(clientPage || 1));
  qs.set('limit', String(clientLimit || 100));
  if (force) qs.set('force', '1');
  return 'client/torrents?' + qs.toString();
}

async function refreshClientTorrents(showToast = false, silent = false, force = false) {
  const seq = ++clientRequestSeq;
  clientLoading = true;
  const btn = $('#client-refresh-btn');
  if (btn && !silent) { btn.disabled = true; btn.classList.add('is-spinning'); }
  try {
    const res = await api(buildClientQuery(force));
    if (seq !== clientRequestSeq) return;
    clientData = res;
    clientPage = Number(res.page || 1);
    if (res.errors?.length && !silent) {
      toast('部分下载器读取失败：' + res.errors.join('；'));
    } else if (showToast) {
      toast(`已同步 ${number(res.summary?.total || 0)} 个实时任务`);
    }
    renderClientTabs();
    renderClientView();
    if (clientFocusedHash) {
      const updated = (res.torrents || []).find(t => t.hash === clientFocusedHash) || clientFocusedRow;
      if (updated) {
        clientFocusedRow = updated;
        renderClientDetails(updated);
      }
    }
  } catch (err) {
    if (seq === clientRequestSeq && !silent) toast('读取下载器任务失败：' + (err.message || err));
  } finally {
    if (seq === clientRequestSeq) {
      clientLoading = false;
      if (btn) { btn.disabled = false; btn.classList.remove('is-spinning'); }
    }
  }
}

function currentClientRows() {
  return clientData?.torrents || [];
}

function hasActiveClientFilters() {
  return Boolean(clientStatusSet.size || clientTrackerSet.size || clientTagSet.size || clientDirSet.size || clientSearchQuery.trim());
}

function filteredClientRows() {
  return clientData?.torrents || [];
}

function renderClientTabs() {
  const wrap = $('#client-instance-tabs');
  if (!wrap) return;
  const clients = clientData?.clients || [];
  const totalAll = clients.reduce((acc, c) => acc + (c.online ? Number(c.count || 0) : 0), 0);
  const tabs = [{ id: 'all', label: '全部', count: clients.length ? totalAll : '' }];
  for (const c of clients) {
    tabs.push({ id: c.id, label: c.name, count: c.online ? c.count : '离线' });
  }
  wrap.innerHTML = tabs.map(t => {
    const active = clientActiveId === t.id ? ' active' : '';
    const cnt = t.count !== '' ? ` <b class="client-tab-count">${esc(typeof t.count === 'number' ? number(t.count) : t.count)}</b>` : '';
    return `<button type="button" class="${active.trim()}" data-client-tab="${esc(t.id)}">${esc(t.label)}${cnt}</button>`;
  }).join('');
  syncSidebarInstanceActive();
}

function renderFilterSidebar() {
  const facets = clientData?.facets || {};
  const stCounts = facets.status || {};
  const trackers = facets.trackers || [];
  const tags = facets.tags || [];
  const dirs = facets.dirs || [];
  const untagged = Number(facets.untagged || 0);

  const clearBtn = $('#client-clear-filters');
  if (clearBtn) clearBtn.classList.toggle('hidden', !hasActiveClientFilters());

  const statusHost = $('#client-fs-status');
  if (statusHost) {
    const defs = [
      { id: 'all', label: '全部任务', count: stCounts.all || 0, dot: 'all' },
      { id: 'downloading', label: '下载中', count: stCounts.downloading || 0, dot: 'dl' },
      { id: 'seeding', label: '做种中', count: stCounts.seeding || 0, dot: 'ok' },
      { id: 'active', label: '正在传输', count: stCounts.active || 0, dot: 'active' },
      { id: 'paused', label: '已暂停', count: stCounts.paused || 0, dot: 'muted' },
      { id: 'checking', label: '校验中', count: stCounts.checking || 0, dot: 'warn' },
      { id: 'local_error', label: '本地错误', count: stCounts.local_error || 0, dot: 'err' },
      { id: 'dead', label: '站方死种', count: stCounts.dead || 0, dot: 'err' },
      { id: 'error', label: '全部异常 / 提示', count: stCounts.error || 0, dot: 'warn' },
    ];
    statusHost.innerHTML = defs.map(d => {
      const isActive = d.id === 'all' ? clientStatusSet.size === 0 : clientStatusSet.has(d.id);
      return `<button type="button" class="qui-fs-item${isActive ? ' active' : ''}" data-fs-status="${d.id}"><i class="qui-fs-dot ${d.dot}"></i><span class="qui-fs-label">${d.label}</span><b>${number(d.count)}</b></button>`;
    }).join('');
  }

  const trkHost = $('#client-fs-trackers');
  const trkTotal = $('#client-fs-tracker-total');
  const mergedMap = new Map();
  for (const [k, cnt] of trackers) {
    const label = k === '未知站点' ? k : trackerDisplayLabel(k);
    const key = label.toLowerCase();
    let entry = mergedMap.get(key);
    if (!entry) {
      entry = { label, hosts: [], count: 0, sampleHost: k };
      mergedMap.set(key, entry);
    }
    entry.hosts.push(k);
    entry.count += Number(cnt || 0);
  }
  const mergedList = [...mergedMap.values()].sort((a, b) => b.count - a.count || a.label.localeCompare(b.label, 'zh-CN'));
  if (trkTotal) trkTotal.textContent = mergedList.length ? `(${mergedList.length})` : '';
  if (trkHost) {
    const q = clientTrackerQuery.trim().toLowerCase();
    const list = q
      ? mergedList.filter(item => item.label.toLowerCase().includes(q) || item.hosts.some(h => h.toLowerCase().includes(q)))
      : mergedList;
    trkHost.innerHTML = list.slice(0, 80).map(item => {
      const ico = item.sampleHost === '未知站点' ? '<span class="qui-trk-mono">?</span>' : trackerIconHtml(item.sampleHost);
      const active = item.hosts.some(h => clientTrackerSet.has(h));
      const hostHint = item.hosts.join(', ');
      return `<button type="button" class="qui-fs-item${active ? ' active' : ''}" data-fs-trackers="${esc(item.hosts.join(','))}" title="${esc(item.label)} (${esc(hostHint)})">${ico}<span class="qui-fs-label">${esc(item.label)}</span><b>${number(item.count)}</b></button>`;
    }).join('') || '<div class="qui-fs-empty">无匹配站点</div>';
  }

  const tagHost = $('#client-fs-tags');
  const tagTotal = $('#client-fs-tag-total');
  if (tagTotal) tagTotal.textContent = tags.length ? `(${tags.length})` : '';
  if (tagHost) {
    const q = clientTagQuery.trim().toLowerCase();
    const list = q ? tags.filter(([k]) => k.toLowerCase().includes(q)) : tags;
    const untaggedHtml = (!q && untagged > 0)
      ? `<button type="button" class="qui-fs-item${clientTagSet.has('__untagged__') ? ' active' : ''}" data-fs-tag="__untagged__"><span class="qui-fs-label">无标签</span><b>${number(untagged)}</b></button>`
      : '';
    tagHost.innerHTML = untaggedHtml + list.slice(0, 80).map(([k, cnt]) =>
      `<button type="button" class="qui-fs-item${clientTagSet.has(k) ? ' active' : ''}" data-fs-tag="${esc(k)}" title="${esc(k)}"><span class="qui-fs-label">${esc(k)}</span><b>${number(cnt)}</b></button>`
    ).join('') || '<div class="qui-fs-empty">无标签</div>';
  }

  const dirHost = $('#client-fs-dirs');
  const dirTotal = $('#client-fs-dir-total');
  if (dirTotal) dirTotal.textContent = dirs.length ? `(${dirs.length})` : '';
  if (dirHost) {
    dirHost.innerHTML = dirs.slice(0, 60).map(([k, cnt]) =>
      `<button type="button" class="qui-fs-item${clientDirSet.has(k) ? ' active' : ''}" data-fs-dir="${esc(k)}" title="${esc(k)}"><span class="qui-fs-label">${esc(k)}</span><b>${number(cnt)}</b></button>`
    ).join('') || '<div class="qui-fs-empty">无目录</div>';
  }
}

function renderStatusBar() {
  const s = clientData?.summary || {};
  const filteredTotal = Number(clientData?.filtered_total ?? s.total ?? 0);
  const baseTotal = Number(s.total ?? 0);
  const size = Number(clientData?.filtered_size ?? s.size ?? 0);
  const dl = Number(clientData?.filtered_dl ?? s.dlspeed ?? 0);
  const up = Number(clientData?.filtered_up ?? s.upspeed ?? 0);
  const totalPages = Math.max(1, Number(clientData?.total_pages || 1));
  const curPage = Math.max(1, Math.min(Number(clientData?.page || clientPage || 1), totalPages));

  const cEl = $('#client-filtered-count');
  const sEl = $('#client-total-size');
  const scEl = $('#client-status-counts');
  const dlEl = $('#client-speed-dl');
  const upEl = $('#client-speed-up');
  if (cEl) cEl.textContent = `${number(filteredTotal)} / ${number(baseTotal)}`;
  if (sEl) sEl.textContent = bytes(size);
  if (scEl) scEl.textContent = `做种 ${number(s.seeding || 0)} · 下载 ${number(s.downloading || 0)} · 暂停 ${number(s.paused || 0)} · 异常 ${number(s.error || 0)}`;
  if (dlEl) dlEl.textContent = `↓ ${formatSpeed(dl)}`;
  if (upEl) upEl.textContent = `↑ ${formatSpeed(up)}`;

  const pInfo = $('#client-page-info');
  const pPrev = $('#client-page-prev');
  const pNext = $('#client-page-next');
  if (pInfo) pInfo.textContent = `${curPage} / ${totalPages}`;
  if (pPrev) pPrev.disabled = curPage <= 1;
  if (pNext) pNext.disabled = curPage >= totalPages;

  const altBtn = $('#client-alt-speed');
  if (altBtn && clientData?.clients) {
    const scope = clientActiveId === 'all'
      ? clientData.clients.filter(c => c.online)
      : clientData.clients.filter(c => c.id === clientActiveId && c.online);
    const anyAlt = scope.some(c => c.alt_speed);
    altBtn.setAttribute('aria-pressed', String(anyAlt));
    altBtn.classList.toggle('active', anyAlt);
    const useEl = altBtn.querySelector('use');
    if (useEl) useEl.setAttribute('href', `/static/icons.svg#${anyAlt ? 'turtle' : 'rabbit'}`);
    const sp = altBtn.querySelector('span');
    if (sp) sp.textContent = anyAlt ? '限速' : '全速';
    else altBtn.textContent = anyAlt ? '限速' : '全速';
  }
}

function syncHeaderSelectAllCheckbox() {
  const hdrBox = $('#client-header-check');
  if (!hdrBox) return;
  const rows = clientData?.torrents || [];
  if (!rows.length) {
    hdrBox.checked = false;
    hdrBox.indeterminate = false;
    return;
  }
  let hits = 0;
  for (const r of rows) {
    if (clientSelected.has(r.hash)) hits++;
  }
  hdrBox.checked = hits === rows.length;
  hdrBox.indeterminate = hits > 0 && hits < rows.length;
}

function renderClientActionBar() {
  const bar = $('#client-action-bar');
  const label = $('#client-selected-count');
  const clearBtn = $('#client-clear-sel');
  if (!bar || !label) return;
  const n = clientSelected.size;
  const wasHidden = bar.classList.contains('hidden');
  bar.classList.toggle('hidden', n === 0);
  label.textContent = `已选 ${number(n)} 项`;
  if (clearBtn) clearBtn.classList.toggle('hidden', n === 0);
  bar.querySelectorAll('[data-client-action], #client-batch-tags, #client-batch-move').forEach(btn => {
    btn.disabled = n === 0;
  });
  syncHeaderSelectAllCheckbox();
  if (wasHidden !== (n === 0) && clientTableReady && clientTableBuilt && clientTable) {
    setTimeout(() => clientTable.redraw(true), 30);
  }
}

function findCrossSeedSiblings(r) {
  const cached = clientDetailCache.get(r.hash);
  if (cached && Array.isArray(cached.siblings)) return cached.siblings;
  const all = clientData?.torrents || [];
  return all.filter(other => other.hash !== r.hash && other.size > 0 && other.size === r.size && other.name === r.name);
}

async function loadClientDetailAsync(r) {
  if (!r) return;
  const key = r.hash;
  if (clientDetailCache.has(key)) return;
  clientDetailLoading = true;
  renderClientDetailsBody(r);
  try {
    const res = await api(`client/torrent-detail?client_id=${encodeURIComponent(r.client_id)}&hash=${encodeURIComponent(r.hash)}`);
    clientDetailCache.set(key, res);
  } catch (err) {
    clientDetailCache.set(key, { error: err.message || String(err), files: [], trackers: [], peers: [] });
  } finally {
    clientDetailLoading = false;
    if (clientFocusedHash === key) {
      const latest = (clientData?.torrents || []).find(t => t.hash === key) || r;
      renderClientDetailsBody(latest);
    }
  }
}

function renderClientDetails(r) {
  const panel = $('#client-details-panel');
  const badge = $('#client-detail-badge');
  const title = $('#client-detail-name');
  if (!panel || !r) return;
  clientFocusedHash = r.hash;
  panel.classList.remove('hidden');
  if (badge) {
    badge.textContent = r.downloader;
    badge.className = `client-dl-badge ${r.downloader === 'qB' ? 'qb' : 'tr'}`;
  }
  if (title) {
    title.textContent = r.name;
    title.title = r.name;
  }
  renderClientDetailsBody(r);
  if (clientDetailTab === 'files' || clientDetailTab === 'peers') {
    loadClientDetailAsync(r);
  }
  if (clientTableReady && clientTable) setTimeout(() => clientTable.redraw(true), 40);
}

function renderClientDetailsBody(r) {
  const body = $('#client-detail-body');
  if (!body || !r) return;
  const siblings = findCrossSeedSiblings(r);
  $$('#client-detail-tabs [data-detail-tab]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.detailTab === clientDetailTab);
    if (btn.dataset.detailTab === 'crossseed') {
      btn.textContent = siblings.length ? `辅种 (${siblings.length})` : '辅种';
    }
  });
  const st = clientStateLabel(r);
  const pct = Math.max(0, Math.min(100, Number(r.progress || 0) * 100));
  const addedStr = r.added_on ? new Date(r.added_on * 1000).toLocaleString('zh-CN') : '—';
  const tagsHtml = (r.tags || []).length
    ? (r.tags || []).map(t => `<span class="client-tag">${esc(t)}</span>`).join('')
    : '<span class="muted">无标签</span>';

  if (clientDetailTab === 'files') {
    const det = clientDetailCache.get(r.hash);
    if (!det && clientDetailLoading) {
      body.innerHTML = '<div class="qui-detail-loading">正在读取种子文件清单…</div>';
      return;
    }
    if (!det) {
      loadClientDetailAsync(r);
      return;
    }
    if (det.error) {
      body.innerHTML = `<div class="qui-detail-alert err">读取文件清单失败：${esc(det.error)}</div>`;
      return;
    }
    const files = det.files || [];
    if (!files.length) {
      body.innerHTML = '<div class="qui-detail-loading">暂无文件记录</div>';
      return;
    }
    const rowsHtml = files.map(f => {
      const fp = Math.max(0, Math.min(100, Number(f.progress || 0) * 100));
      return `<tr><td class="mono" title="${esc(f.name)}">${esc(f.name)}</td><td class="num">${bytes(f.size)}</td><td class="num">${fp >= 99.95 ? '100%' : fp.toFixed(1) + '%'}</td></tr>`;
    }).join('');
    body.innerHTML = `<div class="qui-detail-table-wrap"><table class="qui-detail-table"><thead><tr><th>文件路径（共 ${number(det.file_total || files.length)} 个）</th><th class="num">大小</th><th class="num">进度</th></tr></thead><tbody>${rowsHtml}</tbody></table></div>`;
    return;
  }

  if (clientDetailTab === 'peers') {
    const det = clientDetailCache.get(r.hash);
    if (!det && clientDetailLoading) {
      body.innerHTML = '<div class="qui-detail-loading">正在读取节点与 Tracker 状态…</div>';
      return;
    }
    if (!det) {
      loadClientDetailAsync(r);
      return;
    }
    if (det.error) {
      body.innerHTML = `<div class="qui-detail-alert err">读取节点失败：${esc(det.error)}</div>`;
      return;
    }
    const trks = det.trackers || [];
    const peers = det.peers || [];
    const trkRows = trks.map(t => `<tr><td>${esc(t.host)}</td><td class="num">${t.seeds ?? '—'} / ${t.peers ?? '—'}</td><td>${esc(t.message || '正常')}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">无 Tracker 记录</td></tr>';
    const peerRows = peers.map(p => {
      const pp = Math.max(0, Math.min(100, Number(p.progress || 0) * 100));
      return `<tr><td class="mono">${esc(p.address)}${p.port ? ':' + p.port : ''}</td><td>${esc(p.client || '—')}</td><td class="num">${pp.toFixed(0)}%</td><td class="num">${p.dl_speed ? '↓ ' + formatSpeed(p.dl_speed) : '—'}</td><td class="num">${p.up_speed ? '↑ ' + formatSpeed(p.up_speed) : '—'}</td></tr>`;
    }).join('') || '<tr><td colspan="5" class="muted">当前无活跃连接节点</td></tr>';
    body.innerHTML = `
      <div class="qui-peers-split">
        <div class="qui-detail-table-wrap"><table class="qui-detail-table"><thead><tr><th>Tracker (${trks.length})</th><th class="num">做种/下载</th><th>回报消息</th></tr></thead><tbody>${trkRows}</tbody></table></div>
        <div class="qui-detail-table-wrap"><table class="qui-detail-table"><thead><tr><th>节点 (${det.peer_total || peers.length})</th><th>客户端</th><th class="num">进度</th><th class="num">下载</th><th class="num">上传</th></tr></thead><tbody>${peerRows}</tbody></table></div>
      </div>
    `;
    return;
  }

  if (clientDetailTab === 'crossseed') {
    if (!siblings.length) {
      body.innerHTML = '<div class="qui-detail-loading">未在当前下载器中发现同资源辅种任务（单站做种）。</div>';
      return;
    }
    const sibRows = siblings.map(s => {
      const sst = clientStateLabel(s);
      return `<tr class="qui-clickable-row" data-jump-hash="${esc(s.hash)}"><td><span class="client-dl-badge ${s.downloader === 'qB' ? 'qb' : 'tr'}">${esc(s.downloader)}</span></td><td><span class="qui-trk-cell">${trackerIconHtml(s.tracker)}<span>${esc(trackerDisplayLabel(s.tracker))}</span></span></td><td><span class="client-state-pill ${sst.cls}">${esc(sst.text)}</span></td><td class="num ${ratioClass(s.ratio)}">${Number(s.ratio || 0).toFixed(2)}×</td><td class="num">${bytes(s.uploaded)}</td><td class="mono" title="${esc(s.save_path)}">${esc(s.save_path || '—')}</td></tr>`;
    }).join('');
    body.innerHTML = `<div class="qui-detail-table-wrap"><table class="qui-detail-table"><thead><tr><th>端</th><th>辅种站点</th><th>状态</th><th class="num">分享率</th><th class="num">已上传</th><th>保存目录</th></tr></thead><tbody>${sibRows}</tbody></table></div>`;
    return;
  }

  if (clientDetailTab === 'tags') {
    body.innerHTML = `
      <div class="qui-bottom-path-row">
        <div><span class="qui-detail-label">保存路径</span><code class="qui-detail-code">${esc(r.save_path || '—')}</code></div>
        <button type="button" class="button small" data-detail-copy="path">复制路径</button>
      </div>
      <div class="qui-bottom-path-row">
        <div><span class="qui-detail-label">标签${r.category ? ` · 分类：${esc(r.category)}` : ''}</span><div class="qui-detail-tags">${tagsHtml}</div></div>
      </div>
    `;
    return;
  }

  const errInline = r.error_string
    ? `<div class="qui-detail-alert ${r.error_code === 3 ? 'err' : 'warn'}"><strong>${r.error_code === 3 ? '本地错误' : 'Tracker 提示'}：</strong>${esc(r.error_string)}</div>`
    : '';
  const media = parsePtMediaInfo(r.name);
  const specs = [media.year, media.seasonEp, media.res, media.src, media.codec, media.hdr, media.grp ? '@' + media.grp : ''].filter(Boolean);
  body.innerHTML = `
    ${errInline}
    <div class="qui-gen-hero">
      <div class="qui-gen-kpi">
        <span>状态</span>
        <strong><span class="client-state-pill ${st.cls}">${esc(st.text)}</span> <em>${pct >= 99.95 ? '100%' : pct.toFixed(1) + '%'}</em></strong>
      </div>
      <div class="qui-gen-kpi">
        <span>体积</span>
        <strong>${bytes(r.size)}</strong>
      </div>
      <div class="qui-gen-kpi">
        <span>分享率 / 已上传</span>
        <strong><em class="${ratioClass(r.ratio)}">${Number(r.ratio || 0).toFixed(2)}×</em> <small>${bytes(r.uploaded)}</small></strong>
      </div>
      <div class="qui-gen-kpi">
        <span>实时速率</span>
        <strong><span class="client-speed up">↑ ${formatSpeed(r.upspeed)}</span> <span class="client-speed dl">↓ ${formatSpeed(r.dlspeed)}</span></strong>
      </div>
      <div class="qui-gen-kpi">
        <span>主站点</span>
        <strong><span class="qui-trk-cell">${trackerIconHtml(r.tracker)}<span>${esc(trackerDisplayLabel(r.tracker))}</span></span></strong>
      </div>
    </div>
    <div class="qui-gen-kv">
      <div class="qui-gen-row span-2">
        <span class="qui-gen-k">影视</span>
        <div class="qui-gen-v qui-gen-media-inline">
          <strong class="qui-gen-media-title">${esc(media.title)}</strong>
          ${specs.map(x => `<span class="client-tag">${esc(x)}</span>`).join('')}
          <span class="qui-media-links">
            <a href="${media.douban}" target="_blank" rel="noopener noreferrer">豆瓣 ↗</a>
            <a href="${media.tmdb}" target="_blank" rel="noopener noreferrer">TMDB ↗</a>
            <a href="${media.imdb}" target="_blank" rel="noopener noreferrer">IMDb ↗</a>
          </span>
        </div>
      </div>
      <div class="qui-gen-row span-2">
        <span class="qui-gen-k">保存路径</span>
        <div class="qui-gen-v qui-gen-path-v">
          <code class="mono" title="${esc(r.save_path || '')}">${esc(r.save_path || '—')}</code>
          <button type="button" class="text-button qui-ico-btn" data-detail-copy="path" title="复制保存路径"><svg class="ui-icon" aria-hidden="true"><use href="/static/icons.svg#copy"></use></svg><span>复制</span></button>
        </div>
      </div>
      <div class="qui-gen-row">
        <span class="qui-gen-k">标签</span>
        <div class="qui-gen-v"><div class="qui-detail-tags">${tagsHtml}</div></div>
      </div>
      <div class="qui-gen-row">
        <span class="qui-gen-k">添加时间</span>
        <div class="qui-gen-v mono">${esc(addedStr)}</div>
      </div>
    </div>
  `;
}

function parsePtMediaInfo(rawName) {
  const name = String(rawName || '').trim();
  const year = (name.match(/\b(19\d{2}|20[0-3]\d)\b/) || [])[1] || '';
  const seasonEp = (name.match(/\b(S\d{1,2}(?:E\d{1,3}(?:-E?\d{1,3})?)?)\b/i) || [])[1] || '';
  const res = (name.match(/\b(2160p|4K|1080p|1080i|720p)\b/i) || [])[1] || '';
  const src = (name.match(/\b(REMUX|UHD\.?Blu-?Ray|Blu-?Ray|WEB-DL|WEBRip|HDTV|DVDRip)\b/i) || [])[1] || '';
  const codec = (name.match(/\b(HEVC|H\.?265|x265|AVC|H\.?264|x264|AV1)\b/i) || [])[1] || '';
  const hdr = (name.match(/\b(DoVi|DV|Dolby\.?Vision|HDR10\+?|HDR)\b/i) || [])[1] || '';
  const grp = (name.match(/[-@]([A-Za-z0-9_]+)(?:\.[a-z0-9]{2,4})?$/) || [])[1] || '';
  let title = name
    .replace(/^\[([^\]]+)\]/, '$1 ')
    .replace(/\b(19\d{2}|20[0-3]\d|S\d{1,2}E?\d*|2160p|1080p|720p|WEB-DL|Blu-?Ray|REMUX|HEVC|H\.?265|H\.?264|x265|x264).*$/i, '')
    .replace(/[._]+/g, ' ')
    .trim();
  if (!title) title = name.slice(0, 40);
  const q = encodeURIComponent(title + (year ? ' ' + year : ''));
  return {
    title, year, seasonEp: seasonEp.toUpperCase(), res: res.toUpperCase(), src, codec, hdr, grp,
    douban: `https://search.douban.com/movie/subject_search?search_text=${q}`,
    tmdb: `https://www.themoviedb.org/search?query=${q}`,
    imdb: `https://www.imdb.com/find/?q=${q}`,
  };
}

let mediaHoverShowTimer = null;
let mediaHoverHideTimer = null;
let mediaHoverPinned = false;
let mediaHoverHash = '';
let mediaHoverReqSeq = 0;
const mediaPosterCache = new Map();

async function fetchMediaPoster(title, year) {
  const key = `${String(title || '').toLowerCase()}|${year || ''}`;
  if (mediaPosterCache.has(key)) return mediaPosterCache.get(key);
  try {
    const qs = new URLSearchParams({ q: title || '' });
    if (year) qs.set('year', year);
    const res = await api('media/poster?' + qs.toString());
    mediaPosterCache.set(key, res || { poster: '' });
    return res || { poster: '' };
  } catch {
    return { poster: '' };
  }
}

function ensurePosterZoomEl() {
  let z = $('#qui-poster-zoom');
  if (!z) {
    z = document.createElement('div');
    z.id = 'qui-poster-zoom';
    z.className = 'qui-poster-zoom hidden';
    document.body.appendChild(z);
  }
  return z;
}

function hidePosterZoom() {
  const z = $('#qui-poster-zoom');
  if (z) z.classList.add('hidden');
}

function safePosterSrc(src) {
  const s = String(src || '').trim();
  return /^data:image\/(jpeg|jpg|png|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(s) ? s : '';
}

function showPosterZoom(imgEl, cardEl) {
  const safeSrc = safePosterSrc(imgEl && imgEl.src);
  if (!safeSrc) return;
  const z = ensurePosterZoomEl();
  const zoomImg = document.createElement('img');
  zoomImg.src = safeSrc;
  zoomImg.alt = imgEl.alt || '';
  z.replaceChildren(zoomImg);
  z.classList.remove('hidden');
  const cr = cardEl.getBoundingClientRect();
  const zw = z.offsetWidth || 240;
  const zh = z.offsetHeight || 356;
  let left;
  if (cr.left - zw - 12 >= 12) {
    left = cr.left - zw - 10;
  } else if (cr.right + zw + 12 <= window.innerWidth) {
    left = cr.right + 10;
  } else {
    left = Math.max(12, Math.min(cr.left, window.innerWidth - zw - 12));
  }
  const top = Math.max(12, Math.min(cr.top + (cr.height - zh) / 2, window.innerHeight - zh - 12));
  z.style.left = `${Math.round(left)}px`;
  z.style.top = `${Math.round(top)}px`;
}

function ensureMediaHoverEl() {
  let el = $('#qui-media-hover');
  if (!el) {
    el = document.createElement('div');
    el.id = 'qui-media-hover';
    el.className = 'qui-media-hover hidden';
    el.setAttribute('role', 'tooltip');
    el.addEventListener('mouseenter', () => {
      mediaHoverPinned = true;
      clearTimeout(mediaHoverHideTimer);
    });
    el.addEventListener('mouseleave', () => {
      mediaHoverPinned = false;
      hidePosterZoom();
      scheduleHideMediaHover();
    });
    el.addEventListener('mouseover', e => {
      const img = e.target.closest('.qui-media-poster-wrap')?.querySelector('.qui-media-poster-img');
      if (img) showPosterZoom(img, el);
    });
    el.addEventListener('mouseout', e => {
      const wrap = e.target.closest('.qui-media-poster-wrap');
      if (wrap && (!e.relatedTarget || !wrap.contains(e.relatedTarget))) {
        hidePosterZoom();
      }
    });
    document.body.appendChild(el);
  }
  return el;
}

function hideMediaHover() {
  clearTimeout(mediaHoverShowTimer);
  clearTimeout(mediaHoverHideTimer);
  mediaHoverPinned = false;
  mediaHoverHash = '';
  mediaHoverReqSeq++;
  hidePosterZoom();
  const el = $('#qui-media-hover');
  if (el) el.classList.add('hidden');
}

function scheduleHideMediaHover() {
  clearTimeout(mediaHoverShowTimer);
  clearTimeout(mediaHoverHideTimer);
  mediaHoverHideTimer = setTimeout(() => {
    if (!mediaHoverPinned) {
      mediaHoverHash = '';
      mediaHoverReqSeq++;
      hidePosterZoom();
      const el = $('#qui-media-hover');
      if (el) el.classList.add('hidden');
    }
  }, 150);
}

function positionMediaHoverBeside(el, nameEl, fallbackY = 0) {
  const cellRect = nameEl.getBoundingClientRect();
  if (!cellRect.height && !fallbackY) return;
  const textSpan = nameEl.querySelector('span') || nameEl;
  const spanRect = textSpan.getBoundingClientRect();
  const w = el.offsetWidth || 440;
  const h = el.offsetHeight || 136;
  const anchorRight = Math.min(spanRect.right || cellRect.right, cellRect.right);
  const rightSpace = window.innerWidth - anchorRight - 14;
  let left;
  if (rightSpace >= w) {
    left = anchorRight + 10;
  } else if (cellRect.left - 14 >= w) {
    left = cellRect.left - w - 10;
  } else {
    left = Math.max(12, window.innerWidth - w - 12);
  }
  const baseTop = cellRect.height > 0 ? cellRect.top : fallbackY;
  const top = Math.max(12, Math.min(baseTop - 10, window.innerHeight - h - 12));
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

function scheduleShowMediaHover(nameEl, rowData, fallbackY = 0) {
  if (!nameEl || !rowData || !rowData.name) return;
  if (typeof window !== 'undefined' && window.matchMedia && !window.matchMedia('(hover: hover)').matches) return;
  clearTimeout(mediaHoverHideTimer);
  clearTimeout(mediaHoverShowTimer);
  const immediate = Boolean(mediaHoverHash && mediaHoverHash !== rowData.hash);
  mediaHoverShowTimer = setTimeout(() => {
    const ctx = $('#client-context-menu');
    if (ctx && !ctx.classList.contains('hidden')) return;
    if (!document.body.contains(nameEl)) return;
    const el = ensureMediaHoverEl();
    mediaHoverHash = rowData.hash;
    const m = parsePtMediaInfo(rowData.name);
    const specs = [m.year, m.seasonEp, m.res, m.src, m.codec, m.hdr, m.grp ? '@' + m.grp : ''].filter(Boolean);
    const cacheKey = `${String(m.title || '').toLowerCase()}|${m.year || ''}`;
    const cached = mediaPosterCache.get(cacheKey);
    const cachedSrc = safePosterSrc(cached?.poster);
    const posterHtml = cachedSrc
      ? `<img class="qui-media-poster-img" src="${esc(cachedSrc)}" alt="${esc(m.title)}">`
      : `<div class="qui-media-poster-fallback"><span>${esc(m.res || m.year || 'PT')}</span><small>${esc(m.title.slice(0, 6))}</small></div>`;
    el.innerHTML = `
      <div class="qui-media-poster-wrap">${posterHtml}</div>
      <div class="qui-media-hover-body">
        <div class="qui-media-hover-title">${esc(cached?.title || m.title)}</div>
        ${specs.length ? `<div class="qui-media-hover-badges">${specs.map(x => `<span class="client-tag">${esc(x)}</span>`).join('')}</div>` : ''}
        <div class="qui-media-hover-raw">${esc(rowData.name)}</div>
        <div class="qui-media-hover-foot">
          <span class="qui-media-hover-meta">${bytes(rowData.size)} · ${esc(trackerDisplayLabel(rowData.tracker || ''))}</span>
          <div class="qui-media-links">
            <a href="${m.douban}" target="_blank" rel="noopener noreferrer">豆瓣 ↗</a>
            <a href="${m.tmdb}" target="_blank" rel="noopener noreferrer">TMDB ↗</a>
            <a href="${m.imdb}" target="_blank" rel="noopener noreferrer">IMDb ↗</a>
          </div>
        </div>
      </div>
    `;
    el.classList.remove('hidden');
    positionMediaHoverBeside(el, nameEl, fallbackY);

    if (!cached) {
      const seq = ++mediaHoverReqSeq;
      fetchMediaPoster(m.title, m.year).then(res => {
        if (seq !== mediaHoverReqSeq || el.classList.contains('hidden') || mediaHoverHash !== rowData.hash) return;
        const safeSrc = safePosterSrc(res?.poster);
        if (safeSrc) {
          const wrap = el.querySelector('.qui-media-poster-wrap');
          if (wrap) {
            const img = document.createElement('img');
            img.className = 'qui-media-poster-img';
            img.src = safeSrc;
            img.alt = res.title || m.title || '';
            wrap.replaceChildren(img);
          }
          if (res.title) {
            const tEl = el.querySelector('.qui-media-hover-title');
            if (tEl && res.title !== m.title) tEl.textContent = `${res.title} · ${m.title}`;
          }
          if (document.body.contains(nameEl)) positionMediaHoverBeside(el, nameEl, fallbackY);
        }
      });
    }
  }, immediate ? 45 : 160);
}

function closeClientDetails() {
  clientFocusedHash = '';
  const panel = $('#client-details-panel');
  if (panel) panel.classList.add('hidden');
  if (clientTableReady && clientTable) setTimeout(() => clientTable.redraw(true), 40);
}

function hideContextMenu() {
  const menu = $('#client-context-menu');
  if (menu) menu.classList.add('hidden');
  clientCtxRow = null;
}

function showContextMenu(e, row) {
  e.preventDefault();
  hideMediaHover();
  const menu = $('#client-context-menu');
  if (!menu) return;
  clientCtxRow = row;
  if (!clientSelected.has(row.hash)) {
    clientSelected.clear();
    clientSelected.add(row.hash);
    renderClientActionBar();
    if (clientTableReady && clientTable) {
      clientTable.getRows('visible').forEach(r => {
        const h = r.getData()?.hash;
        const sel = clientSelected.has(h);
        r.getElement().classList.toggle('cross-selected-row', sel);
        const box = r.getElement().querySelector('input[type="checkbox"]');
        if (box) box.checked = sel;
      });
    }
  }
  menu.classList.remove('hidden');
  const mw = menu.offsetWidth || 200;
  const mh = menu.offsetHeight || 280;
  const x = Math.min(e.clientX, window.innerWidth - mw - 10);
  const y = Math.min(e.clientY, window.innerHeight - mh - 10);
  menu.style.left = `${Math.max(8, x)}px`;
  menu.style.top = `${Math.max(8, y)}px`;
}

function loadSavedClientCols() {
  try {
    const raw = localStorage.getItem(CLIENT_COLS_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function saveClientCols() {
  if (!clientTable) return;
  try {
    const cols = clientTable.getColumns().map(c => ({
      field: c.getField(),
      visible: c.isVisible(),
      width: c.getWidth(),
    }));
    localStorage.setItem(CLIENT_COLS_KEY, JSON.stringify(cols));
  } catch {}
}

function renderClientColMenu() {
  const host = $('#client-col-list');
  if (!host || !clientTable) return;
  const cols = clientTable.getColumns().filter(c => c.getField() && c.getField() !== 'hash');
  host.innerHTML =
    '<div class="qui-col-hint">表头可直接拖拽调顺序与列宽</div>' +
    cols.map(c => {
      const f = c.getField();
      const t = c.getDefinition().title || f;
      return `<label class="qui-col-item"><input type="checkbox" data-col-toggle="${esc(f)}"${c.isVisible() ? ' checked' : ''}><span>${esc(t)}</span></label>`;
    }).join('') +
    '<button type="button" id="client-col-reset" class="text-button">恢复默认列</button>';
}

function applySavedClientCols(baseCols) {
  const saved = loadSavedClientCols();
  if (!Array.isArray(saved) || !saved.length) return baseCols;
  const byField = new Map(baseCols.map(c => [c.field, { ...c }]));
  const ordered = [];
  const used = new Set();
  for (const sc of saved) {
    const col = byField.get(sc?.field);
    if (!col || used.has(col.field)) continue;
    used.add(col.field);
    if (col.field !== 'hash') {
      if (typeof sc.visible === 'boolean') col.visible = sc.visible;
      if (typeof sc.width === 'number' && sc.width >= 36 && sc.width <= 1200) col.width = Math.round(sc.width);
    }
    ordered.push(col);
  }
  for (const col of baseCols) {
    if (!used.has(col.field)) ordered.push({ ...col });
  }
  return ordered;
}

function ensureClientTable(initialRows = []) {
  if (clientTableReady && clientTable) return true;
  const host = $('#client-torrent-table');
  if (!host || typeof Tabulator === 'undefined') return false;
  clientTableBuilt = false;
  const baseColumns = [
      {
        title: '',
        field: 'hash',
        width: 34,
        hozAlign: 'center',
        headerHozAlign: 'center',
        headerSort: false,
        titleFormatter: () => {
          const box = document.createElement('input');
          box.type = 'checkbox';
          box.id = 'client-header-check';
          box.className = 'client-row-check';
          box.title = '全选 / 取消全选本页';
          box.setAttribute('aria-label', '全选本页任务');
          box.addEventListener('click', e => {
            e.stopPropagation();
            const rows = clientData?.torrents || [];
            if (box.checked) {
              for (const r of rows) clientSelected.add(r.hash);
            } else {
              for (const r of rows) clientSelected.delete(r.hash);
            }
            if (clientTableReady && clientTableBuilt && clientTable) {
              clientTable.getRows('visible').forEach(r => {
                const h = r.getData()?.hash;
                const sel = clientSelected.has(h);
                r.getElement().classList.toggle('cross-selected-row', sel);
                const cb = r.getElement().querySelector('input[type="checkbox"]');
                if (cb) cb.checked = sel;
              });
            }
            renderClientActionBar();
          });
          return box;
        },
        formatter: cell => {
          const h = cell.getValue();
          return `<input type="checkbox" class="client-row-check" data-hash="${esc(h)}"${clientSelected.has(h) ? ' checked' : ''} aria-label="选择任务">`;
        },
        cellClick: (e, cell) => {
          e.stopPropagation();
          const h = cell.getValue();
          if (clientSelected.has(h)) clientSelected.delete(h);
          else clientSelected.add(h);
          const box = cell.getElement().querySelector('input[type="checkbox"]');
          if (box) box.checked = clientSelected.has(h);
          cell.getRow().getElement().classList.toggle('cross-selected-row', clientSelected.has(h));
          renderClientActionBar();
        },
      },
      {
        title: '名称',
        field: 'name',
        width: 240,
        minWidth: 80,
        formatter: cell => {
          const r = cell.getRow().getData();
          const warnDot = r.error_code ? `<i class="qui-inline-err ${r.error_code === 3 ? 'err' : 'warn'}" title="${esc(r.error_string)}">●</i>` : '';
          return `<div class="qui-name-1line" data-hover-hash="${esc(r.hash)}">${warnDot}<span>${esc(r.name)}</span></div>`;
        },
      },
      {
        title: '端',
        field: 'downloader',
        width: 52,
        minWidth: 44,
        hozAlign: 'center',
        formatter: cell => {
          const v = cell.getValue();
          return `<span class="client-dl-badge ${v === 'qB' ? 'qb' : 'tr'}">${esc(v)}</span>`;
        },
      },
      {
        title: '大小',
        field: 'size',
        width: 82,
        minWidth: 64,
        hozAlign: 'right',
        formatter: cell => bytes(cell.getValue()),
      },
      {
        title: '进度',
        field: 'progress',
        width: 78,
        minWidth: 62,
        hozAlign: 'right',
        formatter: cell => {
          const pct = Math.max(0, Math.min(100, Number(cell.getValue() || 0) * 100));
          if (pct >= 99.95) return '<div class="client-prog-cell"><span>100%</span></div>';
          return `<div class="client-prog-cell"><span>${pct.toFixed(1)}%</span><progress class="client-prog-bar" max="100" value="${pct.toFixed(1)}"></progress></div>`;
        },
      },
      {
        title: '状态',
        field: 'bucket',
        width: 84,
        minWidth: 68,
        formatter: cell => {
          const st = clientStateLabel(cell.getRow().getData());
          return `<span class="client-state-pill ${st.cls}">${esc(st.text)}</span>`;
        },
      },
      {
        title: '做种',
        field: 'seeders',
        width: 78,
        minWidth: 56,
        hozAlign: 'right',
        formatter: cell => {
          const r = cell.getRow().getData();
          const conn = Number(r.seeders || 0);
          const tot = Number(r.seeders_total || 0);
          return tot > 0 ? `${number(conn)} <span class="muted">(${number(tot)})</span>` : (conn > 0 ? number(conn) : '<span class="muted">0</span>');
        },
      },
      {
        title: '下载用户',
        field: 'leechers',
        width: 82,
        minWidth: 56,
        hozAlign: 'right',
        formatter: cell => {
          const r = cell.getRow().getData();
          const conn = Number(r.leechers || 0);
          const tot = Number(r.leechers_total || 0);
          return tot > 0 ? `${number(conn)} <span class="muted">(${number(tot)})</span>` : (conn > 0 ? number(conn) : '<span class="muted">0</span>');
        },
      },
      {
        title: '下载',
        field: 'dlspeed',
        width: 82,
        hozAlign: 'right',
        formatter: cell => {
          const v = Number(cell.getValue() || 0);
          return v > 0 ? `<span class="client-speed dl">↓ ${formatSpeed(v)}</span>` : '<span class="muted">—</span>';
        },
      },
      {
        title: '上传',
        field: 'upspeed',
        width: 82,
        hozAlign: 'right',
        formatter: cell => {
          const v = Number(cell.getValue() || 0);
          return v > 0 ? `<span class="client-speed up">↑ ${formatSpeed(v)}</span>` : '<span class="muted">—</span>';
        },
      },
      {
        title: '分享率',
        field: 'ratio',
        width: 64,
        hozAlign: 'right',
        formatter: cell => {
          const v = Number(cell.getValue() || 0);
          return `<span class="${ratioClass(v)}">${v.toFixed(2)}</span>`;
        },
      },
      {
        title: '已上传',
        field: 'uploaded',
        width: 82,
        hozAlign: 'right',
        formatter: cell => bytes(cell.getValue()),
      },
      {
        title: '站点',
        field: 'tracker',
        width: 128,
        formatter: cell => {
          const h = cell.getValue() || '';
          if (!h) return '<span class="muted">—</span>';
          const lbl = trackerDisplayLabel(h);
          return `<span class="qui-trk-cell" title="${esc(lbl)} (${esc(h)})">${trackerIconHtml(h)}<span class="qui-cell-ellipsis">${esc(lbl)}</span></span>`;
        },
      },
      {
        title: '标签',
        field: 'tags',
        width: 120,
        headerSort: false,
        formatter: cell => {
          const arr = cell.getValue() || [];
          if (!arr.length) return '<span class="muted">—</span>';
          const first = `<span class="client-tag">${esc(arr[0])}</span>`;
          const extra = arr.length > 1 ? `<span class="client-tag">+${arr.length - 1}</span>` : '';
          return `<div class="qui-tags-1line" title="${esc(arr.join(', '))}">${first}${extra}</div>`;
        },
      },
      {
        title: '添加',
        field: 'added_on',
        width: 84,
        minWidth: 68,
        hozAlign: 'right',
        formatter: cell => {
          const ts = Number(cell.getValue() || 0);
          if (!ts) return '—';
          return new Date(ts * 1000).toLocaleDateString('zh-CN', { year: '2-digit', month: '2-digit', day: '2-digit' });
        },
      },
      {
        title: '已下载',
        field: 'downloaded',
        width: 84,
        minWidth: 64,
        visible: false,
        hozAlign: 'right',
        formatter: cell => bytes(cell.getValue() || 0),
      },
      {
        title: '剩余时间',
        field: 'eta',
        width: 84,
        minWidth: 64,
        visible: false,
        hozAlign: 'right',
        formatter: cell => {
          const s = Number(cell.getValue() ?? -1);
          if (s < 0 || s >= 8640000) return '<span class="muted">∞</span>';
          if (s < 60) return `${s}s`;
          if (s < 3600) return `${Math.floor(s / 60)}m`;
          if (s < 86400) return `${Math.floor(s / 3600)}h${Math.floor((s % 3600) / 60)}m`;
          return `${Math.floor(s / 86400)}d`;
        },
      },
      {
        title: '做种时长',
        field: 'seeding_time',
        width: 84,
        minWidth: 64,
        visible: false,
        hozAlign: 'right',
        formatter: cell => {
          const s = Number(cell.getValue() || 0);
          if (!s) return '<span class="muted">—</span>';
          const d = Math.floor(s / 86400);
          const h = Math.floor((s % 86400) / 3600);
          return d > 0 ? `${d}天${h ? h + '时' : ''}` : `${Math.max(1, h)}小时`;
        },
      },
      {
        title: '完成时间',
        field: 'completed_on',
        width: 88,
        minWidth: 68,
        visible: false,
        hozAlign: 'right',
        formatter: cell => {
          const ts = Number(cell.getValue() || 0);
          if (!ts || ts <= 0) return '<span class="muted">—</span>';
          return new Date(ts * 1000).toLocaleDateString('zh-CN', { year: '2-digit', month: '2-digit', day: '2-digit' });
        },
      },
      {
        title: '最后活动',
        field: 'last_activity',
        width: 88,
        minWidth: 68,
        visible: false,
        hozAlign: 'right',
        formatter: cell => {
          const ts = Number(cell.getValue() || 0);
          if (!ts || ts <= 0) return '<span class="muted">—</span>';
          return new Date(ts * 1000).toLocaleDateString('zh-CN', { year: '2-digit', month: '2-digit', day: '2-digit' });
        },
      },
      {
        title: '分类',
        field: 'category',
        width: 96,
        minWidth: 64,
        visible: false,
        formatter: cell => {
          const v = String(cell.getValue() || '');
          return v ? `<span class="qui-cell-ellipsis" title="${esc(v)}">${esc(v)}</span>` : '<span class="muted">—</span>';
        },
      },
      {
        title: '保存路径',
        field: 'save_path',
        width: 180,
        minWidth: 80,
        visible: false,
        formatter: cell => {
          const v = String(cell.getValue() || '');
          return v ? `<span class="qui-cell-ellipsis mono" title="${esc(v)}">${esc(v)}</span>` : '<span class="muted">—</span>';
        },
      },
  ];
  clientTable = new Tabulator(host, {
    data: initialRows,
    layout: 'fitData',
    height: '100%',
    index: 'hash',
    movableColumns: true,
    resizableColumnFit: false,
    columnDefaults: {
      headerSort: false,
    },
    placeholder: '暂无匹配的种子任务',
    columns: applySavedClientCols(baseColumns),
    rowFormatter: row => {
      const h = row.getData()?.hash;
      const el = row.getElement();
      el.classList.toggle('cross-selected-row', clientSelected.has(h));
      el.classList.toggle('qui-focused-row', clientFocusedHash === h);
    },
  });
  clientTable.on('rowClick', (e, row) => {
    if (e.target.closest('input,button,a')) return;
    const dataRow = row.getData();
    if (!dataRow) return;
    if (e.metaKey || e.ctrlKey) {
      const h = dataRow.hash;
      if (clientSelected.has(h)) clientSelected.delete(h);
      else clientSelected.add(h);
      const box = row.getElement().querySelector('input[type="checkbox"]');
      if (box) box.checked = clientSelected.has(h);
      row.getElement().classList.toggle('cross-selected-row', clientSelected.has(h));
      renderClientActionBar();
      return;
    }
    // Single click opens bottom qui Details Panel!
    clientFocusedRow = dataRow;
    renderClientDetails(dataRow);
    clientTable.getRows('visible').forEach(r => {
      r.getElement().classList.toggle('qui-focused-row', r.getData()?.hash === dataRow.hash);
    });
  });
  clientTable.on('headerClick', (e, col) => {
    if (e?.target?.closest?.('.tabulator-col-resize-handle')) return;
    const f = col.getField();
    if (!f || f === 'hash' || f === 'tags') return;
    if (clientSortField === f) {
      clientSortDir = clientSortDir === 'desc' ? 'asc' : 'desc';
    } else {
      clientSortField = f;
      clientSortDir = (f === 'name' || f === 'tracker' || f === 'downloader' || f === 'category' || f === 'save_path' || f === 'eta') ? 'asc' : 'desc';
    }
    clientPage = 1;
    syncSortHeaderIndicators();
    refreshClientTorrents(false, true, false);
  });
  clientTable.on('rowContext', (e, row) => {
    const dataRow = row.getData();
    if (dataRow) showContextMenu(e, dataRow);
  });
  clientTable.on('scrollVertical', () => {
    hideMediaHover();
  });
  clientTable.on('tableBuilt', () => {
    clientTableBuilt = true;
    renderClientColMenu();
    syncSortHeaderIndicators();
    if (pendingClientRows) {
      const next = pendingClientRows;
      pendingClientRows = null;
      clientTable.replaceData(next);
    }
  });
  host.addEventListener('mouseover', e => {
    const nameEl = e.target.closest('.qui-name-1line[data-hover-hash]');
    if (!nameEl) return;
    const h = nameEl.dataset.hoverHash;
    if (!h) return;
    if (h === mediaHoverHash && !$('#qui-media-hover')?.classList.contains('hidden')) {
      clearTimeout(mediaHoverHideTimer);
      return;
    }
    const rowData = (clientData?.torrents || []).find(t => t.hash === h);
    if (rowData) scheduleShowMediaHover(nameEl, rowData, e.clientY);
  });
  host.addEventListener('mouseout', e => {
    const nameEl = e.target.closest('.qui-name-1line[data-hover-hash]');
    if (!nameEl) return;
    const to = e.relatedTarget;
    if (to && (nameEl.contains(to) || to.closest?.('#qui-media-hover'))) return;
    scheduleHideMediaHover();
  });
  clientTable.on('columnMoved', () => { saveClientCols(); renderClientColMenu(); });
  clientTable.on('columnResized', () => { saveClientCols(); });
  clientTableReady = true;
  return true;
}

function syncSortHeaderIndicators() {
  if (!clientTable || !clientTableBuilt) return;
  for (const col of clientTable.getColumns()) {
    const el = col.getElement();
    if (!el) continue;
    const f = col.getField();
    el.classList.toggle('qui-sort-asc', f === clientSortField && clientSortDir === 'asc');
    el.classList.toggle('qui-sort-desc', f === clientSortField && clientSortDir === 'desc');
  }
}

function renderClientView() {
  renderFilterSidebar();
  renderStatusBar();
  const rows = clientData?.torrents || [];
  const wasReady = clientTableReady;
  if (ensureClientTable(rows)) {
    if (clientTableBuilt) {
      clientTable.replaceData(rows);
      syncSortHeaderIndicators();
    } else if (wasReady) {
      pendingClientRows = rows;
    }
  }
  renderClientActionBar();
}

function quiConfirm({ title = '确认操作', message = '', note = '', confirmText = '确认', danger = false } = {}) {
  return new Promise(resolve => {
    let settled = false;
    const finish = val => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    const dlg = $('#dialog');
    if (typeof modal !== 'function' || !dlg) {
      finish(window.confirm(message));
      return;
    }
    modal(title, `<div class="qui-confirm-body">
      <p>${esc(message)}</p>
      ${note ? `<p class="muted">${esc(note)}</p>` : ''}
      <div class="actions">
        <button type="button" class="button secondary" id="qui-confirm-cancel">取消</button>
        <button type="button" class="button ${danger ? 'danger' : 'primary'}" id="qui-confirm-ok">${esc(confirmText)}</button>
      </div>
    </div>`, 'qui-confirm-dialog');
    const onClose = () => { dlg.removeEventListener('close', onClose); finish(false); };
    dlg.addEventListener('close', onClose);
    on('#qui-confirm-cancel', 'click', () => { dlg.close(); finish(false); });
    on('#qui-confirm-ok', 'click', () => { finish(true); dlg.close(); });
  });
}

async function runClientBatchAction(action, overrideHashes = null) {
  const hashes = overrideHashes || [...clientSelected];
  if (!hashes.length) return toast('请先勾选要操作的任务');
  const labels = {
    start: '启动 / 恢复做种',
    pause: '暂停任务',
    recheck: '重新校验文件',
    reannounce: '强制重新汇报 Tracker',
    delete_task: '仅移除任务（保留硬盘文件）',
  };
  if (action === 'delete_task') {
    const ok = await quiConfirm({
      title: '移除下载器任务',
      message: `确认仅移除所选 ${number(hashes.length)} 个下载器任务吗？`,
      note: '仅从下载器移除任务记录，绝不删除硬盘上的物理文件。',
      confirmText: '确认移除',
      danger: true,
    });
    if (!ok) return;
  }
  try {
    const res = await api('client/action', {
      client_id: clientActiveId === 'all' ? 'qb' : clientActiveId,
      hashes,
      action,
    });
    toast(`已执行「${labels[action] || action}」：${number(res.count || hashes.length)} 个任务`);
    if (action === 'delete_task') {
      for (const h of hashes) clientSelected.delete(h);
      if (hashes.includes(clientFocusedHash)) closeClientDetails();
    }
    await refreshClientTorrents(false, true);
  } catch (err) {
    toast('操作失败：' + (err.message || err));
  }
}

function copyText(text, label) {
  if (!text) return;
  navigator.clipboard?.writeText(text).then(() => toast(`已复制${label}`)).catch(() => toast('复制失败'));
}

const QB_PREF_SECTIONS = {
  downloads: [
    { key: 'save_path', label: '默认保存路径', type: 'text', wide: true },
    { key: 'temp_path_enabled', label: '启用未完成任务临时目录', type: 'bool' },
    { key: 'temp_path', label: '未完成任务临时目录', type: 'text', wide: true },
    { key: 'torrent_content_layout', label: '种子内容布局', type: 'select', options: [['Original', '原始 (Original)'], ['Subfolder', '创建子文件夹 (Subfolder)'], ['NoSubfolder', '不创建子文件夹 (NoSubfolder)']] },
    { key: 'start_paused_enabled', label: '添加种子后默认暂停', type: 'bool' },
    { key: 'auto_tmm_enabled', label: '默认启用自动种子管理 (Auto TMM)', type: 'bool' },
    { key: 'preallocate_all', label: '为所有文件预分配磁盘空间', type: 'bool' },
    { key: 'incomplete_files_ext', label: '未完成文件追加 .!qB 扩展名', type: 'bool' },
    { key: 'recheck_completed_torrents', label: '下载完成后自动重新校验', type: 'bool' },
    { key: 'auto_delete_mode', label: '添加后删除 .torrent 文件', type: 'select', options: [[0, '不删除'], [1, '条件满足时删除'], [2, '总是删除']] },
    { key: 'max_active_downloads', label: '最大活动下载数 (-1 不限)', type: 'int' },
    { key: 'max_active_uploads', label: '最大活动上传/做种数 (-1 不限)', type: 'int' },
    { key: 'max_active_torrents', label: '最大活动任务总数 (-1 不限)', type: 'int' },
    { key: 'max_active_checking_torrents', label: '最大同时校验数', type: 'int' },
  ],
  speed: [
    { key: 'dl_limit_kib', label: '全局下载限速 (KiB/s，0 不限)', type: 'int', virtual: true },
    { key: 'up_limit_kib', label: '全局上传限速 (KiB/s，0 不限)', type: 'int', virtual: true },
    { key: 'alt_dl_kib', label: '备用下载限速 (KiB/s)', icon: 'turtle', type: 'int', virtual: true },
    { key: 'alt_up_kib', label: '备用上传限速 (KiB/s)', icon: 'turtle', type: 'int', virtual: true },
    { key: 'alt_enabled', label: '当前启用备用限速模式', icon: 'turtle', type: 'bool', virtual: true },
    { key: 'limit_utp_rate', label: '对 uTP 协议应用速度限制', type: 'bool' },
    { key: 'limit_tcp_overhead', label: '对传输协议开销应用限速', type: 'bool' },
    { key: 'limit_lan_peers', label: '对局域网节点应用速度限制', type: 'bool' },
    { key: 'scheduler_enabled', label: '启用定时切换备用限速', type: 'bool' },
    { key: 'schedule_from_hour', label: '定时开始（时）', type: 'int' },
    { key: 'schedule_from_min', label: '定时开始（分）', type: 'int' },
    { key: 'schedule_to_hour', label: '定时结束（时）', type: 'int' },
    { key: 'schedule_to_min', label: '定时结束（分）', type: 'int' },
    { key: 'scheduler_days', label: '定时生效日期', type: 'select', options: [[0, '每天'], [1, '工作日'], [2, '周末'], [3, '周一'], [4, '周二'], [5, '周三'], [6, '周四'], [7, '周五'], [8, '周六'], [9, '周日']] },
  ],
  connection: [
    { key: 'listen_port', label: '监听端口 (Peer Port)', type: 'int' },
    { key: 'random_port', label: '每次启动使用随机端口', type: 'bool' },
    { key: 'upnp', label: '启用 UPnP / NAT-PMP 端口转发', type: 'bool' },
    { key: 'bittorrent_protocol', label: 'Peer 连接协议', type: 'select', options: [[0, 'TCP 和 uTP'], [1, '仅 TCP'], [2, '仅 uTP']] },
    { key: 'max_connec', label: '全局最大连接数 (-1 不限)', type: 'int' },
    { key: 'max_connec_per_torrent', label: '单种最大连接数 (-1 不限)', type: 'int' },
    { key: 'max_uploads', label: '全局最大上传窗口 (-1 不限)', type: 'int' },
    { key: 'max_uploads_per_torrent', label: '单种最大上传窗口 (-1 不限)', type: 'int' },
    { key: 'encryption', label: '连接加密模式', type: 'select', options: [[0, '允许加密'], [1, '强制加密'], [2, '禁用加密']] },
    { key: 'current_network_interface', label: '绑定网络接口（留空为全部）', type: 'text' },
    { key: 'current_interface_address', label: '绑定 IP 地址（留空为全部）', type: 'text' },
  ],
  bt: [
    { key: 'dht', label: '启用 DHT（PT 玩家建议关闭）', type: 'bool' },
    { key: 'pex', label: '启用节点交换 PeX（PT 玩家建议关闭）', type: 'bool' },
    { key: 'lsd', label: '启用本地节点发现 LSD（PT 玩家建议关闭）', type: 'bool' },
    { key: 'anonymous_mode', label: '启用匿名模式', type: 'bool' },
    { key: 'queueing_enabled', label: '启用种子排队', type: 'bool' },
    { key: 'dont_count_slow_torrents', label: '不将慢速种子计入活动限制', type: 'bool' },
    { key: 'slow_torrent_dl_rate_threshold', label: '慢速下载阈值 (KiB/s)', type: 'int' },
    { key: 'slow_torrent_ul_rate_threshold', label: '慢速上传阈值 (KiB/s)', type: 'int' },
    { key: 'slow_torrent_inactive_timer', label: '慢速非活跃判定时间 (秒)', type: 'int' },
    { key: 'max_ratio_enabled', label: '启用分享率上限', type: 'bool' },
    { key: 'max_ratio', label: '最大分享率', type: 'float' },
    { key: 'max_seeding_time_enabled', label: '启用做种时长上限', type: 'bool' },
    { key: 'max_seeding_time', label: '最大做种时长 (分钟)', type: 'int' },
    { key: 'max_ratio_act', label: '达标后动作', type: 'select', options: [[0, '暂停种子'], [1, '移除种子'], [2, '移除种子及文件'], [3, '启用超级做种']] },
  ],
  advanced: [
    { key: 'async_io_threads', label: '异步 I/O 线程数', type: 'int' },
    { key: 'hashing_threads', label: '哈希校验线程数', type: 'int' },
    { key: 'file_pool_size', label: '文件句柄池大小', type: 'int' },
    { key: 'disk_cache', label: '磁盘缓存 (MiB，-1 自动)', type: 'int' },
    { key: 'disk_cache_ttl', label: '磁盘缓存过期时间 (秒)', type: 'int' },
    { key: 'enable_os_cache', label: '启用操作系统缓存', type: 'bool' },
    { key: 'coalesce_reads_and_writes', label: '合并读写 (Coalesce R/W)', type: 'bool' },
    { key: 'send_buffer_watermark', label: '发送缓冲高水位 (KiB)', type: 'int' },
    { key: 'send_buffer_low_watermark', label: '发送缓冲低水位 (KiB)', type: 'int' },
    { key: 'send_buffer_watermark_factor', label: '发送缓冲水位系数 (%)', type: 'int' },
    { key: 'connection_speed', label: '每秒最大新建连接数', type: 'int' },
    { key: 'socket_backlog_size', label: 'Socket 监听队列长度', type: 'int' },
    { key: 'announce_to_all_trackers', label: '总是向同级所有 Tracker 汇报', type: 'bool' },
    { key: 'announce_to_all_tiers', label: '总是向所有层级 Tracker 汇报', type: 'bool' },
    { key: 'outgoing_ports_min', label: '传出端口最小值 (0 不限)', type: 'int' },
    { key: 'outgoing_ports_max', label: '传出端口最大值 (0 不限)', type: 'int' },
  ],
};

const TR_PREF_SECTIONS = {
  downloads: [
    { key: 'download_dir', label: '默认保存目录', type: 'text', wide: true },
    { key: 'incomplete_dir_enabled', label: '启用未完成任务临时目录', type: 'bool' },
    { key: 'incomplete_dir', label: '未完成任务临时目录', type: 'text', wide: true },
    { key: 'start_added_torrents', label: '添加种子后自动开始', type: 'bool' },
    { key: 'rename_partial_files', label: '未完成文件追加 .part 后缀', type: 'bool' },
    { key: 'trash_original_torrent_files', label: '添加后删除原始 .torrent 文件', type: 'bool' },
    { key: 'download_queue_enabled', label: '启用下载队列限制', type: 'bool' },
    { key: 'download_queue_size', label: '最大同时下载数', type: 'int' },
    { key: 'seed_queue_enabled', label: '启用做种队列限制', type: 'bool' },
    { key: 'seed_queue_size', label: '最大同时做种数', type: 'int' },
    { key: 'queue_stalled_enabled', label: '启用停滞任务判定', type: 'bool' },
    { key: 'queue_stalled_minutes', label: '停滞判定时间 (分钟)', type: 'int' },
  ],
  speed: [
    { key: 'speed_limit_down_enabled', label: '启用全局下载限速', type: 'bool' },
    { key: 'speed_limit_down', label: '全局下载限速 (KiB/s)', type: 'int' },
    { key: 'speed_limit_up_enabled', label: '启用全局上传限速', type: 'bool' },
    { key: 'speed_limit_up', label: '全局上传限速 (KiB/s)', type: 'int' },
    { key: 'alt_speed_enabled', label: '当前启用备用限速模式', icon: 'turtle', type: 'bool' },
    { key: 'alt_speed_down', label: '备用下载限速 (KiB/s)', icon: 'turtle', type: 'int' },
    { key: 'alt_speed_up', label: '备用上传限速 (KiB/s)', icon: 'turtle', type: 'int' },
    { key: 'alt_speed_time_enabled', label: '启用定时切换备用限速', type: 'bool' },
    { key: 'alt_speed_time_begin', label: '定时开始 (距 0:00 分钟数)', type: 'int' },
    { key: 'alt_speed_time_end', label: '定时结束 (距 0:00 分钟数)', type: 'int' },
    { key: 'alt_speed_time_day', label: '定时生效星期位掩码 (127=每天)', type: 'int' },
  ],
  connection: [
    { key: 'peer_port', label: '监听端口 (Peer Port)', type: 'int' },
    { key: 'peer_port_random_on_start', label: '每次启动使用随机端口', type: 'bool' },
    { key: 'port_forwarding_enabled', label: '启用 UPnP / NAT-PMP 端口转发', type: 'bool' },
    { key: 'utp_enabled', label: '启用 uTP 传输协议', type: 'bool' },
    { key: 'peer_limit_global', label: '全局最大连接数', type: 'int' },
    { key: 'peer_limit_per_torrent', label: '单种最大连接数', type: 'int' },
    { key: 'encryption', label: '连接加密模式', type: 'select', options: [['required', '强制加密 (required)'], ['preferred', '优先加密 (preferred)'], ['tolerated', '允许加密 (tolerated)']] },
  ],
  bt: [
    { key: 'dht_enabled', label: '启用 DHT（PT 玩家建议关闭）', type: 'bool' },
    { key: 'pex_enabled', label: '启用节点交换 PeX（PT 玩家建议关闭）', type: 'bool' },
    { key: 'lpd_enabled', label: '启用本地节点发现 LPD（PT 玩家建议关闭）', type: 'bool' },
    { key: 'seed_ratio_limited', label: '启用全局分享率上限', type: 'bool' },
    { key: 'seed_ratio_limit', label: '最大分享率', type: 'float' },
    { key: 'idle_seeding_limit_enabled', label: '启用无活动自动停止做种', type: 'bool' },
    { key: 'idle_seeding_limit', label: '无活动做种超时 (分钟)', type: 'int' },
    { key: 'blocklist_enabled', label: '启用 IP 黑名单 (Blocklist)', type: 'bool' },
    { key: 'blocklist_url', label: '黑名单订阅地址', type: 'text', wide: true },
  ],
  advanced: [
    { key: 'cache_size_mb', label: '磁盘缓存大小 (MiB)', type: 'int' },
    { key: 'script_torrent_done_enabled', label: '下载完成时执行脚本', type: 'bool' },
    { key: 'script_torrent_done_filename', label: '完成脚本路径', type: 'text', wide: true },
    { key: 'script_torrent_added_enabled', label: '添加种子时执行脚本', type: 'bool' },
    { key: 'script_torrent_added_filename', label: '添加脚本路径', type: 'text', wide: true },
  ],
};

const TR_READONLY_KEYS = new Set([
  'blocklist_size', 'config_dir', 'rpc_version', 'rpc_version_minimum',
  'rpc_version_semver', 'session_id', 'units', 'version',
]);

async function openInstanceSettingsModal() {
  modal('下载器实例设置', '<div class="qui-detail-loading">正在读取下载器完整参数…</div>', 'instance-settings-dialog');
  let prefsMap = {};
  try {
    const res = await api('client/preferences?client_id=all');
    prefsMap = res.preferences || {};
  } catch (err) {
    toast('读取下载器设置失败：' + (err.message || err));
    $('#dialog')?.close();
    return;
  }
  const keys = Object.keys(prefsMap);
  if (!keys.length) {
    $('#dialog')?.close();
    toast('请先在「设置 → 设备连接」中添加下载器');
    if (typeof showPage === 'function') showPage('settings');
    return;
  }
  let activeCid = keys.includes(clientActiveId) ? clientActiveId : keys[0];
  let activeTab = 'downloads';
  let rawSearch = '';
  const drafts = {};

  const getDraft = cid => {
    if (!drafts[cid]) drafts[cid] = {};
    return drafts[cid];
  };

  const currentVal = (p, field) => {
    const d = getDraft(activeCid);
    if (Object.prototype.hasOwnProperty.call(d, field.key)) return d[field.key];
    if (field.virtual) return p[field.key];
    const raw = p.raw || {};
    if (Object.prototype.hasOwnProperty.call(raw, field.key)) return raw[field.key];
    return p[field.key];
  };

  const renderField = (p, f) => {
    const val = currentVal(p, f);
    const ico = f.icon ? `<svg class="ui-icon qui-field-ico" aria-hidden="true"><use href="/static/icons.svg#${esc(f.icon)}"></use></svg>` : '';
    if (f.type === 'bool') {
      return `<label class="qui-toggle-card"><span class="qui-toggle-label">${ico}${esc(f.label)}</span><input type="checkbox" class="qui-switch" data-pref-key="${esc(f.key)}" data-pref-type="bool"${val ? ' checked' : ''}></label>`;
    }
    if (f.type === 'select') {
      const opts = (f.options || []).map(([ov, ol]) => `<option value="${esc(ov)}"${String(val) === String(ov) ? ' selected' : ''}>${esc(ol)}</option>`).join('');
      const sampleType = typeof (f.options?.[0]?.[0]) === 'number' ? 'int' : 'text';
      return `<label class="qui-field${f.wide ? ' wide' : ''}"><span class="qui-field-lbl">${ico}${esc(f.label)}</span><select data-pref-key="${esc(f.key)}" data-pref-type="${sampleType}">${opts}</select></label>`;
    }
    if (f.type === 'int' || f.type === 'float') {
      const step = f.type === 'float' ? '0.1' : '1';
      return `<label class="qui-field${f.wide ? ' wide' : ''}"><span class="qui-field-lbl">${ico}${esc(f.label)}</span><input type="number" step="${step}" data-pref-key="${esc(f.key)}" data-pref-type="${f.type}" value="${esc(val ?? '')}"></label>`;
    }
    return `<label class="qui-field${f.wide ? ' wide' : ''}"><span class="qui-field-lbl">${ico}${esc(f.label)}</span><input type="text" data-pref-key="${esc(f.key)}" data-pref-type="text" value="${esc(val ?? '')}"></label>`;
  };

  const renderRawTable = p => {
    const raw = p.raw || {};
    const sections = activeCid === 'qb' ? QB_PREF_SECTIONS : TR_PREF_SECTIONS;
    const known = new Set(Object.values(sections).flat().map(f => f.key));
    const q = rawSearch.trim().toLowerCase();
    const entries = Object.entries(raw)
      .filter(([k]) => !known.has(k) && (!q || k.toLowerCase().includes(q)))
      .sort((a, b) => a[0].localeCompare(b[0]));
    const d = getDraft(activeCid);
    const rowsHtml = entries.map(([k, orig]) => {
      const v = Object.prototype.hasOwnProperty.call(d, k) ? d[k] : orig;
      const ro = activeCid === 'transmission' && TR_READONLY_KEYS.has(k);
      let ctrl = '';
      if (ro || (v !== null && typeof v === 'object')) {
        ctrl = `<code class="qui-raw-readonly">${esc(typeof v === 'object' ? JSON.stringify(v) : String(v))}</code>`;
      } else if (typeof orig === 'boolean') {
        ctrl = `<input type="checkbox" class="qui-switch" data-pref-key="${esc(k)}" data-pref-type="bool"${v ? ' checked' : ''}>`;
      } else if (typeof orig === 'number') {
        const t = Number.isInteger(orig) ? 'int' : 'float';
        ctrl = `<input type="number" step="${t === 'float' ? 'any' : '1'}" data-pref-key="${esc(k)}" data-pref-type="${t}" value="${esc(v)}">`;
      } else {
        ctrl = `<input type="text" data-pref-key="${esc(k)}" data-pref-type="text" value="${esc(v ?? '')}">`;
      }
      return `<tr><td class="mono">${esc(k)}</td><td>${ctrl}</td></tr>`;
    }).join('');
    return `
      <div class="qui-raw-section">
        <div class="qui-raw-head">
          <span class="qui-inst-section-title">全部原始参数（其余 ${entries.length} 项）</span>
          <input id="qui-raw-search" type="search" placeholder="搜索参数键名…" value="${esc(rawSearch)}">
        </div>
        <div class="qui-raw-table-wrap">
          <table class="qui-detail-table qui-raw-table">
            <thead><tr><th>参数键名 (Key)</th><th>当前值</th></tr></thead>
            <tbody>${rowsHtml || '<tr><td colspan="2" class="muted">无匹配参数</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    `;
  };

  const renderForm = () => {
    const p = prefsMap[activeCid];
    const sections = activeCid === 'qb' ? QB_PREF_SECTIONS : TR_PREF_SECTIONS;
    const fields = sections[activeTab] || [];
    const totalCount = Object.keys(p.raw || {}).length;
    const dirtyCount = Object.keys(getDraft(activeCid)).length;
    const clientTabs = keys.length > 1
      ? `<div class="filter-tabs qui-inst-tabs">${keys.map(k => `<button type="button" class="${k === activeCid ? 'active' : ''}" data-inst-pref-tab="${esc(k)}">${esc(prefsMap[k].name)} <b class="tab-count">${Object.keys(prefsMap[k].raw || {}).length}</b></button>`).join('')}</div>`
      : '';
    const catTabs = [
      ['downloads', '下载与路径'],
      ['speed', '速度与限速'],
      ['connection', '连接与端口'],
      ['bt', 'BitTorrent 与做种'],
      ['advanced', `高级与全部 (${totalCount})`],
    ].map(([id, lbl]) => `<button type="button" class="${activeTab === id ? 'active' : ''}" data-inst-cat-tab="${id}">${esc(lbl)}</button>`).join('');

    const inputFields = fields.filter(f => f.type !== 'bool');
    const boolFields = fields.filter(f => f.type === 'bool');
    $('#dialog-body').innerHTML = `
      <div class="qui-inst-modal">
        <div class="qui-inst-top-bars">
          ${clientTabs}
          <div class="filter-tabs qui-inst-cat-tabs">${catTabs}</div>
        </div>
        <form id="qui-inst-pref-form" class="qui-inst-form">
          <div class="qui-inst-scroll">
            ${inputFields.length ? `<div class="qui-inst-section-title">参数配置</div><div class="qui-inst-fields">${inputFields.map(f => renderField(p, f)).join('')}</div>` : ''}
            ${boolFields.length ? `<div class="qui-inst-section-title">开关选项</div><div class="qui-inst-toggles">${boolFields.map(f => renderField(p, f)).join('')}</div>` : ''}
            ${activeTab === 'advanced' ? renderRawTable(p) : ''}
          </div>
          <div class="qui-inst-modal-foot">
            <button type="button" id="qui-inst-goto-conn" class="text-button">修改连接地址与账号密码 →</button>
            <div class="actions">
              ${dirtyCount ? `<span class="muted">已修改 ${dirtyCount} 项</span>` : ''}
              <button type="submit" class="button primary small">保存 ${esc(p.name)} 设置</button>
            </div>
          </div>
        </form>
      </div>
    `;

    $$('[data-inst-pref-tab]').forEach(b => b.addEventListener('click', () => {
      activeCid = b.dataset.instPrefTab;
      rawSearch = '';
      renderForm();
    }));
    $$('[data-inst-cat-tab]').forEach(b => b.addEventListener('click', () => {
      activeTab = b.dataset.instCatTab;
      renderForm();
    }));
    $('#qui-raw-search')?.addEventListener('input', e => {
      rawSearch = e.target.value || '';
      const pos = e.target.selectionStart || rawSearch.length;
      renderForm();
      const el = $('#qui-raw-search');
      if (el) { el.focus(); el.setSelectionRange(pos, pos); }
    });
    $('#qui-inst-pref-form')?.addEventListener('change', e => {
      const inp = e.target.closest('[data-pref-key]');
      if (!inp) return;
      const k = inp.dataset.prefKey;
      const t = inp.dataset.prefType;
      let val;
      if (t === 'bool') val = Boolean(inp.checked);
      else if (t === 'int') val = inp.value === '' ? 0 : parseInt(inp.value, 10);
      else if (t === 'float') val = inp.value === '' ? 0 : parseFloat(inp.value);
      else val = inp.value;
      getDraft(activeCid)[k] = val;
    });
    $('#qui-inst-goto-conn')?.addEventListener('click', () => {
      $('#dialog')?.close();
      if (typeof showPage === 'function') showPage('settings');
    });
    $('#qui-inst-pref-form')?.addEventListener('submit', async e => {
      e.preventDefault();
      const changes = { ...getDraft(activeCid) };
      if (!Object.keys(changes).length) {
        toast('未检测到参数改动');
        return;
      }
      try {
        const res = await api('client/preferences', { client_id: activeCid, values: changes });
        prefsMap[activeCid] = res.preference || prefsMap[activeCid];
        drafts[activeCid] = {};
        toast(`已保存 ${prefsMap[activeCid].name} 的 ${Object.keys(changes).length} 项设置`);
        renderForm();
        await refreshClientTorrents(false, true, false);
      } catch (err) {
        toast('保存失败：' + (err.message || err));
      }
    });
  };
  renderForm();
}

function initClientManager() {
  const pageEl = $('#page-client');
  if (!pageEl) return;
  const setClientFilterOpen = open => {
    const sb = $('#client-filter-sidebar');
    const btn = $('#client-filter-toggle');
    const bd = $('#client-filter-backdrop');
    if (!sb) return;
    sb.classList.toggle('hidden', !open);
    if (btn) btn.setAttribute('aria-pressed', String(Boolean(open)));
    if (bd) bd.classList.toggle('hidden', !(open && typeof window !== 'undefined' && window.innerWidth <= 800));
    if (clientTableReady && clientTable) setTimeout(() => clientTable.redraw(true), 40);
  };

  if (typeof window !== 'undefined' && window.innerWidth <= 800) {
    setClientFilterOpen(false);
  }

  on('#client-filter-toggle', 'click', () => {
    const sb = $('#client-filter-sidebar');
    if (!sb) return;
    setClientFilterOpen(sb.classList.contains('hidden'));
  });
  on('#client-filter-close', 'click', () => setClientFilterOpen(false));
  on('#client-filter-backdrop', 'click', () => setClientFilterOpen(false));
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && typeof window !== 'undefined' && window.innerWidth <= 800) {
      const sb = $('#client-filter-sidebar');
      if (sb && !sb.classList.contains('hidden')) setClientFilterOpen(false);
    }
  });

  on('#client-instance-tabs', 'click', e => {
    const btn = e.target.closest('[data-client-tab]');
    if (!btn) return;
    clientActiveId = btn.dataset.clientTab || 'all';
    clientPage = 1;
    clientSelected.clear();
    clientFocusedRow = null;
    closeClientDetails();
    renderClientTabs();
    refreshClientTorrents(false, true, false);
  });

  on('#client-filter-sidebar', 'click', e => {
    const toggle = (set, v) => { if (set.has(v)) set.delete(v); else set.add(v); };
    const st = e.target.closest('[data-fs-status]');
    if (st) {
      const v = st.dataset.fsStatus || 'all';
      if (v === 'all') clientStatusSet.clear();
      else toggle(clientStatusSet, v);
      clientPage = 1;
      return refreshClientTorrents(false, true, false);
    }
    const trk = e.target.closest('[data-fs-trackers]');
    if (trk) {
      const hosts = String(trk.dataset.fsTrackers || '').split(',').map(x => x.trim()).filter(Boolean);
      const allActive = hosts.length > 0 && hosts.every(h => clientTrackerSet.has(h));
      for (const h of hosts) {
        if (allActive) clientTrackerSet.delete(h);
        else clientTrackerSet.add(h);
      }
      clientPage = 1;
      return refreshClientTorrents(false, true, false);
    }
    const tg = e.target.closest('[data-fs-tag]');
    if (tg) { toggle(clientTagSet, tg.dataset.fsTag || ''); clientPage = 1; return refreshClientTorrents(false, true, false); }
    const dr = e.target.closest('[data-fs-dir]');
    if (dr) { toggle(clientDirSet, dr.dataset.fsDir || ''); clientPage = 1; return refreshClientTorrents(false, true, false); }
  });

  on('#client-clear-filters', 'click', () => {
    clientStatusSet.clear();
    clientTrackerSet.clear();
    clientTagSet.clear();
    clientDirSet.clear();
    clientSearchQuery = '';
    clientPage = 1;
    if ($('#client-search')) $('#client-search').value = '';
    refreshClientTorrents(false, true, false);
  });

  on('#client-fs-tracker-q', 'input', e => {
    clientTrackerQuery = e.target.value || '';
    renderFilterSidebar();
  });
  on('#client-fs-tag-q', 'input', e => {
    clientTagQuery = e.target.value || '';
    renderFilterSidebar();
  });

  on('#client-search', 'input', e => {
    clientSearchQuery = e.target.value || '';
    clientPage = 1;
    clearTimeout(clientSearchTimer);
    clientSearchTimer = setTimeout(() => refreshClientTorrents(false, true, false), 150);
  });

  on('#client-page-prev', 'click', () => {
    if (clientPage > 1) {
      clientPage--;
      refreshClientTorrents(false, true, false);
    }
  });
  on('#client-page-next', 'click', () => {
    const totalPages = Math.max(1, Number(clientData?.total_pages || 1));
    if (clientPage < totalPages) {
      clientPage++;
      refreshClientTorrents(false, true, false);
    }
  });
  on('#client-page-size', 'change', e => {
    const v = Number(e.target.value || 100);
    clientLimit = [100, 200, 500].includes(v) ? v : 100;
    clientPage = 1;
    refreshClientTorrents(false, true, false);
  });

  on('#client-auto-refresh', 'click', toggleClientAutoRefresh);
  on('#client-alt-speed', 'click', async () => {
    const btn = $('#client-alt-speed');
    const nextOn = btn?.getAttribute('aria-pressed') !== 'true';
    try {
      await api('client/speed-limits', { client_id: clientActiveId, alt_enabled: nextOn });
      toast(nextOn ? '已开启备用限速（乌龟模式）' : '已关闭备用限速，恢复全速');
      await refreshClientTorrents(false, true);
    } catch (err) {
      toast('切换备用限速失败：' + (err.message || err));
    }
  });
  on('#client-refresh-btn', 'click', () => refreshClientTorrents(true, false, true));
  on('#client-instance-settings-btn', 'click', openInstanceSettingsModal);
  on('#client-add-btn', 'click', () => {
    if (typeof openAddTorrentModal === 'function') {
      openAddTorrentModal(clientActiveId === 'all' ? '' : clientActiveId);
    }
  });
  on('#client-select-all', 'click', () => {
    for (const r of filteredClientRows()) clientSelected.add(r.hash);
    renderClientView();
  });
  on('#client-clear-sel', 'click', () => {
    clientSelected.clear();
    renderClientView();
  });
  on('#client-detail-close', 'click', closeClientDetails);
  on('#client-detail-tabs', 'click', e => {
    const tab = e.target.closest('[data-detail-tab]');
    if (!tab) return;
    clientDetailTab = tab.dataset.detailTab || 'general';
    const cur = (clientData?.torrents || []).find(t => t.hash === clientFocusedHash);
    if (cur) renderClientDetails(cur);
  });
  on('#client-col-list', 'change', e => {
    const box = e.target.closest('[data-col-toggle]');
    if (!box || !clientTable) return;
    const col = clientTable.getColumn(box.dataset.colToggle);
    if (!col) return;
    if (box.checked) col.show();
    else col.hide();
    saveClientCols();
  });
  on('#client-col-list', 'click', e => {
    if (!e.target.closest('#client-col-reset')) return;
    try { localStorage.removeItem(CLIENT_COLS_KEY); } catch {}
    if (clientTable) {
      clientTable.getColumns().forEach(c => c.show());
      renderClientColMenu();
      toast('已恢复默认列显示');
    }
  });
  on('#client-details-panel', 'click', e => {
    const jump = e.target.closest('[data-jump-hash]');
    if (jump) {
      const targetHash = jump.dataset.jumpHash;
      const sibs = clientDetailCache.get(clientFocusedHash)?.siblings || [];
      const targetRow = (clientData?.torrents || []).find(t => t.hash === targetHash) || sibs.find(t => t.hash === targetHash);
      if (targetRow) {
        clientFocusedRow = targetRow;
        renderClientDetails(targetRow);
      }
      return;
    }
    const act = e.target.closest('[data-detail-act]');
    if (act && clientFocusedHash) {
      const a = act.dataset.detailAct;
      if (a === 'tags' && typeof openBatchTagModal === 'function') return openBatchTagModal([clientFocusedHash]);
      if (a === 'move' && typeof openBatchMoveModal === 'function') return openBatchMoveModal([clientFocusedHash]);
      return runClientBatchAction(a, [clientFocusedHash]);
    }
    const cp = e.target.closest('[data-detail-copy]');
    if (cp && clientFocusedHash) {
      const cur = (clientData?.torrents || []).find(t => t.hash === clientFocusedHash);
      if (cur && cp.dataset.detailCopy === 'path') copyText(cur.save_path, '保存路径');
    }
  });
  on('#client-action-bar', 'click', e => {
    const actBtn = e.target.closest('[data-client-action]');
    if (actBtn) return runClientBatchAction(actBtn.dataset.clientAction);
    if (e.target.closest('#client-batch-tags') && typeof openBatchTagModal === 'function') {
      return openBatchTagModal([...clientSelected]);
    }
    if (e.target.closest('#client-batch-move') && typeof openBatchMoveModal === 'function') {
      return openBatchMoveModal([...clientSelected]);
    }
  });

  on('#client-context-menu', 'click', e => {
    const btn = e.target.closest('[data-ctx-action]');
    if (!btn) return;
    const act = btn.dataset.ctxAction;
    const row = clientCtxRow;
    hideContextMenu();
    if (['start', 'pause', 'recheck', 'reannounce', 'delete_task'].includes(act)) {
      return runClientBatchAction(act);
    }
    if (act === 'tags' && typeof openBatchTagModal === 'function') return openBatchTagModal([...clientSelected]);
    if (act === 'move' && typeof openBatchMoveModal === 'function') return openBatchMoveModal([...clientSelected]);
    if (act === 'copy-name' && row) return copyText(row.name, '种子名称');
    if (act === 'copy-hash' && row) return copyText(row.raw_hash, 'InfoHash');
    if (act === 'copy-path' && row) return copyText(row.save_path, '保存路径');
  });

  document.addEventListener('click', e => {
    if (!e.target.closest('#client-context-menu')) hideContextMenu();
  });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      hideContextMenu();
      if (clientFocusedHash && typeof page !== 'undefined' && page === 'client') closeClientDetails();
    }
  });
  if ($('#logs-button')) on('#logs-button', 'click', openRuntimeLogsModal);
  bindDetailsPanelResizer();
}

const DETAIL_HEIGHT_KEY = 'seedharbor.client.detailHeight.v1';

function bindDetailsPanelResizer() {
  const panel = $('#client-details-panel');
  const handle = $('#client-details-resizer');
  if (!panel || !handle) return;
  try {
    const saved = Number(localStorage.getItem(DETAIL_HEIGHT_KEY) || 0);
    if (saved >= 130 && saved <= 900) panel.style.height = `${saved}px`;
  } catch {}

  let dragging = false;
  let startY = 0;
  let startH = 240;

  const onMove = e => {
    if (!dragging) return;
    const maxH = Math.max(220, Math.floor(window.innerHeight * 0.72));
    const nextH = Math.max(130, Math.min(maxH, Math.round(startH + (startY - e.clientY))));
    panel.style.height = `${nextH}px`;
  };
  const onUp = () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove('dragging');
    document.body.style.userSelect = '';
    window.removeEventListener('pointermove', onMove);
    window.removeEventListener('pointerup', onUp);
    const h = Math.round(panel.getBoundingClientRect().height);
    if (h >= 130) {
      try { localStorage.setItem(DETAIL_HEIGHT_KEY, String(h)); } catch {}
    }
    if (clientTableReady && clientTableBuilt && clientTable) {
      clientTable.redraw(true);
    }
  };

  handle.addEventListener('pointerdown', e => {
    e.preventDefault();
    dragging = true;
    startY = e.clientY;
    startH = panel.getBoundingClientRect().height || 240;
    handle.classList.add('dragging');
    document.body.style.userSelect = 'none';
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
  });
  handle.addEventListener('dblclick', () => {
    panel.style.height = '240px';
    try { localStorage.removeItem(DETAIL_HEIGHT_KEY); } catch {}
    if (clientTableReady && clientTableBuilt && clientTable) clientTable.redraw(true);
  });
}

const _frontendErrors = [];
function _pushFrontendErr(msg) {
  _frontendErrors.push({
    ts: Date.now() / 1000,
    level: 'ERROR',
    logger: 'frontend',
    message: String(msg || '').slice(0, 600),
  });
  if (_frontendErrors.length > 100) _frontendErrors.shift();
}
window.addEventListener('error', e => _pushFrontendErr(`${e.message || 'JS Error'} (${e.filename || ''}:${e.lineno || 0})`));
window.addEventListener('unhandledrejection', e => _pushFrontendErr(`UnhandledRejection: ${e.reason?.message || e.reason || ''}`));

async function openRuntimeLogsModal() {
  let level = 'all';
  let query = '';
  let lastLines = [];
  let logTimer = null;
  modal('运行日志与错误诊断', '<div class="qui-detail-loading">正在读取运行日志…</div>', 'logs-dialog');
  const rev = dialogRevision;

  const stopLogPoll = () => {
    if (logTimer) { clearInterval(logTimer); logTimer = null; }
  };

  const fmtLine = x => {
    const t = x.ts ? new Date(x.ts * 1000).toLocaleTimeString('zh-CN', { hour12: false }) : '--:--:--';
    return `[${t}] [${x.level}] [${x.logger}] ${x.message}`;
  };

  const render = async (keepInput = false) => {
    if (!$('#dialog')?.open || dialogRevision !== rev) { stopLogPoll(); return; }
    let lines = [];
    if (level === 'frontend') {
      lines = _frontendErrors.filter(x => !query || x.message.toLowerCase().includes(query.toLowerCase()));
    } else {
      try {
        const qs = new URLSearchParams({ limit: '400', level });
        if (query.trim()) qs.set('q', query.trim());
        const res = await api('logs?' + qs.toString());
        lines = res.lines || [];
        if (level === 'all' || level === 'warn') {
          const fe = _frontendErrors.filter(x => !query || x.message.toLowerCase().includes(query.toLowerCase()));
          lines = [...lines, ...fe].sort((a, b) => (a.ts || 0) - (b.ts || 0));
        }
      } catch (err) {
        lines = [{ ts: Date.now() / 1000, level: 'ERROR', logger: 'logs', message: '读取后端日志失败：' + (err.message || err) }];
      }
    }
    if (!$('#dialog')?.open || dialogRevision !== rev) { stopLogPoll(); return; }
    lastLines = lines;
    const text = lines.length ? lines.map(fmtLine).join('\n') : '当前筛选条件下暂无日志记录。';
    const existingPre = keepInput ? $('#qui-log-pre') : null;
    if (existingPre) {
      const atBottom = existingPre.scrollHeight - existingPre.scrollTop - existingPre.clientHeight < 40;
      existingPre.textContent = text;
      if (atBottom) existingPre.scrollTop = existingPre.scrollHeight;
      return;
    }
    $('#dialog-body').innerHTML = `
      <div class="qui-logs-modal">
        <div class="qui-logs-toolbar">
          <div class="filter-tabs">
            <button type="button" class="${level === 'all' ? 'active' : ''}" data-log-level="all">全部日志 (${lines.length})</button>
            <button type="button" class="${level === 'warn' ? 'active' : ''}" data-log-level="warn">仅警告与错误</button>
            <button type="button" class="${level === 'frontend' ? 'active' : ''}" data-log-level="frontend">前端报错 (${_frontendErrors.length})</button>
          </div>
          <div class="actions">
            <input id="qui-log-search" type="search" placeholder="过滤关键字…" value="${esc(query)}">
            <button id="qui-log-refresh" type="button" class="button small">刷新</button>
            <button id="qui-log-copy" type="button" class="button primary small">一键复制发给开发者</button>
          </div>
        </div>
        <pre id="qui-log-pre" class="qui-log-pre">${esc(text)}</pre>
      </div>
    `;
    const pre = $('#qui-log-pre');
    if (pre) pre.scrollTop = pre.scrollHeight;
    $$('[data-log-level]').forEach(b => b.addEventListener('click', () => { level = b.dataset.logLevel; render(false); }));
    $('#qui-log-refresh')?.addEventListener('click', () => render(false));
    $('#qui-log-search')?.addEventListener('input', e => { query = e.target.value || ''; render(true); });
    $('#qui-log-copy')?.addEventListener('click', () => {
      const header = `SeedHarbor 日志 (${new Date().toLocaleString('zh-CN')}) · 条数=${lastLines.length}\n`;
      copyText(header + lastLines.map(fmtLine).join('\n'), '运行日志');
    });
  };
  await render(false);
  logTimer = setInterval(() => render(true), 3000);
  $('#dialog')?.addEventListener('close', stopLogPoll, { once: true });
}

document.addEventListener('DOMContentLoaded', initClientManager);
