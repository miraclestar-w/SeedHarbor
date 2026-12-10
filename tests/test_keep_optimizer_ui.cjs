'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');

function loadOptimizer() {
  const src = fs.readFileSync(path.join(ROOT, 'qbclean/static/keep-optimizer.js'), 'utf8');
  const ctx = vm.createContext({
    bytes: (n) => `${(Number(n) / 1073741824).toFixed(1)} GiB`,
    Math, Number, Set, Map, Object, Array, Date, Boolean, String,
  });
  vm.runInContext(src, ctx);
  return ctx;
}

const GIB = 1073741824;

function makeSite(id, name, aTotal, b0 = 120, l = 300) {
  return {
    id,
    name,
    bonus: {
      a_total: aTotal,
      rule: { b0, l, a_shift: 0, b_offset: 0 },
    },
  };
}

test('index.html wires Kept-Site Optimize tab, Tabulator host, and action menus', () => {
  const html = fs.readFileSync(path.join(ROOT, 'qbclean/static/index.html'), 'utf8');
  assert.match(html, /\/static\/keep-optimizer\.js/);
  assert.match(html, /id="cross-mode-tabs"/);
  assert.match(html, /id="cross-tab-exclude-badge"/);
  assert.match(html, /id="cross-tab-optimize-badge"/);
  assert.match(html, /id="cross-picker-title"/);
  assert.match(html, /id="opt-resource-table"/);
  assert.match(html, /class="action-menu/);
  assert.match(html, /id="opt-apply-recommended"/);
});

test('evaluateKeptResources strictly ignores unselected sites when scoring', () => {
  const { evaluateKeptResources } = loadOptimizer();
  const now = 1_800_000_000;
  const sites = [
    makeSite('s1', 'M-Team', 4000, 50, 300),
    makeSite('s2', 'CHDBits', 5000, 120, 300),
    makeSite('s3', 'UnselectedSite', 1000, 100, 300),
  ];

  // Resource A: only in s1 (low A/GiB, 0 upload, 60d idle), ALSO in unselected s3 with huge bonus & upload
  const resA = {
    id: 'res-a',
    title: 'Low on kept, high on unselected',
    sites: ['s1', 's3'],
    task_count: 2,
    allocated: 60 * GIB,
    estimated_reclaim: 60 * GIB,
    retained_by_hardlinks: 0,
    selectable: true,
    eligible: true,
    search: 'low on kept',
    members: [
      {
        hash: 'h1',
        sites: ['s1'],
        uploaded: 0,
        last_activity: now - 60 * 86400,
        seeding_time: 90 * 86400,
        anomalies: [],
        bonus: { s1: { active: true, a_value: 18, marginal_b: 0.02, is_official: false, seeders: 40 } },
      },
      {
        hash: 'h2',
        sites: ['s3'],
        uploaded: 500 * GIB,
        last_activity: now - 3600,
        seeding_time: 90 * 86400,
        anomalies: [],
        bonus: { s3: { active: true, a_value: 300, marginal_b: 5.0, is_official: true, seeders: 2 } },
      },
    ],
  };

  // Resource B: in BOTH selected sites s1 + s2, official, high A/GiB, active upload
  const resB = {
    id: 'res-b',
    title: 'High value across both kept sites',
    sites: ['s1', 's2'],
    task_count: 2,
    allocated: 20 * GIB,
    estimated_reclaim: 20 * GIB,
    retained_by_hardlinks: 0,
    selectable: true,
    eligible: true,
    search: 'high value',
    members: [
      {
        hash: 'h3',
        sites: ['s1'],
        uploaded: 50 * GIB,
        last_activity: now - 86400,
        seeding_time: 90 * 86400,
        anomalies: [],
        bonus: { s1: { active: true, a_value: 35, marginal_b: 0.8, is_official: true, seeders: 6 } },
      },
      {
        hash: 'h4',
        sites: ['s2'],
        uploaded: 30 * GIB,
        last_activity: now - 86400,
        seeding_time: 90 * 86400,
        anomalies: [],
        bonus: { s2: { active: true, a_value: 40, marginal_b: 1.0, is_official: false, seeders: 8 } },
      },
    ],
  };

  const evaluated = evaluateKeptResources([resA, resB], new Set(['s1', 's2']), sites, { now });
  assert.equal(evaluated.length, 2);
  // resA must be ranked first (lowest keep value) despite huge s3 metrics
  assert.equal(evaluated[0].id, 'res-a');
  assert.equal(evaluated[0].keptSiteCount, 1);
  assert.equal(evaluated[0].keptUploaded, 0);
  assert.equal(evaluated[0].keptOfficial, false);
  assert.equal(evaluated[0].tier, 'clean');

  // resB must be recommended to keep
  assert.equal(evaluated[1].id, 'res-b');
  assert.equal(evaluated[1].keptSiteCount, 2);
  assert.equal(evaluated[1].tier, 'keep');
  assert.ok(evaluated[1].valueScore >= 65);
});

test('anomaly ranks first, rare official and external hardlinks are protected', () => {
  const { evaluateKeptResources } = loadOptimizer();
  const now = 1_800_000_000;
  const sites = [makeSite('s1', 'M-Team', 4000, 50, 300)];

  const mk = (id, extra) => ({
    id,
    title: id,
    sites: ['s1'],
    task_count: 1,
    allocated: 40 * GIB,
    estimated_reclaim: 40 * GIB,
    retained_by_hardlinks: 0,
    selectable: true,
    eligible: true,
    search: id,
    members: [{
      hash: id,
      sites: ['s1'],
      uploaded: 0,
      last_activity: now - 40 * 86400,
      seeding_time: 60 * 86400,
      anomalies: [],
      bonus: { s1: { active: true, a_value: 10, marginal_b: 0.01, is_official: false, seeders: 20 } },
    }],
    ...extra,
  });

  const red = mk('red', {
    members: [{
      hash: 'red', sites: ['s1'], uploaded: 0, last_activity: now - 40 * 86400, seeding_time: 60 * 86400,
      anomalies: ['tracker_error'], bonus: { s1: { active: false, a_value: 0, marginal_b: 0, is_official: false, seeders: 0 } },
    }],
  });
  const rare = mk('rare', {
    members: [{
      hash: 'rare', sites: ['s1'], uploaded: 0, last_activity: now - 40 * 86400, seeding_time: 60 * 86400,
      anomalies: [], bonus: { s1: { active: true, a_value: 20, marginal_b: 0.1, is_official: true, seeders: 2 } },
    }],
  });
  const hardlinked = mk('hardlinked', { estimated_reclaim: 0, retained_by_hardlinks: 40 * GIB });

  const evaluated = evaluateKeptResources([rare, hardlinked, red], new Set(['s1']), sites, { now, protectRareOfficial: true });
  assert.equal(evaluated[0].id, 'red');
  assert.equal(evaluated[0].tier, 'anomaly');
  assert.equal(evaluated[0].cleanable, true);

  const byId = Object.fromEntries(evaluated.map((x) => [x.id, x]));
  assert.equal(byId.rare.cleanable, false);
  assert.equal(byId.rare.tier, 'protected');
  assert.equal(byId.hardlinked.cleanable, false);
  assert.equal(byId.hardlinked.tier, 'protected');
});

test('simulateOptimalCleanup stops at bonus guardrail in optimal mode and meets target in target mode', () => {
  const { evaluateKeptResources, simulateOptimalCleanup } = loadOptimizer();
  const now = 1_800_000_000;
  // Site at A=1500, L=300, B0=120 -> saturation ~87.4%
  const sites = [makeSite('s1', 'CHDBits', 1500, 120, 300)];

  const resources = [];
  for (let i = 0; i < 6; i++) {
    resources.push({
      id: `r-${i}`,
      title: `Low torrent ${i}`,
      sites: ['s1'],
      task_count: 1,
      allocated: 100 * GIB,
      estimated_reclaim: 100 * GIB,
      retained_by_hardlinks: 0,
      selectable: true,
      eligible: true,
      search: `low ${i}`,
      members: [{
        hash: `h-${i}`,
        sites: ['s1'],
        uploaded: 0,
        last_activity: now - 60 * 86400,
        seeding_time: 90 * 86400,
        anomalies: [],
        // Each removes 250 A; removing 2 drops A from 1500 -> 1000 (below 85% sat!)
        bonus: { s1: { active: true, a_value: 250, marginal_b: 0.4, is_official: false, seeders: 30 } },
      }],
    });
  }

  const evaluated = evaluateKeptResources(resources, new Set(['s1']), sites, { now });
  const optimal = simulateOptimalCleanup(evaluated, new Set(['s1']), sites, { mode: 'optimal', maxLossPct: 5 });
  assert.ok(optimal.recommendedCount < resources.length, 'optimal mode should stop before draining site');
  assert.ok(optimal.perSiteImpact[0].dropPct <= 5.01, 'optimal mode must respect 5% bonus drop guardrail');

  const target = simulateOptimalCleanup(evaluated, new Set(['s1']), sites, { mode: 'target', targetGiB: 300 });
  assert.equal(target.recommendedCount, 3);
  assert.equal(target.totalReclaimBytes, 300 * GIB);
  assert.equal(target.keptRemovedTasks, 3);
  assert.equal(target.allRemovedTasks, 3);
  assert.equal(target.perSiteImpact[0].removedTasks, 3);
  assert.equal(target.perSiteImpact[0].removedBytes, 300 * GIB);
});

test('single-site evaluation redistributes reuse weight to bonus and upload and caches results', () => {
  const { getCachedEvaluation } = loadOptimizer();
  const now = 1_800_000_000;
  const sites = [makeSite('s1', 'M-Team', 4000, 50, 300)];
  const resources = [{
    id: 'single-1',
    title: 'Single site torrent',
    sites: ['s1'],
    task_count: 1,
    allocated: 20 * GIB,
    estimated_reclaim: 20 * GIB,
    retained_by_hardlinks: 0,
    selectable: true,
    eligible: true,
    search: 'single site torrent',
    members: [{
      hash: 'h1', sites: ['s1'], size: 20 * GIB, uploaded: 40 * GIB,
      last_activity: now - 86400, seeding_time: 60 * 86400, anomalies: [],
      bonus: { s1: { active: true, a_value: 30, marginal_b: 0.4, is_official: false, seeders: 10 } },
    }],
  }];
  const first = getCachedEvaluation(resources, new Set(['s1']), sites, now);
  const second = getCachedEvaluation(resources, new Set(['s1']), sites, now);
  assert.equal(first, second, 'identical inputs should hit memoization cache');
  assert.equal(first[0].scoreBreakdown.weights.reuseMax, 0);
  assert.equal(first[0].scoreBreakdown.weights.bonusMax, 53);
  assert.equal(first[0].scoreBreakdown.weights.uploadMax, 27);
  assert.equal(first[0].scoreBreakdown.weights.sizeMax, 20);
});

test('custom scoring weights normalize cleanly and change ranking', () => {
  const { evaluateKeptResources } = loadOptimizer();
  const now = 1_800_000_000;
  const sites = [makeSite('s1', 'M-Team', 4000, 50, 300), makeSite('s2', 'CHDBits', 5000, 120, 300)];
  const highBonus = {
    id: 'hb', title: 'High Bonus 1 Site', sites: ['s1'], task_count: 1,
    allocated: 20 * GIB, estimated_reclaim: 20 * GIB, retained_by_hardlinks: 0,
    selectable: true, eligible: true, search: 'hb',
    members: [{
      hash: 'h1', sites: ['s1'], size: 20 * GIB, uploaded: 0,
      last_activity: now - 90 * 86400, seeding_time: 90 * 86400, anomalies: [],
      bonus: { s1: { active: true, a_value: 50, marginal_b: 1.0, is_official: true, seeders: 10 } },
    }],
  };
  const highUpload = {
    id: 'hu', title: 'High Upload 2 Sites', sites: ['s1', 's2'], task_count: 2,
    allocated: 20 * GIB, estimated_reclaim: 20 * GIB, retained_by_hardlinks: 0,
    selectable: true, eligible: true, search: 'hu',
    members: [
      { hash: 'h2', sites: ['s1'], size: 20 * GIB, uploaded: 80 * GIB, last_activity: now - 3600, seeding_time: 90 * 86400, anomalies: [], bonus: { s1: { active: true, a_value: 2, marginal_b: 0.01, is_official: false, seeders: 40 } } },
      { hash: 'h3', sites: ['s2'], size: 20 * GIB, uploaded: 80 * GIB, last_activity: now - 3600, seeding_time: 90 * 86400, anomalies: [], bonus: { s2: { active: true, a_value: 2, marginal_b: 0.01, is_official: false, seeders: 40 } } },
    ],
  };
  const bonusFirst = evaluateKeptResources([highBonus, highUpload], new Set(['s1', 's2']), sites, { now, weights: { bonus: 90, reuse: 0, upload: 5, size: 5 } });
  const uploadFirst = evaluateKeptResources([highBonus, highUpload], new Set(['s1', 's2']), sites, { now, weights: { bonus: 5, reuse: 45, upload: 45, size: 5 } });
  assert.ok(bonusFirst.find(x => x.id === 'hb').valueScore > bonusFirst.find(x => x.id === 'hu').valueScore);
  assert.ok(uploadFirst.find(x => x.id === 'hu').valueScore > uploadFirst.find(x => x.id === 'hb').valueScore);
});
