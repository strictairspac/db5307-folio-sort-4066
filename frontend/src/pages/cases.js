import {heading, panel} from '../components/common/heading.js';
import {entries, records} from '../components/common/records.js';
import {lifecycleBadge} from '../components/common/status.js';
import {date, esc} from '../utils/dom.js';
import {topic} from '../constants/project.js';

export function casesPage(state, identity) {
  const {spec, session, cases, runs} = state;
  const selected = cases.find(row=>row.id===identity) || cases[0];
  const isOperator = session.role==='operator';
  const rows = cases.map(row=>[
    `<a href="#cases/${row.id}" ${row.id===selected?.id?'aria-current="true"':''}>${esc(row.title)}</a>`,
    lifecycleBadge(row.lifecycle || 'active'),
    esc(row.author), esc(date(row.created_at))]);
  const instruction = selected ? `<h2>${esc(selected.title)}</h2><p>${esc(spec.guidance)}</p>` : '';
  const withdrawn = selected && (selected.lifecycle || 'active') === 'withdrawn';
  const runCount = selected ? runs.filter(row=>row.case_id===selected.id).length : 0;
  const input = selected ? Object.entries(selected.payload).map(([key, value])=>{
    const label = spec.field_labels[key] || key;
    const isRows = Array.isArray(value) && value.every(x=>x && typeof x === 'object' && !Array.isArray(x));
    return panel(label, isRows ? entries(value.slice(0,10), spec.field_labels) + (value.length>10?`<p class="note">显示前 10 条，共 ${value.length} 条。</p>`:'') : `<pre>${esc(value)}</pre>`);
  }).join('') : '';
  const withdrawAction = (selected && isOperator && !withdrawn)
    ? `<button class="secondary danger" type="button" id="withdraw" data-case="${selected.id}">清退整批</button>` : '';
  const newCaseAction = isOperator ? '<a class="button" href="#editor">建立档案</a>' : '';
  return `${heading(topic.modules[0], spec.summary, `${newCaseAction}${withdrawAction}`)}
    <div class="spread"><section aria-label="档案目录">${records([spec.entity_labels[0], '状态', '经办', '建立时间'], rows, '尚未建立档案。经办员可以从演示资料建立第一份。')}</section>
    <aside class="brief">${instruction || `<h2>${esc(spec.customer)}</h2>`}${selected?`<p class="note">该档案记录 ${runCount} 次执行。</p>`:''}
    ${selected && withdrawn ? '<p class="note warn">批次已清退撤下：拒签、停发下载凭据，且不再出单；到期凭据取单后由清理流程删净。</p>' : ''}
    ${selected&&isOperator&&!withdrawn?`<a href="#editor/${selected.id}">复制为新档案</a>`:''}</aside></div>
    ${input ? `<div class="inspection">${input}</div>`:''}`;
}

export function bindCases(api, update, fail) {
  const button = document.getElementById('withdraw');
  if (!button) return;
  const caseId = button.dataset.case;
  button.addEventListener('click', async()=>{
    if (!window.confirm('清退后整批撤下：在途执行不再出单、停止签发下载凭据，且复核将被拒签。确认清退？')) return;
    try {
      await api(`/cases/${caseId}/withdraw`, {method:'POST'});
      await update();
    } catch (error) { fail(error); }
  });
}
