import {heading, panel} from '../components/common/heading.js';
import {entries, records} from '../components/common/records.js';
import {credentialBadge} from '../components/common/status.js';
import {topic} from '../constants/project.js';
import {date, el, esc} from '../utils/dom.js';
import {submit} from '../hooks/submit.js';

function caseForRun(state, runId) {
  const run = state.runs.find(row=>row.id===runId);
  return run ? state.cases.find(row=>row.id===run.case_id) : undefined;
}

export function evidencePage(state, identity) {
  const current = state.evidence.find(row=>row.id===identity) || state.evidence[0];
  if (!current) return heading(topic.modules[3]) + '<p class="empty">执行完成后，可查看、复核和导出证据。</p>';
  const {report} = current;
  const ownerCase = caseForRun(state, current.run_id);
  const withdrawn = ownerCase && (ownerCase.lifecycle || 'active') === 'withdrawn';
  const metrics = Object.entries(report.metrics).map(([label,value])=>`<div><dt>${esc(label)}</dt><dd>${esc(value)}</dd></div>`).join('');
  const sections = report.sections.map(x=>panel(x.title, entries(x.rows))).join('');
  const review = current.reviewer ? `<p data-testid="reviewed">${esc(current.reviewer)} · ${esc(date(current.reviewed_at))}</p><p>${esc(current.review_note)}</p>`
    : (withdrawn ? '<p class="note warn">批次已清退撤下，复核签署已拒绝。</p>'
      : state.session.role==='reviewer'?'<form id="review-form"><label>复核意见<textarea name="note" maxlength="500" required></textarea></label><button>签署复核</button></form>'
      : '<p class="note">待复核员签署</p>');
  const history = state.evidence.map(row=>[`<a href="#evidence/${row.id}">执行 ${row.run_id}</a>`, esc(row.report.summary), esc(row.reviewer || '待复核')]);
  const credentials = (state.credentials || []).filter(row=>row.evidence_id===current.id);
  const credentialRows = credentials.map(row=>[
    credentialBadge(row.status), esc(date(row.issued_at)), esc(date(row.expires_at)),
    esc(row.last_used_at ? date(row.last_used_at) : '未使用')]);
  const downloadHint = withdrawn
    ? '<p class="note warn">已停发下载凭据。此前领取且未过期的凭据仍可凭链接取完整原单，过期作废。</p>'
    : '<p class="note">导出会先申领一张限时下载凭据，再凭凭据取完整原单。</p>';
  const downloadButton = withdrawn
    ? '<button id="download" class="secondary" disabled title="批次已清退，停发下载凭据">导出已停用</button>'
    : `<button id="download" data-id="${current.id}">申领凭据并导出</button>`;
  return `${heading(topic.modules[3], report.summary, downloadButton)}
    <div class="spread evidence-top"><dl class="metrics">${metrics}</dl><aside class="brief"><h2>复核签署</h2>${review}<details><summary>结果校验码</summary><code class="digest">${esc(current.digest)}</code></details></aside></div>
    ${panel('下载凭据', credentialRows.length
      ? records(['状态','签发时间','到期时间','最近使用'], credentialRows)
      : '<p class="empty">尚未申领下载凭据。</p>')}
    ${downloadHint}
    ${sections}<details><summary>历史证据</summary>${records(['执行','结论','复核'], history)}</details>`;
}

export function bindEvidence(api, update, fail) {
  const button = document.getElementById('download');
  if (button && !button.disabled) {
    const identity = button.dataset.id;
    button.addEventListener('click', async()=>{
      try {
        // 先申领限时凭据，再走凭据取单通道下载完整原单。
        const issued = await api(`/evidence/${identity}/credentials`, {method:'POST', data:{}});
        const response = await api(`/downloads/evidence/${identity}?token=${encodeURIComponent(issued.token)}`, {response:true});
        const url = URL.createObjectURL(await response.blob());
        const link = el('a');
        link.href = url;
        link.download = `evidence-${identity}.json`;
        link.click();
        setTimeout(()=>URL.revokeObjectURL(url), 1000);
        await update();
      } catch (error) { fail(error); }
    });
  }
  submit('review-form', async data=>{
    const evidenceId = Number((location.hash.split('/')[1] || '').split('?')[0]) || Number(button?.dataset.id);
    await api(`/evidence/${evidenceId}/review`, {method:'POST', data:{note:data.get('note')}});
    await update();
  }, fail);
}
