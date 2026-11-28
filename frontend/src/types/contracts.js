/** @typedef {{id:number, title:string, payload:object, author:string, lifecycle:'active'|'withdrawn', withdrawn_at?:string, purge_after?:string}} BusinessCase */
/** @typedef {{id:number, case_id:number, status:'queued'|'running'|'complete'|'failed'|'aborted'}} Run */
/** @typedef {{id:number, run_id:number, digest:string, reviewer?:string, review_note?:string, reviewed_at?:string, report:{summary:string, metrics:object, sections:Array}}} Evidence */
/** @typedef {{id:number, token_hash:string, evidence_id:number, status:'issued'|'expired', issued_by:string, issued_at:string, expires_at:string, last_used_at?:string}} DownloadCredential */
