const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function transferPage(endpoints = {}) {
  const nodes = {};
  const submissions = [];
  const previews = [];
  const timers = [];
  const rules = [];
  const requests = [];
  const pathTimers = [];
  const window = {};
  for (const id of ['search-input', 'preview-btn', 'execute-btn', 'preview-box', 'preview-summary',
                    'preview-tbody', 'select-ready', 'clear-select', 'selection-info',
                    'select-all', 'preview-pages', 'report-pages', 'report-search', 'report-filter',
                    'report-count', 'path-rules', 'switch-mode', 'strategy-info',
                    'retry', 'cleanup-source-btn', 'cleanup-failed-btn',
                    'report-box', 'report-summary', 'report-tbody', 'progress-text', 'cancel-btn']) {
    nodes['#transfer-' + id] = {
      children: [],
      dataset: {},
      value: id === 'report-filter' ? 'all' : '',
      insertBefore(row, next) {
        const list = this.children;
        row.remove = () => list.splice(list.indexOf(row), 1);
        list.splice(next ? list.indexOf(next) : list.length, 0, row);
      },
      replaceChildren() { this.children = []; },
      classList: {
        toggle(key, enabled) { this[key] = enabled; },
        add(key) { this[key] = true; },
        remove(key) { this[key] = false; },
      },
      set innerHTML(value) { this.html = value; this.replaceChildren(); },
      get innerHTML() { return this.html; },
      querySelector(key) {
        if (id.endsWith('-pages')) return this[key] ??= {};
        return null;
      },
      querySelectorAll() { return []; },
      addEventListener(name, fn) { this[name] = fn; },
    };
  }
  const document = {
    createElement: () => ({ addEventListener(name, fn) { this[name] = fn; } }),
    querySelector: key => nodes[key] || null,
    querySelectorAll: key => key === '#transfer-path-rules .transfer-rule-row' ? rules : [],
    addEventListener: (event, fn) => fn(),
  };
  const api = async (url, args) => {
    requests.push({ url, args });
    if (url === 'transfer/endpoints') return endpoints;
    if (url === 'transfer/cleanup-failed') return { removed: args.hashes.length };
    if (url === 'job') return { kind: 'transfer', status: 'running', done: 3, total: 7, ...endpoints.job };
    if (url === 'transfer/preview') return new Promise(resolve => previews.push(resolve));
    if (url === 'transfer/execute') {
      submissions.push(args.hashes);
      throw Error('Simulated request, keep the page open');
    }
  };
  const source = fs.readFileSync(path.join(__dirname, '../qbclean/static/transfer-notify.js'), 'utf8');
  vm.runInNewContext(source, {
    document, window, api, PAGE_SIZE: 75,
    setInterval(fn) { return timers.push(fn); },
    clearInterval() {},
    setTimeout(fn, ms) { if (ms === 300) return pathTimers.push(fn); },
    clearTimeout(id) { if (id) pathTimers[id - 1] = null; },
  });
  return { previews, submissions, timers, requests, rules, pathTimers, enter: window.onEnterTransferPage,
           node: id => nodes['#transfer-' + id] };
}

test('returning to a running transfer resumes polling without a second preview', async () => {
  const { enter, timers, previews, node } = transferPage({ running: true });
  await enter();
  assert.equal(previews.length, 0);
  assert.equal(timers.length, 1);
  await timers[0]();
  assert.match(node('progress-text').textContent, /3\/7/);
  assert.equal(node('execute-btn').disabled, true);
});

test('recovery selects only pending source tasks still eligible after a live preview', async () => {
  const route = { source_id: 'qb', target_id: 'transmission' };
  const { enter, previews, submissions, node } = transferPage({
    sources: [{}], targets: [{}],
    last_report: { ...route, interrupted: true, pending_source_hashes: ['pending', 'both', 'missing'] },
  });
  const loading = enter();
  await new Promise(resolve => setImmediate(resolve));
  previews.shift()({ ...route, items: [
    { hash: 'pending', status: 'ready' },
    { hash: 'both', status: 'skip_exists' },
    { hash: 'unrelated', status: 'ready' },
  ] });
  await loading;
  assert.equal(node('execute-btn').disabled, true);
  assert.equal(node('retry').classList.hidden, false);
  node('retry').onclick();
  await node('execute-btn').click();
  assert.deepEqual([...submissions[0]], ['pending']);
});

test('cancelling a transfer invalidates previous selections and waits for a fresh retry list', async () => {
  const route = { source_id: 'qb', target_id: 'transmission' };
  const endpoints = { sources: [{}], targets: [{}] };
  const { enter, timers, previews, node, submissions } = transferPage(endpoints);
  const loading = enter();
  await new Promise(resolve => setImmediate(resolve));
  const items = ['both', 'retry', 'unrelated'].map(hash => ({ hash, status: 'ready' }));
  previews.shift()({ ...route, items });
  await loading;
  node('select-ready').click();
  assert.equal(node('execute-btn').disabled, false);
  endpoints.running = true;
  endpoints.job = { cancelling: true };
  await enter();
  await timers[0]();
  assert.equal(node('cancel-btn').disabled, true);

  endpoints.running = false;
  endpoints.job = { status: 'cancelled' };
  endpoints.last_report = { ...route, cancelled: true, pending_source_hashes: ['both', 'retry'] };
  await timers[0]();
  assert.equal(node('retry').classList.hidden, true);
  assert.equal(node('execute-btn').disabled, true);
  previews.shift()({ ...route, items: [{ hash: 'both', status: 'skip_exists' }, ...items.slice(1)] });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(node('execute-btn').disabled, true);
  node('retry').onclick();
  await node('execute-btn').click();
  assert.deepEqual([...submissions[0]], ['retry']);
});

