const assert = require('node:assert/strict');
const test = require('node:test');
const vm = require('node:vm');
const fs = require('node:fs');

function harness() {
  const elements = new Map();
  function node(selector) {
    if (!elements.has(selector)) elements.set(selector, {classList:{toggle(){}}, value:''});
    return elements.get(selector);
  }
  const context = vm.createContext({
    URL, window:{addEventListener(){}}, document:{querySelector:node,querySelectorAll:()=>[]},
    stationProfiles:{}, setTimeout(){}, clearTimeout(){}
  });
  const app = fs.readFileSync('qbclean/static/app.js','utf8');
  vm.runInContext(app.slice(0,app.indexOf("on('nav'")),context);
  vm.runInContext(fs.readFileSync('qbclean/static/site-manager.js','utf8'),context);
  return {node, run:source => vm.runInContext(source,context)};
}

test('directory searches original names, aliases, domain, ID and user annotations', () => {
  const h = harness();
  h.run(`const entry={site_id:'ptd:alpha',name:'My Site',category:'电影',note:'观察'};
    const source={name:'Example',aka:['别名'],hosts:['a.example']};`);
  for (const term of ['MY SITE','id:Alpha','电影','观察','example','别名','a.example']) {
    assert.equal(h.run(`directoryMatches(entry,${JSON.stringify(term)},source)`),true);
  }
  assert.equal(h.run("directoryMatches(entry,'id:example',source)"),false);
});

test('shortcuts respect disabled sites, escape names and preserve order', () => {
  const h = harness();
  h.run(`stationProfiles.directory={sites:[
    {name:'Second',enabled:false,homepage:'https://second.example/'},
    {name:'Third',enabled:true,homepage:'https://third.example/'},
    {name:'<First>',enabled:true,homepage:'javascript:bad()'}
  ]};renderSiteShortcuts();`);
  const html = h.node('#site-shortcuts').innerHTML;
  assert.match(html,/third\.example.*&lt;First&gt;/);
  assert.doesNotMatch(html,/Second|javascript:|<First>/);
});

test('directory write conflicts preserve local revision and release pending controls', async () => {
  const h = harness();
  await h.run(`directory={revision:'old',sites:[]};
    api=async (path, body)=>{
      if(path!=='site-manager'||body.revision!=='old')throw Error('unexpected body');
      throw Error('conflict');
    };
    saveDirectory([{name:'X'}])`);
  assert.equal(h.node('#directory-info').textContent,'conflict');
  assert.equal(h.node('#directory-list').inert,false);
  assert.equal(h.run('directory.revision'),'old');
  assert.equal(h.run('directory.sites.length'),0);
});

test('directory rows open station tasks and disable reordering in filtered lists', () => {
  const h = harness();
  const html = h.run(`directoryRow({site_id:'ptd:alpha',name:'A',enabled:true},{count:4},1,3,false)`);
  assert.match(html,/data-site-tasks="ptd:alpha"/);
  assert.match(html,/data-action="up"[^>]+disabled/);
  assert.match(html,/data-action="down"[^>]+disabled/);
});
