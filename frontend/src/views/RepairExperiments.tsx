import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { getSession, request } from '../api/client'
import './repairExperiments.css'

type Requirement = { requirement: string; met: boolean; description: string; evidence: string }
type Draft = { version: string; sources: string[]; steps: string[]; route: string; label: string; latest_job?: string
  base: string; change?: string; counterexample?: string; stop_when?: string }
type Job = {
  state: string
  stage?: number | null
  suite: string
  retryable: boolean
  report?: {
    error?: string
    purpose: string
    release_eligible: boolean
    patches?: Record<string, { hash: string }>
    regressions: string[]
    ci95?: number[] | null
    ablation?: Record<string, { groups: Record<string, { successes: number; tokens: number | null }> }>
    total: number
    losses: string[]
    missing: string[]
    groups: Record<string, { successes: number; tokens: number | null }>
    cases: Record<string, Record<string, string>>
  }
}

function DraftRow({ draft }: { draft: Draft }) {
  const client = useQueryClient()
  const [selected, setJob] = useState('')
  const [suite, setSuite] = useState('example')
  const job = selected || draft.latest_job || ''
  const run = useMutation({
    mutationFn: () => request<{ id: string }>('/evolution/experiments', {
      method: 'POST', body: JSON.stringify({ version: draft.version, suite }),
    }),
    onSuccess: result => setJob(result.id),
  })
  const revoke = useMutation({
    mutationFn: (id: string) => request('/evolution/runs/' + encodeURIComponent(id) + '/revoke', { method: 'POST' }),
    onSuccess: () => client.invalidateQueries({ queryKey: ['repair-versions'] }),
  })
  const result = useQuery({
    queryKey: ['repair-experiment', job],
    queryFn: () => request<Job>('/evolution/experiments/' + job),
    enabled: Boolean(job),
    retry: false,
    refetchInterval: query => ['running', 'queued'].includes(query.state.data?.state ?? '') || query.state.data?.stage ? 4000 : false,
  })
  const report = result.data?.state === 'done' ? result.data.report : undefined
  const release = useMutation({
    mutationFn: (action: 'approve' | 'rollback') => request('/evolution/experiments/' + job + '/' + action, { method: 'POST' }),
    onSettled: () => client.invalidateQueries({ queryKey: ['repair-experiment', job] }),
  })
  const download = useMutation({
    mutationFn: (id: string) => request<{ patch: string }>('/evolution/experiments/' + job + '/patch?case=' + encodeURIComponent(id)),
    onSuccess: ({ patch }) => {
      const a = document.createElement('a')
      a.href = URL.createObjectURL(new Blob([patch], { type: 'text/x-diff' }))
      a.download = 'repair-' + draft.version.slice(0, 10) + '.diff'
      a.click()
      setTimeout(() => URL.revokeObjectURL(a.href), 1000)
    },
  })
  const retry = useMutation({
    mutationFn: () => request('/evolution/experiments/' + job + '/retry', { method: 'POST' }),
    onSettled: () => client.invalidateQueries({ queryKey: ['repair-experiment', job] }),
  })
  return <div className="repair-draft">
    <b>{({test_failure: '修复后断言失败', verified: '已采纳的验证通过记录', boundary_failure: '边界输入异常', ordering_failure: '顺序与重复值异常', encoding_failure: '文本编码异常'} as Record<string, string>)[draft.label] ?? draft.label}</b>
    <span className="mono"> · {draft.version.slice(0, 10)} · {draft.route}</span>
    <details><summary>相对 {draft.base?.slice(0, 10)} 的变更与限制</summary>
      {draft.steps.map(s => <p key={s}>{s}</p>)}<p>反例 · {draft.counterexample}</p><p>停止条件 · {draft.stop_when}</p>
    </details>
    <details><summary>查看 {draft.sources.length} 条任务来源</summary>
      {draft.sources.map(id => <div key={id} className="row">
        <code>{id}</code>
        <button className="btn sm" disabled={revoke.isPending} onClick={() => {
          if (window.confirm('撤回后，依赖此任务的修复草稿将停用。确认撤回？')) revoke.mutate(id)
        }}>撤回来源</button>
      </div>)}
    </details>
    <label>评测集 <input value={suite} maxLength={48} onChange={e => setSuite(e.target.value)} /></label>
    <button className="btn sm" style={{ marginBlock: 8 }} disabled={run.isPending || !/^[a-zA-Z0-9_-]+$/.test(suite) || result.data?.suite === suite}
      onClick={() => run.mutate()}>运行对照实验</button>
    <span role="status"> {({ queued: '排队中', running: '评测中', failed: '实验失败', done: '已完成' } as Record<string, string>)[result.data?.state ?? '']}</span>
    {result.data?.state === 'failed' && <p role="alert">
      {result.data.report?.error === 'URLError' ? '本地模型服务连接失败，请检查 Ollama。' : '请检查评测服务和运行日志。'}
      {result.data.retryable
        ? <button className="btn sm" disabled={retry.isPending} onClick={() => retry.mutate()}>重试实验</button>
        : '已达到重试上限。'}
    </p>}
    {(run.isError || result.isError || revoke.isError || retry.isError) && <p role="alert">操作失败，请检查权限、任务来源和评测服务。</p>}
    {report && <div className="repair-report">
      <p>{result.data?.suite} · {report.purpose === 'holdout' ? '冻结留出集' : '开发集，仅供分析'} · {report.release_eligible ? '满足效果门槛，发布仍需审批' : '未达到发布条件'}</p>
      <div className="repair-groups">
        {['C','D','E','F'].map(k => {
          const g = report.groups[k] ?? report.ablation?.[k]?.groups[k]
          return g && <div key={k} data-group={k}>
            <span>{({ C: '基线', D: '仅经验', E: '经验与步骤', F: '完整策略' } as Record<string,string>)[k]}</span>
            <strong>{g.successes} / {report.total}</strong>
            <span>{g.tokens?.toLocaleString('zh-CN') ?? '未测'} Token</span>
          </div>
        })}
      </div>
      <p>新版未再解决 {report.losses.length} 题 · 未测 {report.missing.length} 题 · 回归 {report.regressions.length} 题</p>
      <p>95% 置信区间 · {report.ci95 ? report.ci95.map(n => (n * 100).toFixed(1) + '%').join(' 至 ') : '证据不足'}</p>
      {result.data?.stage != null && <p>{result.data.stage ? '当前流量 ' + result.data.stage + '%' : '已回滚'}</p>}
      {report.release_eligible && result.data?.stage == null && getSession()?.role === 'admin' &&
        <button className="btn sm" disabled={release.isPending} onClick={() => {
          if (window.confirm('确认核验报告并将此版本分配给 5% 的任务？')) release.mutate('approve')
        }}>批准灰度</button>}
      {!!result.data?.stage && <button className="btn sm" disabled={release.isPending} onClick={() => {
        if (window.confirm('确认回滚到此前的稳定版本？')) release.mutate('rollback')
      }}>回滚版本</button>}
      {release.isError && <p role="alert">版本操作失败，请复查发布证据和当前阶段。</p>}
      {download.isError && <p role="alert">未能下载，请检查共享目录与补丁哈希。</p>}
      <details><summary>逐题结果</summary>
        {Object.keys(report.cases.C).sort((a,b) => Number(report.losses.includes(b)) - Number(report.losses.includes(a))).map(id =>
          <div key={id}><code>{id}</code> {report.cases.C[id]} → {report.cases.F[id] ?? '未测'}
            {report.patches?.[id] && <button className="btn sm" disabled={download.isPending} onClick={() => download.mutate(id)}>下载已验证补丁</button>}
          </div>)}
      </details>
    </div>}
  </div>
}

