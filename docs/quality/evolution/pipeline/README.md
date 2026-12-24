# 单卡工作区首次请求实测

**未达到 10 倍，候选配置默认关闭。** 固定组 54 次全部通过，整批用时中位数 3.219 秒。相对最初基线为 1.36 倍，相比上一次解码实验的 3.126 秒慢了 0.093 秒。新增 108 道题从 87 道通过提高到 91 道，没有原先答对、现在答错的题。4 道新增通过均为写作。两批推理记录不全，验收仍然失败。

## 时间花在哪里

RTX 3060 Laptop 6 GB，Qwen3 4B Instruct 2507 Q4_K_M，8 个客户端，8 个推理槽，12 个一次性 Docker 检查容器。每轮重启模型和 API，用空工作区，不预跑任务。关闭答案复用和提示缓存。计时从首次提交至读完最后一个结果，包括 SSE 等待、测试和持久化，不含模型加载、容器准备、登录和浏览器渲染。同一批内允许学习已经完成的任务策略。

| 固定 18 题 | 整批秒数 | 最慢请求秒数 | 该请求中模型生成秒数 |
| --- | ---: | ---: | ---: |
| [第一轮](run1.json) | 2.948 | 2.585 | 2.088 |
| [第二轮](run2.json) | 3.219 | 2.805 | 1.678 |
| [第三轮](run3.json) | 3.325 | 3.006 | 2.192 |

三轮最慢的请求都是撰写合并决策备忘。39 次模型调用的提示缓存命中均为零，其中 30 次生成超过整批目标 0.4375 秒。即使消除提交、排队、取回结果的全部开销，现有生成耗时仍超过目标。[旧补充组](validation.json)保持 17/18，无逐题退步。

以下是中位数，单位为毫秒。提交、事件等待、读结果按请求统计。排队和执行在服务端测量，生成按单次模型调用统计，检查是每个编程请求等待测试的时间。各阶段有重叠，不能相加。

| 组别 | 提交 | 等事件 | 读结果 | 排队 | 执行 | 生成 | 等检查 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 固定组 | 38.59 | 1293.45 | 9.13 | 0.03 | 1301.12 | 704.76 | 391.68 |
| 补充新题对照 | 51.22 | 1497.52 | 8.42 | 0.03 | 1525.65 | 996.39 | 359.20 |
| 补充新题候选 | 45.12 | 1276.04 | 7.79 | 0.03 | 1295.13 | 849.29 | 373.96 |

## 新题逐批结果

先提交[题集](inputs.json)和[验收规则](protocol.md)（77ec6da），再冻结候选运行时（398ebad）。对照为 5f1829d 加相同计时。两边都开启当前请求内的推测解码。候选额外开启 GPU 贪心采样和工作区并行处理。补丁必须通过原始隔离检查，提前发起的检查同样消耗工具预算。没有单独测量各项改动的贡献。

| 批次 | 对照秒数 | 候选秒数 | 通过数变化 | 有效吞吐倍数 |
| --- | ---: | ---: | ---: | ---: |
| 缺陷组 1 | [7.652](control1.json) | [5.937](candidate1.json) | 12 → 13 | 记录缺失 |
| 缺陷组 2 | [5.863](control2.json) | [3.840](candidate2.json) | 15 → 17 | 1.53 |
| 缺陷组 3 | [7.548](control3.json) | [4.557](candidate3.json) | 15 → 15 | 记录缺失 |
| 补充组 1 | [5.118](follow-control1.json) | [3.353](follow-candidate1.json) | 16 → 16 | 1.53 |
| 补充组 2 | [5.394](follow-control2.json) | [4.668](follow-candidate2.json) | 14 → 14 | 1.16 |
| 补充组 3 | [4.963](follow-control3.json) | [4.050](follow-candidate3.json) | 15 → 16 | 1.23 |

缺陷组使用 HumanEvalPack 剩余的 15 个 Python 缺陷，两边各通过 12 个。写作从 17/21 提到 20/21，统计均为 13/18。两边相同的 5 道统计题失败且缺少完整推理记录，保留在分母，整批不计倍数。

补充组在 987cb0d 冻结[另外 54 题](followup.json)，继续使用相同的运行时。排除[运算符实验](../operators/README.md)使用过的 MBPP 题，给定公开说明、函数签名和空函数体。首条断言和其余断言独立运行，模型看不到测试。两边均完成 11/18。写作从 16/18 提到 17/18，风频统计均为 18/18。两边分别记录 50 和 45 次真实推理，提示缓存命中均为零。三批合计每秒完成 3.49 → 4.47 个请求，每秒通过 2.91 → 3.81 个任务。每题每组仅运行一次，不能据此保证其他流量的速度和成功率。

写作使用 Plotly 数据集中未使用过的行，题型沿用已有模板。规则核验原始记录、比较方向和证据局限。结果反映这类数据简报的表现，通用开放式写作和线上业务仍需独立验证。

## 统计题复测

两组实验全部结束后，严格算术输入的小数上限从 12 位提高到 20 位，保留 50 位十进制计算精度。对上面 5 道失败题[单独复测](decimal-retest.json)，4 道通过。另 1 道触发了入口的银行卡号脱敏，仍然失败。未关闭脱敏，未将复测算入新题成绩。

## 复核

在仓库根目录运行 `python -m scripts.pipeline_gate`。返回 0 表示全部达标，1 表示未达标，2 表示归档无效。用 `--folder` 指向相同命名的新记录。运行 `python -m scripts.pipeline_inputs` 从固定 Git 历史、Plotly 7.1.0 和[原始 MBPP 数据文件](../operators/README.md)重建并核对两组输入。

实机运行参考[服务和数据准备](../engine/README.md)与[解码参数](../decode/README.md)。按上述版本复现实验，计时环境变量 `FF_WORKSPACE_TIMINGS=1`。对照关闭 `FF_WORKSPACE_PIPELINE` 并去掉 `--gpu-greedy`，候选两者都开启。下面以候选第一批为例，启动服务的命令在分别继承相同环境的独立终端中执行。

```powershell
$env:FF_WORKSPACE_TIMINGS = "1"
$env:FF_WORKSPACE_PIPELINE = "1"
$env:FF_WORKSPACE_REUSE_SECONDS = "0"
$env:FF_WORKSPACE_FUNCTION_REPAIR = "1"
$env:FF_WORKSPACE_CHECK_SLOTS = "12"
python -m scripts.concurrent_study --mode pipeline1 --prepare .pytest_cache/recheck/tasks1
$env:FF_WORKSPACE_MIGRATIONS = (Resolve-Path .pytest_cache/recheck/tasks1).Path
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384 --prompt-draft --gpu-greedy
python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 18528
python -m scripts.concurrent_study --first --clients 8 --mode pipeline1 --port 18528 --out .pytest_cache/recheck/candidate1.json
```

客户端使用包含两份题集的版本。按[协议](protocol.md)分别运行 pipeline1 至 pipeline3 和 followup1 至 followup3，对应上表的文件名。固定组用 extended，旧补充组用 extra。每轮使用新的存储目录和独立的输出路径。
