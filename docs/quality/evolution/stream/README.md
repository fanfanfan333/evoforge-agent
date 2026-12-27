# 单卡工作区首次请求实测

**固定组连续三轮都达到最初基线的 10 倍。72 道新题的速度验收未通过。** 新题对照通过 59 道，上一版和候选各通过 62 道。首次运行中，每组都有相同的 5 道统计题缺失完整计量，四批都不能用于计算加速倍数。

## 新题首次执行

在[封存的 72 道题](protocol.md)上比较三个版本。A 是早期版本加共用入口修正，B 是上一版，C 是候选。相同候选只运行一次。表内数字为每批 18 道题的通过数。

| 批次 | A 对照 | B 上一版 | C 候选 | 缺少完整计量的题数，每组 |
| --- | ---: | ---: | ---: | ---: |
| 1 | [14](common1.json) | [15](previous1.json) | [15](candidate1.json) | 1 |
| 2 | [15](common2.json) | [16](previous2.json) | [16](candidate2.json) | 1 |
| 3 | [16](common3.json) | [16](previous3.json) | [16](candidate3.json) | 2 |
| 4 | [14](common4.json) | [15](previous4.json) | [15](candidate4.json) | 1 |
| 合计 | 59/72 | 62/72 | 62/72 | 5 |

