export const roleLabels = {operator:'经办员', reviewer:'复核员', viewer:'观察员'};
export const statusLabels = {
  queued:'排队中', running:'执行中', complete:'已完成', failed:'执行失败', aborted:'已中止'
};
export const lifecycleLabels = {active:'在案', withdrawn:'已清退撤下'};
export const credentialLabels = {issued:'有效', expired:'已过期'};
export const actionLabels = {
  enqueue:'提交执行', complete:'执行完成', failed:'执行失败', aborted:'执行中止',
  withdraw:'清退撤下', issue_credential:'签发下载凭据', purge:'清理批次',
  create_case:'建立批次', review:'复核签署'
};
