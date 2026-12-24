# 单卡长文本生成和工作区实测

**未达到 10 倍，默认配置未变。** 保留的实验配置在 54 道新题上从 29 道提高到 37 道，整批吞吐为原来的 1.45 倍。全部新增通过来自报告。相同生成长度下，模型服务吞吐提高约 9.3%。工作区的收益还包括减少重复抄写。

## 怎么测的

单张 RTX 3060 Laptop 6 GB，Qwen3 4B Instruct 2507 Q4_K_M，八个客户端、八个推理槽，单请求上下文上限 4096，总活动池 16384，十二个一次性 Docker 检查容器。每次启动新模型服务和空工作区，不预跑任务，关闭答案复用、提示缓存和空闲槽保留。模型加载、容器准备、登录不计时。工作区从提交任务计到所有结果读完，覆盖代码运行、事件等待和结果持久化。

在 a0b2287 固定[首批题集](inputs.json)和[协议](protocol.md)，在 1f7651f 冻结实验代码。默认对照取自 33b0d3a，保留原有的当前请求内推测解码。候选使用四个 CPU 线程、GPU 贪心采样，在当前序列中匹配五个 token，最多提议七个后续 token，由目标模型核验。工作区另开启并行验证和长报告处理。各组可用同批内已完成任务的经验。没有把组合改动的效果归于某个单独参数。

## 模型服务和固定工作区

八条不同的长文请求同时生成，每条只测前 256 个 token。每次重启后测一轮，三轮均无提示缓存命中。该测试只衡量固定输出量下的速度，不把截断文本交付给用户或计入任务得分。

| 模型测试 | 第一轮秒数 | 第二轮秒数 | 第三轮秒数 | 每秒生成量，取中位数 |
| --- | ---: | ---: | ---: | ---: |
| 对照 | [5.3997](probe-control1.json) | [5.3438](probe-control2.json) | [5.6240](probe-control3.json) | 379.28 token |
| 候选 | [4.9252](probe-candidate1.json) | [5.0740](probe-candidate2.json) | [4.9405](probe-candidate3.json) | 414.53 token |

固定 18 题的三轮总用时分别为 [3.196](run1.json)、[3.310](run2.json)、[2.997](run3.json) 秒，54 次全部通过。[旧补充组](validation.json)保持 17/18。相对最初的 4.375 秒基线，固定组吞吐为 1.37 倍。与[上一轮](../pipeline/README.md)的 3.219 秒相比，中位数只缩短了 23 毫秒，不能排除运行波动。

三轮最慢的都是合并决策备忘，单次生成分别耗时 2.202、1.908、2.206 秒。执行排队中位数 0.03 毫秒，代码检查等待中位数 404 毫秒。39 次模型调用中，32 次仅生成就超过整批目标 437.5 毫秒。计时区间互有重叠，不能直接相加。

## 未参与调试的报告、编程和统计

每批包含六份核查报告、六道 MBPP 函数补全和六次统计。报告来自 Plotly 的人口、餐厅账单、共享用车数据，每份需要按原顺序保留六条记录。统计使用独立的鸢尾花测量值。编程题沿用[固定 MBPP 数据集及隔离检查方法](../pipeline/README.md)，排除已使用题号。题型模板为项目编写，数据行和编程输入均未用于调试。没有使用线上用户流量。

| 批次 | 对照秒数 | 候选秒数 | 吞吐倍数 | 通过数 |
| --- | ---: | ---: | ---: | ---: |
| 一 | [12.542](control1.json) | [7.421](candidate1.json) | 1.69 | 9 → 12 |
| 二 | [11.999](control2.json) | [8.974](candidate2.json) | 1.34 | 10 → 13 |
| 三 | [11.613](control3.json) | [8.560](candidate3.json) | 1.36 | 10 → 12 |
| 合计 | 36.154 | 24.955 | 1.45 | 29 → 37 |

逐题无回退。编程 11/18、统计 18/18 均持平。报告从 0/18 提到 8/18，提交到取回的中位时间从 10.075 秒降到 6.512 秒。报告生成量从 10,100 降到 4,590 个 token，但调用次数从 33 增至 36，候选的 18 份报告全部重试过。两组所有任务分别有 58 和 61 次模型调用，缓存命中均为零。

对照有 6 份报告达到服务端完成状态，候选有 12 份。独立评分还要求记录逐条一致、标题完整、判断与证据局限符合题意、复核方法具体。评分器用预先固定的关键词和长度规则，不能保证完整语义正确。部分用车时数触发了入口脱敏，无法逐字恢复的记录仍算失败。没有放宽脱敏或删题。结果仅适用于这种要求原文与分析并列的报告。

## 撤回的格式调整

在 5a54d1e 冻结[另 18 道题](confirm.json)，再在 013652b 修改格式提示。新题从[对照 9/18，12.647 秒](confirm-control1.json)变为[调整后 12/18，8.556 秒](confirm-candidate1.json)。回测前面三批，报告调用从 36 次降到 26 次，但[第一批第 7 题](replay1.json)和[第三批第 10 题](replay3.json)退步。[第二批](replay2.json)及其他题的进步不能抵消回退。已撤回该版，工作区运行时保留 1f7651f 的实现。

保留版[复测追加的 18 题](confirm-retained1.json)通过 11 道，较对照增加两份报告，没有逐题回退。复测不计为首次请求加速证据。

## 复核与复现

在仓库根目录运行 `python -m scripts.long_gate`。程序重算每道题得分、逐题回退、模型生成量和耗时。全部通过返回 0，本次未达标返回 1，归档无效返回 2。使用 `--folder` 指向同名的新记录。运行 `python -m scripts.long_inputs` 可用固定历史、Plotly 7.1.0 和[原始 MBPP 文件](../operators/README.md)重建题集。每题每组仅运行一次，结果不代表不同硬件或其他流量的速度保证。

实机设置沿用[工作区并发测试](../pipeline/README.md)。客户端用当前版本，服务端分别用上面列出的版本。候选命令如下，服务在独立终端中运行。固定长度探针和工作区请求各自重启模型，禁止在同一服务预跑。

```powershell
$env:FF_WORKSPACE_COMPACT_GENERATION = "1"
$env:FF_WORKSPACE_PIPELINE = "1"
$env:FF_WORKSPACE_TIMINGS = "1"
$env:FF_WORKSPACE_REUSE_SECONDS = "0"
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384 --long-generation
python -m scripts.inference_probe --long --out .pytest_cache/recheck/probe-candidate1.json

python -m scripts.concurrent_study --mode long1 --prepare .pytest_cache/recheck/long1
$env:FF_WORKSPACE_MIGRATIONS = (Resolve-Path .pytest_cache/recheck/long1).Path
python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 18528
python -m scripts.concurrent_study --first --clients 8 --mode long1 --port 18528 --out .pytest_cache/recheck/candidate1.json
```

对照将 `--long-generation` 换成 `--prompt-draft`，关闭两个实验开关。按协议运行 long1 到 long3、confirm、extended 和 extra，各用对应项目目录和新的空存储。复现撤回版的回测时使用 013652b 的运行时。
