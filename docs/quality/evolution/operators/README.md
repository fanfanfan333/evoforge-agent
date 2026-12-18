# 历史补丁能否帮助修复新题中的单个运算符错误？

在 161 道合成错误题上，每题只允许提交一个补丁。学习 71 个已验证的修复样例后，精确恢复原始语法树的题目从 24 道增至 47 道。只学习前 35 例时能恢复 50 道，因此离线保留第一轮。实验没有调用大模型或修改线上策略。

| 指标 | 无历史 | 第一轮 | 第二轮 |
|---|---:|---:|---:|
| 全部留出题精确恢复 | 24/161 | 50/161 | 47/161 |
| 原版通过且注入错误后失败的题，修复后测试通过 | 27/142 | 49/142 | 45/142 |
| 同一批 142 题精确恢复 | 20/142 | 43/142 | 43/142 |

## 如何判断收益

[运行前计划](plan.json)指定第二轮相对无历史的精确恢复率为主指标。要求净增至少 5 个百分点，且按题配对重采样 10,000 次的 95% 区间下界大于零。计划文件 SHA-256 为 `a086361f16af14ba9a8d696a97b22ca13c4d03aee6704057a25aaf54e97ecba7`。

第二轮新增 40 题，丢失 17 题，净增 **14.29 个百分点**，95% 区间为 **4.97 至 22.98 个百分点**，通过主检验。与第一轮相比，第二轮新增 8 题，丢失 11 题，变化为 −1.86 个百分点，区间为 −7.45 至 3.11 个百分点。没有证据支持继续替换第一轮。[离线保留规则](../../../../forgeflow/evaluation/learning_gate.py)在实验后增加，不改变原定主检验。

辅助指标只统计原版通过且注入错误后明确失败的 142 题。其余 15 题注入错误后仍通过，3 题注入后超时，1 题原版超时。全部 161 题均进入主指标。通过现有断言无法保证完整语义正确，等价实现也可能被精确恢复指标判为失败。

## 学到了什么

1. 使用 Google Research 的 [MBPP sanitized 固定版本](https://huggingface.co/datasets/google-research-datasets/mbpp/tree/4bb6404fdc6cacfda99d4ac4205087b89d32030c/sanitized)，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。保留至少三条测试、无需额外测试导入、仅一个顶层函数且有可改运算符的样本。按原始语法树去重，并检查训练和测试题号互斥。
2. 用种子 20261218 和题号随机选一个位置，再从同类其他运算符中均匀选一个替换。训练集 80 题中，71 题原版通过且修改后失败。训练时从错误版本和原版的差异提取单次运算符替换。
3. [学习器](../../../../forgeflow/experience/operator_learning.py)用运算符出现次数、替换次数和相邻表达式类型给候选打分。无历史时选择第一个可改位置和固定反向运算符，如 `+` 改为 `-`。有历史时按学到的频率重新排序。策略只保留汇总计数，预测时只读取错误源码和策略。
4. 冻结[训练记录](training.json)及[逐题预测](predictions.json)，再由断网 Docker 运行测试，每个子进程限时 1.5 秒。相同题目的相同代码复用一次检查。[测试状态](checks.json)可与[逐题报告](report.json)对照。

训练和留出题使用相同的合成错误生成方式。结果仅支持在这种错误分布下，利用历史修复比简单的固定规则有效。真实仓库、多处错误和通用模型能力均未在此实验中验证。

## 复核

在项目根目录使用 Python 3.12 和项目依赖。只复算归档统计无需 Docker 或网络。

```powershell
python -m scripts.operator_report docs/quality/evolution/operators
python -m pytest tests/unit/test_operator_learning.py --no-cov -q
```

从固定数据重建三版策略，核对全部 483 个预测的语法树摘要及测试索引，另需 PyArrow。

```powershell
$revision = '4bb6404fdc6cacfda99d4ac4205087b89d32030c'
New-Item -ItemType Directory -Force .pytest_cache | Out-Null
foreach ($part in 'train','test') {
    Invoke-WebRequest "https://huggingface.co/datasets/google-research-datasets/mbpp/resolve/$revision/sanitized/$part-00000-of-00001.parquet" -OutFile ".pytest_cache/mbpp-$part.parquet"
}
python -m scripts.operator_report docs/quality/evolution/operators --verify-data .pytest_cache
```

重新执行测试另需本地 Docker 镜像 `forgeflow-linux-test:1214`。首次运行记录镜像 ID 和计划，第二次校验计划后执行。请使用新目录，机器负载可能影响超时。

```powershell
$run = Join-Path .pytest_cache ([guid]::NewGuid().ToString('N'))
python -m scripts.operator_study .pytest_cache $run
python -m scripts.operator_study .pytest_cache $run --run
python -m scripts.operator_report $run
```
