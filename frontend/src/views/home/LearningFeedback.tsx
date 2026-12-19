import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { request, type RunLLM } from '../../api/client'

export function LearningFeedback({ runId, info }: {
  runId: string
  info: NonNullable<RunLLM['workspace_learning']>
}) {
  const [value, setValue] = useState(info.prediction ?? '')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const options = useQuery({
    queryKey: ['workspace', 'learning'],
    queryFn: () => request<{ categories: string[]; projects: string[] }>('/workspace/learning/options'),
    enabled: info.kind === 'ticket', retry: false,
  })
  if (info.kind === 'migration') return null

  async function save(answer: string | null) {
    setBusy(true)
    try {
      const result = await request<{ count: number }>('/workspace/learning/' + encodeURIComponent(runId), {
        method: 'POST', body: JSON.stringify({ value: answer }),
      })
      setMessage((answer === null ? '本次反馈已清除' : '已学习，下次自动使用') + ' · 当前 ' + result.count + ' 条')
    } catch {
      setMessage('未保存，请检查任务记录和输入' + (info.kind === 'receipt' ? '，金额需在原文中出现' : ''))
    } finally {
      setBusy(false)
    }
  }
  return <div className="learning-feedback">
    {info.kind === 'ticket'
      ? <select aria-label="正确类别" value={value} onChange={e => { setValue(e.target.value); setMessage('') }}>
          <option value="">{options.isError ? '类别加载失败' : '选择正确类别'}</option>
          {options.data?.categories.map(c => <option key={c}>{c}</option>)}
        </select>
      : <input aria-label="正确总额" inputMode="decimal" value={value}
          onChange={e => { setValue(e.target.value); setMessage('') }} />}
    <button type="button" disabled={busy || !value.trim()} onClick={() => save(value.trim())}>
      {value === info.prediction ? '确认并学习' : '保存更正'}
    </button>
    <button type="button" disabled={busy} onClick={() => save(null)}>撤回反馈</button>
    <span role="status">{message}</span>
  </div>
}
