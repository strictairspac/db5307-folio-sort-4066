import {esc} from '../../utils/dom.js';
import {credentialLabels, lifecycleLabels, statusLabels} from '../../constants/workflow.js';
export function badge(status) {
  return `<span class="status" data-state="${esc(status)}">${esc(statusLabels[status] || status)}</span>`;
}
export function lifecycleBadge(value) {
  return `<span class="status" data-state="${esc(value)}">${esc(lifecycleLabels[value] || value)}</span>`;
}
export function credentialBadge(value) {
  return `<span class="status" data-state="${esc(value)}">${esc(credentialLabels[value] || value)}</span>`;
}