test('only selected search matches are submitted and manual selection survives refresh', async () => {
  const { previews, submissions, node } = transferPage();
  const items = Array.from({ length: 500 }, (_, i) => ({
    hash: i.toString(16).padStart(40, '0'), name: 'film' + i, status: 'ready',
  }));
  const reload = async () => {
    const loading = node('preview-btn').click();
    previews.shift()({ items });
    await loading;
  };
  await reload();
  assert.equal(node('execute-btn').disabled, true);
  node('select-ready').click();
  node('search-input').input({ target: { value: 'film426' } });
  assert.match(node('selection-info').textContent, /499/);
  await node('execute-btn').click();
  assert.deepEqual([...submissions[0]], [items[426].hash]);
  node('select-ready').click();
  node('search-input').input({ target: { value: '' } });
  await reload();
  await node('execute-btn').click();
  assert.deepEqual([...submissions[1]], [items[426].hash]);
  node('clear-select').click();
  await reload();
  assert.equal(node('execute-btn').disabled, true);
});

test('stale previews cannot replace a newer selection', async () => {
  const { previews, submissions, node } = transferPage();
  const first = node('preview-btn').click();
  const last = node('preview-btn').click();
  assert.equal(node('execute-btn').disabled, true);
  previews[1]({ items: [{ hash: 'new', status: 'ready' }] });
  await last;
  node('select-ready').click();
  previews[0]({ items: [{ hash: 'old', status: 'ready' }] });
  await first;
  await node('execute-btn').click();
  assert.deepEqual([...submissions[0]], ['new']);
});

function step(node, direction) {
  node.click({ target: { closest: () => ({ dataset: { step: String(direction) } }) } });
}

test('page checkbox only affects that page and filtering reuses matching rows', async () => {
  const { node, previews, submissions } = transferPage();
  const items = Array.from({ length: 501 }, (_, i) => ({ name: 'film' + i, hash: String(i), status: 'ready' }));
  const loading = node('preview-btn').click();
  previews.shift()({ items });
  await loading;
  const body = node('preview-tbody');
  assert.equal(body.children.length, 75);
  assert.equal(node('execute-btn').disabled, true);
  node('select-all').change({ target: { checked: true } });
  assert.equal(node('select-all').checked, true);
  for (let n = 0; n < 6; n++) step(node('preview-pages'), 1);
  assert.equal(body.children.length, 51);
  assert.equal(node('select-all').checked, false);
  const last = body.children.at(-1);
  node('select-all').change({ target: { checked: true } });
  await node('execute-btn').click();
  assert.equal(submissions[0].length, 126);
  node('select-all').change({ target: { checked: false } });
  await node('execute-btn').click();
  assert.equal(submissions[1].length, 75);
  node('search-input').input({ target: { value: 'film500' } });
  assert.equal(body.children.length, 1);
  assert.equal(body.children[0], last);
  assert.equal(node('execute-btn').disabled, true);
});

test('rule edits immediately block execution and invalidate in-flight previews', async () => {
  const { node, previews, requests, rules, submissions, pathTimers } = transferPage();
  const items = [{ hash: 'h', status: 'ready' }];
  const first = node('preview-btn').click();
  previews.shift()({ items });
  await first;
  node('select-ready').click();
  const stale = node('preview-btn').click();
  const values = { '.transfer-rule-mode': 'replace', '.transfer-rule-src': '/demo', '.transfer-rule-dst': '/media' };
  rules.push({ querySelector: key => ({ value: values[key] }) });
  node('path-rules').input();
  previews.shift()({ items: [] });
  await stale;
  assert.equal(node('execute-btn').disabled, true);
  await node('execute-btn').click();
  assert.equal(submissions.length, 0);
  const refreshed = pathTimers.at(-1)();
  previews.shift()({ items });
  await refreshed;
  assert.equal(node('execute-btn').disabled, false);
  for (const [mode, title] of [['verify_only', '仅校验'], ['pause_source', '暂停源任务'], ['delete_source', '移除旧任务']]) {
    node('switch-mode').value = mode;
    node('switch-mode').change();
    assert.ok(node('execute-btn').textContent.includes(title));
    await node('execute-btn').click();
    assert.equal(requests.at(-1).args.switch_mode, mode);
    assert.equal(requests.at(-1).args.path_rules[0].target_prefix, '/media');
  }
});

test('report search and failure filters include results beyond row 200', async () => {
  const items = Array.from({ length: 230 }, (_, i) => ({ name: 'film' + i, hash: String(i), status: 'ok' }));
  items[222].status = 'error';
  items[229].status = 'verify_failed';
  const { node, enter, requests } = transferPage({
    last_report: { started_at: 1, items, failed_tr_hashes: ['222', '229'], paused_source_hashes: ['1'] },
  });
  await enter();
  for (let n = 0; n < 3; n++) step(node('report-pages'), 1);
  const body = node('report-tbody');
  assert.equal(body.children.length, 5);
  node('report-filter').value = 'failed';
  node('report-filter').change();
  assert.equal(body.children.length, 2);
  node('report-search').value = 'film229';
  node('report-search').input();
  assert.equal(body.children.length, 1);
  assert.match(body.children[0].innerHTML, /film229/);
  assert.equal(node('cleanup-source-btn').classList.hidden, true);
  const cleanup = node('cleanup-failed-btn');
  await cleanup.click({ currentTarget: cleanup });
  assert.equal(requests.at(-1).url, 'transfer/cleanup-failed');
  assert.deepEqual([...requests.at(-1).args.hashes], ['229']);
});
