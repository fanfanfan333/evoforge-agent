# 工作区并发和修复实测

旧版为 `3bafbcf`。本地 Windows、Python 3.12、单进程 API、内存会话存储、SQLite 经验库、Docker CPython 3.11。使用本机 Ollama 的 `qwen3:4b-instruct-2507-q4_K_M`，关闭思考模式。测试通过实际登录和 HTTP 请求运行，未使用线上客户流量。写作题根据项目材料编写，统计题使用[模型调用记录](../adaptive/report.json)，代码题取自 HumanEvalPack。样本量有限，题目在开发期间用过。

## 同样的请求，完成了多少？

8 个客户端并发提交，服务端最多同时运行 4 个任务。每批预热一次，随后从首次提交到最后一次取回结果计时，包括鉴权、排队、执行、SSE 结束和读取最终结果。登录、预热、浏览器绘制不计时。下表采用最后一组对照，链接保留逐条回答、检查结果和计时。

| 工作负载 | 旧版通过 | 新版通过 | 总耗时，秒 | 第 95 百分位延迟，秒 |
| --- | ---: | ---: | ---: | ---: |
| 混合，首次提交 | [7/18](release-control.json) | [16/18](release-upgrade.json) | 22.374 → 17.018 | 11.67 → 13.23 |
| 代码修复 | [3/12](repair-control.json) | [11/12](repair-check.json) | 12.086 → 17.648 | 9.62 → 15.21 |
| 写作 | [4/6](writing-control.json) | [4/6](writing-final.json) | 9.671 → 8.064 | 9.66 → 8.06 |
| 数值统计 | [10/20](stats-control.json) | [20/20](stats-final.json) | 6.096 → 0.621 | 2.97 → 0.26 |

混合负载包含 6 个代码修复、6 个材料分析和 6 个统计任务。各类通过数依次从 1、4、2 变成 5、5、6。混合任务与单项测试有重叠，不能相加。总吞吐从每秒 0.805 个到 1.058 个，按通过数计算从每秒 0.313 个到 0.940 个。最慢的一批请求仍然受模型生成和容器检查影响。统计任务由精确十进制计算处理，整批速度比约 9.82 倍。不能由此推算整个服务达到 10 倍。

在 300 秒内[重复同一批 18 个任务](release-repeat.json)，耗时 5.631 秒，仍通过 16 个。复用了 6 份材料报告和 5 份补丁，其余任务重新执行。报告通过内部格式和数字检查，也可能不满足外部评分。复用补丁不代表再次运行了测试。开发时过早重复提交曾触发 429，正式复测分开时间窗口，保持原有限流。

### 怎么算答对？

- 代码任务必须先复现失败，再让同一组检查全部通过。12 题的网页测试允许用全部项目检查选择补丁。仍未解决的 Python/93 涉及字符大小写转换和替换顺序。原文件保持不变。
- 写作和材料分析要求完成任务、含指定标题、关键事实和行动词。这是最低要求，不能衡量整篇文章质量。例如新版回答里的“核查”没命中“检查”的词表。旧版成本回答写出了正确的两次教学耗时，却把整批耗时再次乘以任务数。原始评分都保留。
- 另用[独立复核脚本](../../../../scripts/concurrent_audit.py)检查已通过报告中是否有超出材料和标准答案的数字。旧版混合组有 4 条需复核，新版 0 条。额外数字可能是正确比例或序号，不能直接判为事实错误。即使数字都来自原文，单位、比较关系和因果推断仍可能出错。
- 统计任务比对去除首尾空白后的完整答案。答对但带有算式也会被判错。

## 经验究竟有没有帮助？

工作区记录每个账号最近 64 个不同输入的策略成败。代码策略比较小改动和按说明重写，材料策略比较直接作答和先引用证据。不同任务类型分开计分，重做同一输入时排除自身，只保留摘要、策略标识和成败。删除会话时清理对应记录。只有运行检查通过的补丁才算修复成功，材料的内部检查只覆盖格式、数字和部分明确要求。模型权重没有变化。

[60 题独立修复实验](functions.json)沿用原来的评测划分。旧搜索最多 6 个局部修改，新流程还允许两个函数级候选。两种模型策略都实际生成，以便对相同候选重放固定顺序和经验排序。仅公开示例参与选择和学习，完整测试结果单独计分。公开示例没有复现或超时时保留在分母中。受控实验和工作区的模型上下文分别为 4096、8192。

| 策略 | 完整测试通过 |
| --- | ---: |
| 只用局部修改 | 10/60 |
| 新增函数修复，固定顺序 | 36/60 |
| 新增函数修复，按近期结果排序 | 36/60 |

新增通过 27 题，回退 1 题。Python/70 的重写方案通过公开示例，却没通过完整测试，排在后面的局部补丁本可通过。60 题中排序没有改变首选策略。结果支持扩大修复方法能提高这组题的成功率，不能证明经验排序带来了额外成功率，也不能直接与其他模型实验的分数相比。

## 使用和复测

按[工作区配置](../workspace/README.md#网页兼容修复)准备管理员维护的只读项目目录、镜像及本地模型。以下开关默认关闭。

| 变量 | 作用 |
| --- | --- |
| `FF_WORKSPACE_FUNCTION_REPAIR=1` | 允许将项目候选函数发给本机 Ollama。仅适用于小型 Python 模块，至多 8 个可选函数或方法，每次只替换一个函数体，核对签名，最终在隔离容器验证。 |
| `FF_RECOVERY_WAL=1` | 在本地磁盘的恢复日志上使用 SQLite WAL。同一服务线程复用连接，每笔事务保持 FULL 同步。 |
| `FF_WORKSPACE_REUSE_SECONDS=300` | 对相同账号、租户、角色和输入，短时复用已完成的材料报告或已通过验证的补丁。只索引最近 256 个运行引用。代码还核对源码、依赖、检查和镜像 ID。要求每次重跑测试时保持关闭。 |

在仓库根目录可离线核对已提交的记录。

```powershell
python -m scripts.concurrent_audit
python -m pytest -q tests/unit/test_workspace_concurrent.py
```

重新实测需要已安装 PyArrow、Docker 和 Ollama，并在 `.pytest_cache/humanevalpack.parquet` 放入[固定版本数据](../adaptive/README.md)。脚本校验 SHA-256。先准备项目，再启动独立的本地测试 API，使用空数据目录、内存存储、本地演示账号、ReAct 模式和上述三个开关。在客户端进程设置相同的 `DEV_LOGIN_PASSWORD`。只使用隔离的测试密码。

```powershell
python -m scripts.concurrent_study --prepare .pytest_cache/concurrent-projects
$env:FF_WORKSPACE_MIGRATIONS = "$PWD\.pytest_cache\concurrent-projects"
$env:FF_WORKSPACE_IMAGE = "forgeflow-linux-test:1214"
$env:FF_WORKSPACE_FUNCTION_REPAIR = "1"
$env:FF_RECOVERY_WAL = "1"
$env:FF_WORKSPACE_REUSE_SECONDS = "300"
# 在已配置的本地演示环境中启动服务
python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 18512
```

另开终端，按需将 mixed 改为 writing、repair 或 stats。每次独立对照使用新目录、同一模型和并发数，复用对照才保留原服务。遵守限流，复测不同批次时留出完整的一分钟窗口。旧版使用同一客户端指向旧服务端口。

```powershell
python -m scripts.concurrent_study --port 18512 --clients 8 --mode mixed --out .pytest_cache/mixed.json
python -m scripts.function_study --image forgeflow-linux-test:1214 --out .pytest_cache/functions.json
```