| 类型 | A 对照 | B 上一版 | C 候选 |
| --- | ---: | ---: | ---: |
| [Refactory](https://github.com/githubhuyang/refactory) 学生程序修复 | 8/12 | 11/12 | 11/12 |
| [MBPP](https://huggingface.co/datasets/google-research-datasets/mbpp/tree/4bb6404fdc6cacfda99d4ac4205087b89d32030c/sanitized) 函数补全 | 8/12 | 8/12 | 8/12 |
| 分析简报 | 12/12 | 12/12 | 12/12 |
| 测试通报 | 12/12 | 12/12 | 12/12 |
| 精确统计 | 19/24 | 19/24 | 19/24 |

三组实测总时间为 21.823、14.098、12.490 秒，仅用于排查问题。没有原先通过而候选失败的题。A 到 C 新增通过的都是学生程序，B 和 C 的通过项逐题一致。候选的四道函数补全和一份学生程序没有修好。

### 速度为什么不能计分

5 道题的小数部分恰好触发卡号脱敏，原有整数列表入口无法处理。请求随即进入通用模型流程。三组的本地服务日志均显示这 5 道题分别提交两次，输入为 4861 至 4875 个 token，超过每请求 4096 的上限。总计 30 次请求被拒绝，没有推理计量。其余 428 次有计量的模型调用与服务端提示长度记录相符，`cache_n` 都为零。全部 522 次工作区提交均未复用答案。缺失的记录不按零耗时或零次调用处理。

生成完整代码仍影响整批速度。例如第 1 批的 `ref-wrong_5_058` 排队用时 0.035 毫秒，两次函数生成分别耗时 1.304 秒和 1.041 秒，最后没有通过两组测试。第 4 批的 `ref-wrong_1_283` 排队 0.013 毫秒，两次分别生成 96 和 52 个 token，耗时 2.684 秒才完成修复。

人工核读了候选的 24 份文字。通报保留了轮次、耗时和限制。分析没有将观测直接当作因果证据，但理由常常过于笼统。例如第一批账单中，15.69 的小费为 1.50，比 11.02 对应的 1.98 更低。回答没有指出这个直接反例。自动评分只检查指定格式、事实保留、判断和建议等条件。

这些是新输入，作业和写作模板有重叠。实验没有排除模型预训练时接触公开数据的可能，也没有单独识别历史经验对结果的贡献。

## 修复入口后，同一批题复测

在 `6756d70` 冻结[共同修正和复测方法](replay.md)。三组都应用 `git diff 1daddae 6756d70 -- forgeflow`。小数被遮住时，只使用脱敏文本，把不可见的小数部分分别按最小和最大可能值计算。最大值、最小值或中位数只在上下界得出同一个安全结果时返回。无法确定的请求直接提示原因。原始数字仍受脱敏保护。

| 批次 | A 秒数 | B 秒数 | C 秒数 | 通过数 A → B → C | C 相对 A | C 相对 B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | [5.676](aligned/common1.json) | [4.462](aligned/previous1.json) | [4.285](aligned/candidate1.json) | 14 → 15 → 15 | 1.32 倍 | 1.04 倍 |
| 2 | [4.804](aligned/common2.json) | [2.680](aligned/previous2.json) | [1.994](aligned/candidate2.json) | 17 → 17 → 17 | 2.41 倍 | 1.34 倍 |
| 3 | [5.467](aligned/common3.json) | [3.619](aligned/previous3.json) | [3.586](aligned/candidate3.json) | 17 → 18 → 18 | 1.52 倍 | 1.01 倍 |
| 4 | [5.255](aligned/common4.json) | [3.308](aligned/previous4.json) | [2.541](aligned/candidate4.json) | 14 → 15 → 15 | 2.07 倍 | 1.30 倍 |
| 合计 | 21.202 | 14.069 | 12.406 | 62 → 65 → 65 | **1.71 倍** | **1.13 倍** |

* 对照、上一版和候选分别通过 17、19、19 道代码题，23、24、24 道写作题。三者统计题均为 22/24。候选恢复了三道题，仍无法精确求出含被遮盖数字的一次中位数和一次求和。相比首次运行，A 多修好一份程序、少通过一份分析简报。C 相对两组对照及自身首次运行都没有逐题退步。
* 候选四批生成 1732 个 token，上版生成 1653 个，两者分别调用 69 和 68 次模型。每批最慢的都是修复任务。第三批一项隔离检查等待 1.337 秒，单题排队只用 0.021 毫秒。缩短模型生成和减少等待都影响最终耗时。
* [固定组](aligned/run1.json)三轮分别为 0.400、[0.406](aligned/run2.json)、[0.389](aligned/run3.json) 秒，54/54。相对原始基线为 10.94 倍。上版复测的中位数为 0.389 秒，比候选快 0.011 秒。历史组仍为 193/198。29 次复测的 522 条任务都没有复用答案，426 次模型调用均有计量且提示缓存命中为零。
* 运行 `python -m scripts.stream_gate --folder docs/quality/evolution/stream/aligned`。质量检查通过，四批速度均未达到 10 倍，退出码为 1。

## 为什么固定组能达到门槛

每轮向新启动的工作区提交同一批 18 道题，包括 6 道统计、6 份写作和 6 次修复。三轮是重复测量，共 54 次提交。按[事前约定](protocol.md)，候选三轮都要在 0.4375 秒以内完成，且每轮全对。

| 版本 | 第一轮，秒 | 第二轮，秒 | 第三轮，秒 | 中位数，秒 | 通过 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [最初基线](../transfer-gpu/README.md) | — | — | — | 4.375 | 50/54 |
| 上一版同机重测 | [0.509](prior1.json) | [0.403](prior2.json) | [0.408](prior3.json) | 0.408 | 54/54 |
| 本轮候选 | [0.368](run1.json) | [0.382](run2.json) | [0.401](run3.json) | 0.382 | 54/54 |

候选相对最初基线为 **11.45 倍**，相对同机重测的上一版为 **1.07 倍**。三轮单请求 P95 的中位数从 258.62 毫秒降到 226.65 毫秒。上一版同一代码在[上次实验](../latency/README.md)的中位数为 0.523 秒，跨次比较受机器状态影响。

固定题都能由程序算出统计量、保留原文事实或列出小范围改法。两版各调用模型 36 次，均输入 822 个 token、生成 36 个 token。每次推理只选一个方案。两版在这里的差别主要是响应传输。工作区完成鉴权、限流、审计和响应头处理后，直接发送事件流，省去中间转发。提交耗时中位数从 27.03 降至 20.26 毫秒，取回从 18.97 降至 16.08 毫秒。

### 对需要生成代码的请求做了什么

* 程序根据函数签名、文档和语法树提出可检查的局部改法，模型从中选择。缺少可靠候选时，先生成一行表达式。
* 如果表达式失败且预算足够，允许同时请求局部修正和完整重写。按原定顺序验证，两个请求都计入预算和性能记录。模型出错时可以保留另一路通过检查的结果，缺少推理记录的整批比较失效。
* 每次修复都要先在隔离容器中复现原始失败，改动后同时通过示例和额外测试。没有把测试或参考实现放入生成提示。

本轮沿用上一版模型解码配置。上轮在相同输出量下，8 个请求各写 256 个 token 的[吞吐提升为 7.7%](../latency/README.md#等量长文本仍需数秒)。固定组的大部分累计收益来自缩短生成和改进工作区执行流程。

## 历史题逐题回归

[上一版记录](../latency/README.md)和本次均为 **193/198**，没有已通过的题变为失败。5 道仍失败的函数补全是 `mbpp-290`、`mbpp-393`、`mbpp-143`、`mbpp-278`、`mbpp-259`。这些题均不计入 72 道新题。

| 工作区模式 | 记录 | 上一版 → 候选 |
| --- | --- | ---: |
| extra | [validation](validation.json) | 18 → 18 |
| block1 至 block3 | [old1](old1.json)、[old2](old2.json)、[old3](old3.json) | 49 → 49 |
| guided | [old-guided1](old-guided1.json) | 18 → 18 |
| latency1 至 latency4 | [tuned1](tuned1.json)、[tuned2](tuned2.json)、[tuned3](tuned3.json)、[tuned4](tuned4.json) | 72 → 72 |
| latency5 至 latency6 | [confirm-candidate1](confirm-candidate1.json)、[confirm-candidate2](confirm-candidate2.json) | 36 → 36 |

并行重试也有代价。第六批的 `mbpp-579` 需要第三个方案才通过，单题从[上次](../latency/confirm-candidate2.json)的 2.236 秒降到 1.493 秒。第五批的 `mbpp-599` 在第二次尝试就通过了，第三个方案也已生成，额外使用了 51 个 token。不同轮次的模型生成和机器负载可能变化，单题差异只用于定位耗时。

## 如何复核

运行 `python -m scripts.stream_gate`，只需本地归档即可复算。退出码 0 表示全部达标，1 表示有验收项未通过，2 表示记录缺失或无法校验。程序核对请求、计时、缓存、逐题结果、模型计量、隔离镜像、原程序失败和补丁通过两套测试的记录。归档只能检查记录内部是否一致。

### 实机复测

[输入](inputs.json)在 `976fb6f` 固定，候选在 `1daddae` 冻结。使用[上一轮实机配置与命令](../latency/README.md#实机重跑)，保留同一张 RTX 3060 Laptop 6 GB、Qwen3-4B-Instruct-2507 Q4_K_M、CUDA 12 后端、8 个模型槽、8 个客户端和 12 个一次性检查容器。服务使用本地单进程开发配置、内存存储和 SQLite WAL。每次独立启动模型、API 和空存储，关闭答案复用和提示缓存。允许使用同一批里已经完成的任务经验。

计时从首个 `POST /workspace/tasks` 开始，经过 SSE 结束标记，到所有 `GET /runs/{id}` 返回。包括推理、检查、保存和取回。加载权重、准备空容器、健康检查、登录和浏览器渲染不计时。模型与工作区均未预跑任务。

| 组 | 服务端 | 模型参数 | 工作区 |
| --- | --- | --- | --- |
| A 共同修复对照 | `6ca7b6d` 加上 `git diff b2c5761~1 b2c5761 -- forgeflow` 的三个文件改动 | `--long-generation` | 关闭上轮候选的六个开关 |
| B 上一版 | `3dfc79a` | `--direct-decode --low-latency` | 上轮候选六个开关打开 |
| C 本轮候选 | `1daddae` | 与 B 相同 | 在 B 的设置上再开 `FF_WORKSPACE_PARALLEL_REWRITE=1` |

按上轮说明准备固定版本的源数据，安装 PyArrow 和 Plotly 7.1.0。三组都用本轮评测客户端。以下为第一批候选的命令，使用新目录保存复测结果。

```powershell
python -m scripts.stream_inputs
python -m scripts.concurrent_study --mode stream1 --prepare .pytest_cache/recheck/stream1
$env:FF_WORKSPACE_MIGRATIONS = (Resolve-Path .pytest_cache/recheck/stream1).Path
$env:FF_WORKSPACE_PARALLEL_REWRITE = "1"
# 按上轮说明在该环境启动 API 和模型，服务就绪后运行
python -m scripts.concurrent_study --mode stream1 --first --clients 8 --port 18615 --out .pytest_cache/recheck/candidate1.json
```

固定组 `extended` 顺序为 prior1、run1、run2、prior2、prior3、run3。历史组按上表的名称和对应模式运行。新题 `stream1` 至 `stream4` 依次按 ABC、CBA、BCA、ACB 执行，输出名分别用 common、previous、candidate 加批号。29 份记录齐全后运行 `python -m scripts.stream_gate --folder .pytest_cache/recheck`。
