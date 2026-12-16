'use strict';

function downloaderWebUiUrl(key, config = connectionConfig) {
  if (!config) return '';
  if (key === 'qb') return config.qb_enabled && config.qb_url ? config.qb_url : '';
  if (key === 'transmission') {
    if (!config.transmission_enabled || !config.transmission_url) return '';
    return config.transmission_url.replace(/\/rpc\/?$/i, '/web/');
  }
  return '';
}

function readFileAsBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const value = String(reader.result || '');
      const idx = value.indexOf(',');
      resolve(idx >= 0 ? value.slice(idx + 1) : value);
    };
    reader.onerror = () => reject(Error('无法读取种子文件：' + file.name));
    reader.readAsDataURL(file);
  });
}

function splitTagInput(raw) {
  return [...new Set(String(raw || '').split(/[,，\n]/).map(s => s.trim()).filter(Boolean))];
}

function openAddTorrentModal(preferredClient = '') {
  if (busy) throw Error('请等待当前操作结束');
  const options = [];
  if (connectionConfig?.qb_enabled && connectionConfig?.qb_url) options.push(['qb', 'qBittorrent']);
  if (connectionConfig?.transmission_enabled && connectionConfig?.transmission_url) options.push(['transmission', 'Transmission']);
  if (!options.length) {
    toast('请先在“目录与连接”中添加并保存下载器');
    showPage('settings');
    return;
  }
  const dirs = [...new Set([...(data?.roots || []), ...(data?.discovered_roots || []), ...(scopeInfo?.roots || [])])].slice(0, 50);
  const categories = (data?.qb_metadata?.categories || []).map(c => c.name).filter(Boolean);
  const tags = (data?.qb_metadata?.tags || []).map(t => t.name).filter(Boolean);
  modal('添加种子 / 磁力链接', `
    <form id="add-torrent-form">
      <div class="form-grid">
        <label>目标下载器
          <select name="downloader">${options.map(([k, v]) => `<option value="${k}"${k === preferredClient ? ' selected' : ''}>${v}</option>`).join('')}</select>
        </label>
        <label>保存目录（可选）
          <input name="save_path" list="add-torrent-dirs" placeholder="留空使用下载器默认目录">
          <datalist id="add-torrent-dirs">${dirs.map(d => `<option value="${esc(d)}"></option>`).join('')}</datalist>
        </label>
        <label id="add-torrent-category-wrap">分类（qBittorrent，可选）
          <input name="category" list="add-torrent-categories" placeholder="留空不设置分类">
          <datalist id="add-torrent-categories">${categories.map(c => `<option value="${esc(c)}"></option>`).join('')}</datalist>
        </label>
        <label>标签（逗号分隔，可选）
          <input name="tags" list="add-torrent-tags" placeholder="例如：保种, 电影">
          <datalist id="add-torrent-tags">${tags.slice(0, 60).map(t => `<option value="${esc(t)}"></option>`).join('')}</datalist>
        </label>
        <label class="wide">磁力链接或种子 URL（每行一条）
          <textarea name="urls" rows="3" placeholder="magnet:?xt=urn:btih:...&#10;https://..."></textarea>
        </label>
        <label class="wide">或选择本地 .torrent 文件（可多选，总计 ≤ 16 MiB）
          <input name="files" type="file" accept=".torrent,application/x-bittorrent" multiple>
        </label>
      </div>
      <label class="switch-label"><input name="paused" type="checkbox">添加后保持暂停，不立即开始下载</label>
      <p id="add-torrent-error" class="form-error" role="alert"></p>
      <div class="actions">
        <button type="submit" class="button primary">添加到下载器</button>
      </div>
    </form>
  `, 'torrent-action-dialog');

  const form = $('#add-torrent-form');
  const syncDownloaderFields = () => {
    $('#add-torrent-category-wrap')?.classList.toggle('hidden', form.elements.downloader.value !== 'qb');
  };
  syncDownloaderFields();
  on('#add-torrent-form select[name=downloader]', 'change', syncDownloaderFields);

  const submit = dialogAction('#add-torrent-form', async session => {
    const urls = String(form.elements.urls.value || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    const fileList = [...(form.elements.files.files || [])];
    if (!urls.length && !fileList.length) {
      if (session.current()) $('#add-torrent-error').textContent = '请输入磁力链接 / 种子 URL，或选择本地 .torrent 文件。';
      return;
    }
    const files = [];
    for (const f of fileList) {
      files.push({ name: f.name, content_base64: await readFileAsBase64(f) });
    }
    try {
      const res = await api('torrents/add', {
        downloader: form.elements.downloader.value,
        urls,
        files,
        save_path: form.elements.save_path.value.trim(),
        category: form.elements.downloader.value === 'qb' ? form.elements.category.value.trim() : '',
        tags: splitTagInput(form.elements.tags.value),
        paused: form.elements.paused.checked,
      });
      session.close();
      toast(`已向下载器添加 ${res.added} 个种子，正在同步列表…`);
      await reload();
    } catch (error) {
      if (session.current()) $('#add-torrent-error').textContent = error.message;
      else toast('添加种子失败：' + error.message);
    }
  }, 'torrent-add');
  on('#add-torrent-form', 'submit', e => { e.preventDefault(); return submit(); });
}

function openBatchTagsModal({ hashes = [], resourceIds = [], title = '批量修改标签与分类' } = {}) {
  if (busy) throw Error('请等待当前操作结束');
  if (!hashes.length && !resourceIds.length) throw Error('请先选择任务或资源');
  const categories = (data?.qb_metadata?.categories || []).map(c => c.name).filter(Boolean);
  const tags = (data?.qb_metadata?.tags || []).map(t => t.name).filter(Boolean);
  const countText = resourceIds.length ? `已选 ${resourceIds.length} 份资源` : `已选 ${hashes.length} 个任务`;
  modal(title, `
    <p class="muted">${countText}。直接写入下载器，修改后请同步列表查看最新标注。</p>
    <form id="batch-tags-form">
      <div class="form-grid">
        <label class="wide">标签操作方式
          <select name="action">
            <option value="add">追加标签（保留原有标签）</option>
            <option value="remove">移除指定标签</option>
            <option value="replace">替换单个标签（旧标签 → 新标签）</option>
            <option value="set">覆盖设为指定标签（清空原标签）</option>
          </select>
        </label>
        <label class="wide" id="batch-tags-list-wrap">标签（逗号分隔）
          <input name="tags" list="batch-tag-choices" placeholder="例如：保种, 官种">
          <datalist id="batch-tag-choices">${tags.slice(0, 80).map(t => `<option value="${esc(t)}"></option>`).join('')}</datalist>
        </label>
        <label id="batch-tags-old-wrap" class="hidden">原标签
          <input name="old_tag" list="batch-tag-choices" placeholder="要被替换的标签">
        </label>
        <label id="batch-tags-new-wrap" class="hidden">新标签
          <input name="new_tag" list="batch-tag-choices" placeholder="替换后的新标签">
        </label>
        <label class="wide">同时修改分类（仅 qBittorrent；留空则不改动）
          <input name="category" list="batch-cat-choices" placeholder="不修改请留空">
          <datalist id="batch-cat-choices">${categories.map(c => `<option value="${esc(c)}"></option>`).join('')}</datalist>
        </label>
      </div>
      <p id="batch-tags-error" class="form-error" role="alert"></p>
      <div class="actions">
        <button type="submit" class="button primary">应用到下载器</button>
      </div>
    </form>
  `, 'torrent-action-dialog');

  const form = $('#batch-tags-form');
  const syncMode = () => {
    const isReplace = form.elements.action.value === 'replace';
    $('#batch-tags-list-wrap')?.classList.toggle('hidden', isReplace);
    $('#batch-tags-old-wrap')?.classList.toggle('hidden', !isReplace);
    $('#batch-tags-new-wrap')?.classList.toggle('hidden', !isReplace);
  };
  syncMode();
  on('#batch-tags-form select[name=action]', 'change', syncMode);

  const submit = dialogAction('#batch-tags-form', async session => {
    const action = form.elements.action.value;
    const tagList = splitTagInput(form.elements.tags.value);
    const oldTag = form.elements.old_tag.value.trim();
    const newTag = form.elements.new_tag.value.trim();
    const rawCat = form.elements.category.value;
    const category = rawCat.trim() ? rawCat.trim() : null;
    if (action === 'replace' && (!oldTag || !newTag)) {
      if (session.current()) $('#batch-tags-error').textContent = '请同时填写原标签和新标签。';
      return;
    }
    if (action !== 'replace' && action !== 'set' && !tagList.length && category === null) {
      if (session.current()) $('#batch-tags-error').textContent = '请填写要操作的标签或分类。';
      return;
    }
    try {
      const res = await api('torrents/tags', {
        hashes, resource_ids: resourceIds, action,
        tags: tagList, old_tag: oldTag, new_tag: newTag, category,
      });
      session.close();
      toast(`已更新 ${res.updated} / ${res.tasks} 个任务的标签或分类。`);
      await reload();
    } catch (error) {
      if (session.current()) $('#batch-tags-error').textContent = error.message;
      else toast('修改标签失败：' + error.message);
    }
  }, 'batch-tags');
  on('#batch-tags-form', 'submit', e => { e.preventDefault(); return submit(); });
}

function openBatchTrackersModal({ hashes = [], resourceIds = [], siteId = '', defaultFind = '', title = '批量修改 Tracker' } = {}) {
  if (busy) throw Error('请等待当前操作结束');
  if (!hashes.length && !resourceIds.length && !siteId) throw Error('请先选择任务、资源或站点');
  const scopeText = siteId ? `目标站点：${siteName(siteId)}` : resourceIds.length ? `已选 ${resourceIds.length} 份资源` : `已选 ${hashes.length} 个任务`;
  modal(title, `
    <p class="muted">${esc(scopeText)}。替换操作在后端与下载器之间直接执行，完整 Tracker 地址和 passkey 不会回传页面。</p>
    <form id="batch-trackers-form">
      <div class="form-grid">
        <label class="wide">操作方式
          <select name="action">
            <option value="replace">替换 Tracker 域名或片段（保留原有 passkey）</option>
            <option value="add">追加新的 Tracker 地址</option>
          </select>
        </label>
        <label class="wide" id="batch-tr-find-wrap">查找内容（例如旧域名）
          <input name="find" value="${esc(defaultFind)}" placeholder="例如：old.tracker.example">
        </label>
        <label class="wide" id="batch-tr-replace-wrap">替换为（例如新域名）
          <input name="replace" placeholder="例如：new.tracker.example">
        </label>
        <label class="wide hidden" id="batch-tr-urls-wrap">要追加的 Tracker 地址（每行一条）
          <textarea name="urls" rows="3" placeholder="https://tracker.example/announce?passkey=..."></textarea>
        </label>
      </div>
      <p id="batch-trackers-error" class="form-error" role="alert"></p>
      <div class="actions">
        <button type="submit" class="button primary">执行批量修改</button>
      </div>
    </form>
  `, 'torrent-action-dialog');

  const form = $('#batch-trackers-form');
  const syncMode = () => {
    const isAdd = form.elements.action.value === 'add';
    $('#batch-tr-find-wrap')?.classList.toggle('hidden', isAdd);
    $('#batch-tr-replace-wrap')?.classList.toggle('hidden', isAdd);
    $('#batch-tr-urls-wrap')?.classList.toggle('hidden', !isAdd);
  };
  syncMode();
  on('#batch-trackers-form select[name=action]', 'change', syncMode);

  const submit = dialogAction('#batch-trackers-form', async session => {
    const action = form.elements.action.value;
    const find = form.elements.find.value.trim();
    const replace = form.elements.replace.value.trim();
    const urls = String(form.elements.urls.value || '').split(/\r?\n/).map(s => s.trim()).filter(Boolean);
    if (action === 'replace' && (!find || !replace || find === replace)) {
      if (session.current()) $('#batch-trackers-error').textContent = '请填写不同的查找内容与替换内容。';
      return;
    }
    if (action === 'add' && !urls.length) {
      if (session.current()) $('#batch-trackers-error').textContent = '请填写至少一个 Tracker 地址。';
      return;
    }
    try {
      const res = await api('torrents/trackers', {
        hashes, resource_ids: resourceIds, site_id: siteId, action, find, replace, urls,
      });
      session.close();
      toast(`已修改 ${res.updated_tasks} 个任务、共 ${res.updated_trackers} 条 Tracker。`);
      await reload();
    } catch (error) {
      if (session.current()) $('#batch-trackers-error').textContent = error.message;
      else toast('修改 Tracker 失败：' + error.message);
    }
  }, 'batch-trackers');
  on('#batch-trackers-form', 'submit', e => { e.preventDefault(); return submit(); });
}

function openBatchMoveModal({ hashes = [], resourceIds = [], defaultDir = '', title = '移动种子与文件到其他目录' } = {}) {
  if (busy) throw Error('请等待当前操作结束');
  if (!hashes.length && !resourceIds.length) throw Error('请先选择任务或资源');
  const dirs = [...new Set([...(data?.discovered_roots || []), ...(data?.roots || []), ...(scopeInfo?.roots || [])])].slice(0, 60);
  const scopeText = resourceIds.length ? `已选 ${resourceIds.length} 份资源` : `已选 ${hashes.length} 个任务`;
  modal(title, `
    <p class="muted">${esc(scopeText)}。请填写<strong>下载器视角</strong>的绝对目标目录；下载器会同步更新种子指向目录，保持继续做种。</p>
    <form id="batch-move-form">
      <div class="form-grid">
        <label class="wide">目标保存目录（下载器路径）
          <input name="location" list="batch-move-dirs" value="${esc(defaultDir)}" required placeholder="例如：/downloads/movies 或 D:\\Downloads\\Movies">
          <datalist id="batch-move-dirs">${dirs.map(d => `<option value="${esc(d)}"></option>`).join('')}</datalist>
        </label>
      </div>
      <label class="switch-label"><input name="include_shared" type="checkbox" checked>自动联动移动共用同一文件的全部辅种任务（强烈推荐，防止其他站点红种）</label>
      <label class="switch-label"><input name="move_files" type="checkbox" checked>同时由下载器移动磁盘文件（取消勾选仅对 Transmission 生效：只改指向目录、不搬文件）</label>
      <p id="batch-move-error" class="form-error" role="alert"></p>
      <div class="actions">
        <button type="submit" class="button primary">开始移动</button>
      </div>
    </form>
  `, 'torrent-action-dialog');

  const form = $('#batch-move-form');
  const submit = dialogAction('#batch-move-form', async session => {
    const location = form.elements.location.value.trim();
    if (!location) {
      if (session.current()) $('#batch-move-error').textContent = '请填写目标保存目录。';
      return;
    }
    try {
      const res = await api('torrents/move', {
        hashes,
        resource_ids: resourceIds,
        location,
        include_shared: form.elements.include_shared.checked,
        move_files: form.elements.move_files.checked,
      });
      session.close();
      toast(`已提交移动 ${res.moved} 个任务${res.expanded_shared ? `（含自动联动的 ${res.expanded_shared} 个辅种任务）` : ''}到 ${res.location}。`);
      await reload();
    } catch (error) {
      if (session.current()) $('#batch-move-error').textContent = error.message;
      else toast('移动目录失败：' + error.message);
    }
  }, 'batch-move');
  on('#batch-move-form', 'submit', e => { e.preventDefault(); return submit(); });
}

function bindDialogBackdropClose() {
  for (const dlg of $$('dialog')) {
    let downOutside = false;
    const isOutside = e => {
      if (e.clientX === 0 && e.clientY === 0) return false;
      if (dlg.contains(document.activeElement) && document.activeElement?.tagName === 'SELECT') return false;
      const rect = dlg.getBoundingClientRect();
      return e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom;
    };
    dlg.addEventListener('pointerdown', e => { downOutside = e.target === dlg && isOutside(e); });
    dlg.addEventListener('click', e => {
      if (downOutside && e.target === dlg && isOutside(e)) dlg.close();
      downOutside = false;
    });
  }
}

async function openAutoTagSitesModal() {
  if (busy) { toast('请等待当前操作结束。'); return; }
  const preview = await api('torrents/auto-tag-sites', { dry_run: true });
  if (!preview.tasks_to_tag) {
    toast('所有已识别站点的任务均已带有对应站点标签，无需补打。');
    return;
  }
  const items = Object.entries(preview.by_site || {}).slice(0, 30)
    .map(([name, cnt]) => `<span class="tag">${esc(name)} · ${number(cnt)}</span>`).join(' ');
  modal('按已识别站点补打标签', `
    <p class="muted">将为 <strong>${number(preview.tasks_to_tag)}</strong> 条任务记录补打所属已识别站点名标签（涉及 ${number(preview.sites)} 个站点），仅追加不覆盖原有标签。</p>
    <div class="qb-chips">${items}</div>
    <p id="auto-tag-error" class="form-error" role="alert"></p>
    <div class="actions">
      <button type="button" id="confirm-auto-tag-sites" class="button primary">确认写入下载器</button>
    </div>
  `, 'torrent-action-dialog');
  const session = dialogSession();
  on('#confirm-auto-tag-sites', 'click', async () => {
    const btn = $('#confirm-auto-tag-sites');
    btn.disabled = true;
    try {
      const res = await api('torrents/auto-tag-sites', { dry_run: false });
      if (session.current()) session.close();
      toast(`已为 ${number(res.sites)} 个站点补打标签（${number(res.tagged)} 次写入）。`);
      await reload();
    } catch (error) {
      btn.disabled = false;
      if (session.current()) $('#auto-tag-error').textContent = error.message;
      else toast('补打标签失败：' + error.message);
    }
  });
}

function bindTorrentActions() {
  bindDialogBackdropClose();
  if ($('#add-torrent-button')) on('#add-torrent-button', 'click', openAddTorrentModal);
  if ($('#auto-tag-sites-button')) on('#auto-tag-sites-button', 'click', openAutoTagSitesModal);
  if ($('#cross-batch-move')) on('#cross-batch-move', 'click', () => openBatchMoveModal({ resourceIds: [...crossSelected] }));
  if ($('#cross-batch-tags')) on('#cross-batch-tags', 'click', () => openBatchTagsModal({ resourceIds: [...crossSelected] }));
  if ($('#cross-batch-trackers')) on('#cross-batch-trackers', 'click', () => openBatchTrackersModal({ resourceIds: [...crossSelected] }));
  on('body', 'click', e => {
    const taskTags = e.target.closest('[data-task-tags]');
    if (taskTags) { openBatchTagsModal({ hashes: [taskTags.dataset.taskTags], title: '修改任务标签与分类' }); return; }
    const taskMove = e.target.closest('[data-task-move]');
    if (taskMove) {
      const t = data?.tasks?.find(x => x.hash === taskMove.dataset.taskMove);
      openBatchMoveModal({ hashes: [taskMove.dataset.taskMove], defaultDir: t?.save_path || '', title: '移动任务与文件到其他目录' });
      return;
    }
    const siteTrackers = e.target.closest('[data-site-trackers]');
    if (siteTrackers) {
      const sid = siteTrackers.dataset.siteTrackers;
      const site = data?.sites?.find(s => s.id === sid);
      openBatchTrackersModal({ siteId: sid, defaultFind: site?.hosts?.[0] || '', title: `批量修改 ${site?.name || sid} 的 Tracker` });
    }
  });
}
