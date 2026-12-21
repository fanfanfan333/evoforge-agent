import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { request, type RunLLM } from '../../api/client'

export function LearningFeedback({ runId, info }: {
  runId: string
  info: NonNullable<RunLLM['workspace_learning']> | (NonNullable<RunLLM['workspace_pattern']> & {kind: 'pattern'})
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
  if (info.kind === 'statistics') return <small>已按输入数据直接计算</small>
  if (info.kind === 'brief') {
    if (info.reused) return <small>复用近期同一材料的报告</small>
    const review = info.review
    if (review?.strategies?.measurement) return <small>本次直接比较材料中的同单位读数。建议仍需人工判断。</small>
    const reasons: string[] = []
    const labels: Record<string, string> = {
      count: '混淆不同计数', attribution: '夸大方法贡献', scope: '超出验证范围',
      threshold: '缺少判断标准', diagnosis: '推断原因时证据不足',
      identity: '无依据地判断身份或资格',
      duration: '误判时间差异或原因', decision: '没有回答决策问题',
      cost: '混淆用量与成本', precision: '数字不一致', numeric: '数字不一致', identifier: '遗漏标识',
    }
    const safeguards = review?.safeguards ?? {}
    for (const [key, [failed, total]] of Object.entries(safeguards)) {
      reasons.push(`此前未启用这项核对时，${total} 份材料中有 ${failed} 份${labels[key] ?? '出现同类错误'}`)
    }
    if (review?.transfer?.applied) {
      const repairs = review.transfer.repairs
      if (repairs?.[0]) reasons.push('此前对照记录中，' + repairs[1] + ' 次重写有 ' + repairs[0] + ' 次通过核对')
      for (const key of review.transfer.selected ?? []) {
        if (key === 'numeric' && safeguards.precision) continue
        const counts = review.transfer.support?.[key]
        if (counts) reasons.push(`此前 ${counts[1]} 份材料中有 ${counts[0]} 份${labels[key] ?? '出现同类错误'}`)
      }
    }
    if (reasons.length) {
      const quoted = review?.strategies?.anchored
      return <small>{reasons.join('，')}。{quoted === true ? '本次先保留原始记录，再生成分析。' : quoted === false ? '首次核对未通过，已重新撰写。' : '本次已在写作前提醒模型核对。'}建议仍需人工判断。</small>
    }
    return <small>已核对标题与数字，参考了 {info.review?.prior_tasks ?? 0} 次历史检查。建议仍需人工判断。</small>
  }

  async function save(answer: string | null) {
    setBusy(true)
    try {
      const result = await request<{ count: number; state?: string }>('/workspace/learning/' + encodeURIComponent(runId), {
        method: 'POST', body: JSON.stringify({ value: answer }),
      })
      const status = answer === null ? '本次反馈已清除'
        : result.state === 'conflict' ? '示例没有共同规则，已暂停自动处理'
        : result.state === 'collecting' ? '已记录，请再提供一条答案不同的示例'
        : result.state === 'ambiguous' ? '存在多种解释，继续使用普通对话'
        : info.kind === 'pattern' ? '已找到共同规则，匹配时自动使用' : '已学习，下次自动使用'
      setMessage(status + ' · 当前 ' + result.count + ' 条')
    } catch {
      setMessage('未保存，请检查任务记录和输入' + (info.kind === 'receipt' ? '，金额需在原文中出现' : ''))
    } finally {
      setBusy(false)
    }
  }
  const controls = <div className="learning-feedback">
    {info.kind === 'ticket'
      ? <select aria-label="正确类别" value={value} onChange={e => { setValue(e.target.value); setMessage('') }}>
          <option value="">{options.isError ? '类别加载失败' : '选择正确类别'}</option>
          {options.data?.categories.map(c => <option key={c}>{c}</option>)}
        </select>
      : <input aria-label={info.kind === 'pattern' ? '期望的短答案' : '正确总额'}
          inputMode={info.kind === 'pattern' ? 'text' : 'decimal'} value={value}
          placeholder={info.kind === 'pattern' ? '输入期望的短答案' : ''} maxLength={160}
          onChange={e => { setValue(e.target.value); setMessage('') }} />}
    <button type="button" disabled={busy || !value.trim()} onClick={() => save(value.trim())}>
      {value === info.prediction ? '确认并学习' : info.kind === 'pattern' ? '记住示例' : '保存更正'}
    </button>
    <button type="button" disabled={busy} onClick={() => save(null)}>撤回反馈</button>
    <span role="status">{message}</span>
  </div>
  if (info.kind !== 'pattern') return controls
  return <details className="chat-run-reports">
    <summary>{info.state === 'applied' ? '已按 ' + info.count + ' 条示例自动处理'
      : info.state === 'conflict' ? '示例冲突，已使用普通对话'
      : info.state === 'ambiguous' ? '规则不确定，已使用普通对话' : '教我处理同类数据'}</summary>
    <p>首行写任务，下一行放数据。确认两个答案不同的示例后，符合共同规则的新数据会自动处理。若规则冲突，恢复普通对话。</p>
    {controls}
  </details>
}
