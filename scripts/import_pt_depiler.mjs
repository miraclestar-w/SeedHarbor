// Extract literal metadata without executing any upstream site code.
// npm install --prefix .local/site-parser --ignore-scripts @babel/parser
// node scripts/import_pt_depiler.mjs .local/PT-depiler
import fs from 'node:fs';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const { parse } = require('../.local/site-parser/node_modules/@babel/parser');
const repo = path.resolve(process.argv[2] || '.local/PT-depiler');
const definitions = path.join(repo, 'src/packages/site/definitions');
const fields = new Set(['id','name','aka','type','urls','legacyUrls','trackerUrls','favicon']);
function literal(node) {
  if (node.type === 'StringLiteral') return node.value;
  if (node.type === 'ArrayExpression') return node.elements.map(literal);
  throw new Error(`Non-literal metadata: ${node.type}`);
}
function restore(url) {
  return url.startsWith('uggc') ? url.replace(/[a-zA-Z]/g, c => String.fromCharCode(c.charCodeAt(0)+(c.toLowerCase()<='m'?13:-13))) : url;
}
const sites = [];
const iconDirectory = path.resolve('qbclean/static/site-icons');
fs.mkdirSync(iconDirectory, {recursive:true});
for (const file of fs.readdirSync(definitions).filter(f=>f.endsWith('.ts')).sort()) {
  const ast = parse(fs.readFileSync(path.join(definitions, file), 'utf8'), {sourceType:'module',plugins:['typescript']});
  const decl = ast.program.body.flatMap(n=>n.type==='ExportNamedDeclaration' ? n.declaration?.declarations||[] : []).find(d=>d.id.name==='siteMetadata');
  let object = decl?.init;
  while (object && ['TSAsExpression','TSSatisfiesExpression'].includes(object.type)) object = object.expression;
  if (!object || object.type !== 'ObjectExpression') throw new Error(`Missing literal metadata: ${file}`);
  const entry = {};
  for (const p of object.properties) {
    const key = p.key?.name || p.key?.value;
    if (p.type==='ObjectProperty' && fields.has(key)) entry[key] = literal(p.value);
  }
  if (!entry.id || !entry.name || !entry.type || !entry.urls?.length) throw new Error(`Incomplete metadata: ${file}`);
  if (entry.type !== 'private') continue;
  for (const key of ['urls','legacyUrls','trackerUrls']) entry[key] = (entry[key]||[]).map(restore);
  const candidates = [entry.favicon?.startsWith('./') ? entry.favicon.slice(2) : '', ...['png','ico','svg','jpg'].map(ext=>`${entry.id}.${ext}`)].filter(Boolean);
  for (const name of candidates) {
    if (name !== path.basename(name)) throw new Error('Unsafe icon path');
    const original = path.join(repo,'public/icons/site',name);
    if (fs.existsSync(original)) {
      const target = entry.id + path.extname(name).toLowerCase();
      fs.copyFileSync(original,path.join(iconDirectory,target));
      entry.icon = '/static/site-icons/' + target;
      break;
    }
  }
  delete entry.favicon;
  sites.push(entry);
}
const output = path.resolve('qbclean/data');
fs.mkdirSync(output, {recursive:true});
const data = {source:'https://github.com/pt-plugins/PT-depiler',revision:execFileSync('git',['-C',repo,'rev-parse','HEAD'],{encoding:'utf8'}).trim(),license:'MIT',sites};
fs.writeFileSync(path.join(output,'pt-depiler.json'),JSON.stringify(data,null,2)+'\n');
fs.copyFileSync(path.join(repo,'LICENSE'),path.join(output,'PT-depiler-LICENSE'));
console.log(`Imported ${sites.length} private site definitions at ${data.revision}`);