export function RepairExperiments() {
  const checks = useQuery({
    queryKey: ['evolution-interlock'],
    queryFn: () => request<{ requirements: Requirement[] }>('/evolution/interlock'),
    retry: false,
  })
  const drafts = useQuery({
    queryKey: ['repair-versions'],
    queryFn: () => request<Draft[]>('/evolution/versions'),
    retry: false,
  })
  const requirements = checks.data?.requirements ?? []
  return <section className="panel repair-panel">
    <div className="panel-head"><h3>修复经验与版本评测</h3></div>
    <div className="panel-body">
      {checks.isError && <p>未获取发布检查结果</p>}
      {!!requirements.length && <details>
        <summary>发布条件已满足 {requirements.filter(r => r.met).length} / {requirements.length}</summary>
        {requirements.map(r => <p key={r.requirement}><b>{r.requirement} {r.met ? '通过' : '待验证'}</b> {r.description}<br />{r.evidence}</p>)}
      </details>}
      {drafts.isError && <p>修复学习不可用，请检查 PostgreSQL、学习开关和访问权限。</p>}
      {drafts.data?.length === 0 && <p>暂无可评测草稿。重复的失败任务经过去重和归因后会显示在这里。</p>}
      {drafts.data?.map(d => <DraftRow key={d.version} draft={d} />)}
    </div>
  </section>
}
