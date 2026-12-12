// Score first-page retrieval over an authorized Capstone catalog. No tool dispatch.
import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const resources = resolve(process.argv[2] ?? '../capstone',
  'packages/capstone-agent/src/capstone_agent/resources/general-tool-discovery.mjs');
const {createToolDiscovery} = await import(pathToFileURL(resources));
const publications = JSON.parse(readFileSync(0, 'utf8'));
const admittedNames = Object.keys(publications);
function index(catalog, grants) {
  return createToolDiscovery({
    tools: admittedNames.map(name => ({name})), publications: catalog, admittedNames: grants
  });
}
async function find(controller, query) {
  const response = await controller.tools[0].execute('search', {query});
  return JSON.parse(response.content[0].text).tools.map(tool => tool.name);
}

const control = structuredClone(publications);
for (const publication of Object.values(control)) {
  if (!['epri-query','epri-catalog'].includes(publication.progressive?.provider_id)) continue;
  for (const capability of [publication.progressive.capability, publication._meta?.['data-gateway/capability']]) {
    if (!capability?.semantics) continue;
    capability.semantics.search_aliases = null;
    capability.semantics.applicable_questions = null;
    capability.semantics.prerequisites = null;
    capability.semantics.out_of_scope = null;
  }
}
const published = index(publications, admittedNames);
const stripped = index(control, admittedNames);
let conditions = 0;
let executionLinks = 0;
for (const name of admittedNames) {
  const entry = publications[name].progressive;
  if (!['epri-query','epri-catalog'].includes(entry?.provider_id)) continue;
  const reply = await published.tools[0].execute('search', {query:name});
  const hit = JSON.parse(reply.content[0].text).tools.find(tool => tool.name === name);
  const selection = hit?.published_selection;
  if (selection?.basis !== 'provider_declared') throw Error('Missing provider selection');
  for (const key of ['prerequisites', 'out_of_scope']) {
    const declared = entry.capability.semantics[key];
    if (!Array.isArray(declared) || !declared.length ||
        JSON.stringify(selection.fields[key]) !== JSON.stringify(declared)) {
      throw Error('Missing or partial tool selection condition: ' + key);
    }
  }
  if (entry.provider_id === 'epri-query' &&
      entry.capability.semantics.operation_role === 'query-execution/1') {
    const [prepare, source] = hit.companion_tools ?? [];
    const preflight = publications[prepare]?.progressive;
    const description = publications[source]?.progressive;
    if (preflight?.provider_id !== entry.provider_id ||
        preflight.capability.semantics.operation_role !== 'query-preflight/1' ||
        description?.provider_id !== entry.provider_id ||
        description.capability.semantics.exploration?.role !== 'source-description/1' ||
        entry.capability.semantics.companion_tools?.[0] !== publications[prepare].name) {
      throw Error('Missing authorized preflight or source entry for execution');
    }
    const limited = index(publications, admittedNames.filter(key => key !== prepare));
    const result = await limited.tools[0].execute('search', {query:name});
    const visible = JSON.parse(result.content[0].text).tools.find(tool => tool.name === name);
    if (visible?.companion_tools?.length !== 1 || visible.companion_tools[0] !== source) {
      throw Error('Unexpected companion after removing preflight from search grants');
    }
    executionLinks++;
  }
  conditions++;
}
const cases = [
  ['按列名或中文注释定位数据表', 'epri-query', 'table-search/1'],
  ['列的类型和主键是什么', 'epri-query', 'table-description/1'],
  ['先检查这次统计会不会扫描大表', 'epri-query', 'query-preflight/1'],
  ['带上预检引用实际取数', 'epri-query', 'query-execution/1'],
  ['用名称查一个业务对象', 'epri-catalog', 'object-search/1'],
  ['这个对象和哪些对象有关联', 'epri-catalog', 'object-relations/1'],
  ['这个对象有哪些指标和计量单位', 'epri-catalog', 'object-metrics/1'],
  ['列出某个区域的全部成员', 'epri-catalog', 'region-members/1'],
  ['把区域名转换成范围标识', 'epri-catalog', 'region-resolution/1'],
];
const ranks = {}, baseline = {};
for (const [query, provider, role] of cases) {
  const targets = admittedNames.filter(name => {
    const entry = publications[name].progressive;
    return entry?.provider_id === provider && entry.capability?.semantics?.operation_role === role;
  });
  if (targets.length !== 1) throw Error('Expected one authorized target for ' + role);
  const [target] = targets;
  ranks[role] = (await find(published, query)).indexOf(target) + 1 || null;
  baseline[role] = (await find(stripped, query)).indexOf(target) + 1 || null;
  const restricted = index(publications, admittedNames.filter(name => name !== target));
  if ((await find(restricted, query)).includes(target)) throw Error('Unadmitted search result');
}
const hits = scores => Object.values(scores).filter(rank => rank && rank <= 3).length;
console.log(JSON.stringify({scope:'authorized_tool_search', admitted:admittedNames.length,
  selection_conditions_checked:conditions, top_three:hits(ranks), control_top_three:hits(baseline), cases:cases.length,
  first_page_ranks:ranks, control_first_page_ranks:baseline, excluded_targets_hidden:true,
  execution_links_checked:executionLinks, model_evaluated:false, production_verified:false}));
if (hits(ranks) !== cases.length) process.exitCode = 2;
