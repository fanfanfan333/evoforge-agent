<div align="center">

# EvoForge Agent

**Hermes-inspired** · 能从纠错和测试结果中学习的智能体工作区

上传文档或提交代码任务，跟踪智能体的每一步操作，检查修改结果并下载产物。

[![CI main](https://github.com/fanfanfan333/evoforge-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/fanfanfan333/evoforge-agent/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-24292f?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![React](https://img.shields.io/badge/React-19-24292f?style=flat-square&logo=react&logoColor=white)](frontend/package.json)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-24292f?style=flat-square)](forgeflow/graph/builder.py)
[![License](https://img.shields.io/badge/License-Apache--2.0-24292f?style=flat-square)](LICENSE)

[经验学习](#纠正一次下次能做对吗) · [代码修复](#代码修复与经验学习) · [界面预览](#界面预览) · [快速开始](#快速开始) · [开发与验证](#开发与验证)

</div>

EvoForge Agent 可以帮你审阅文档、修复代码，并把验证过的做法留给下一次任务。设计参考了 [Hermes Agent](https://github.com/NousResearch/hermes-agent) 的经验复用思路。

## 单张显卡，同时提交新任务能快多少？

**最新实测没有达到 10 倍，也有一道函数题退步。** 8 个客户端向空工作区提交不同任务，RTX 3060 Laptop 6 GB 运行 Qwen3 4B。每批重启服务，关闭答案复用和提示缓存。从第一次提交计到所有结果取回，包含代码测试，不含启动和登录。

| 比较对象 | 整批耗时 | 通过数 | 吞吐倍数 |
| --- | ---: | ---: | ---: |
| 新增 72 题，统一材料识别的早期版本 → 本轮 | 42.925 → 11.082 秒 | 56 → 66 | 3.87 |
| 同一批，统一材料识别的上一版 → 本轮 | 11.893 → 11.082 秒 | 67 → 66 | 1.07 |
| 固定 18 题，最初基线 → 本轮，三轮中位数 | 4.375 → 0.470 秒 | 50 → 54 次 | 9.31 |

新题里，24 道计算和 24 份简报都通过了检查。12 份学生程序全部修好，12 道从头补全函数的题只通过 6 道。新版能指出材料中具体哪两条记录推翻了结论。长函数仍要等模型生成、测试和重试，会拖慢同批请求。

两组原对照各有 12 个请求超出上下文，不能计提速。表中前两行使用事先约定的追加对照，共用同一份候选结果。270 道历史题保留原先通过的 258 道。实验开关默认关闭。[逐题数据与验收方法](docs/quality/evolution/dispatch/README.md)保留了缺测和失败记录。

<details>
<summary>查看此前的单卡实验</summary>

### 上一轮 72 道混合题

**固定组连续三轮达到 10 倍，混合新题未达到。** 同一张 RTX 3060 Laptop 6 GB 跑 Qwen3 4B，8 个客户端向空工作区提交不同请求。每轮重启服务，关闭提示缓存和答案复用。模型与隔离环境就绪后，从首次提交计到取回全部结果。

| 测了什么 | 耗时 | 通过数 | 吞吐倍数 |
| --- | ---: | ---: | ---: |
| 固定 18 题，三轮中位数，相对最初基线 | 4.375 → 0.382 秒 | 50 → 54 次 | **11.45** |
| 72 道未参与调试的新题，首次运行 | 5 道缺少计量 | 59 → 62 道 | 无效 |
| 同一批题，三组都修复入口后复测 | 21.202 → 12.406 秒 | 62 → 65 道 | **1.71** |
| 同一批复测，相对上一版 | 14.069 → 12.406 秒 | 65 → 65 道 | **1.13** |

固定题可由程序计算或列出选项，模型每次只选一个。新题要写完整函数、测试补丁，耗时明显更长。复测中，24 道代码题从 17 道通过增至 19 道，与上一版持平。另有 24 份简报通过自动检查，核读发现有些分析漏掉了数据中的反例。

首次有 5 道题的小数尾数被识别为卡号。保留脱敏后，程序能确定其中 3 道的结果，另外 2 道仍算失败。复测逐题没有新增失败。198 道历史题保持 193 道通过。上轮单独测模型同时生成 8 份等长文本时，吞吐提升 7.7%。

实验功能默认关闭。[逐题记录和复核方法](docs/quality/evolution/stream/README.md)包含失败记录、模型计量和每批耗时。运行 `python -m scripts.stream_gate` 可以复核首次结果。

### 上轮 36 道留出题

**36 道没参与调试的任务，对照通过 32 道，新版通过 36 道。** 同一张 RTX 3060 Laptop 6 GB 运行 Qwen3 4B，8 个客户端并发提交。两批用时合计从 15.195 秒降到 3.941 秒，吞吐为 **3.86 倍**。全系统尚未稳定达到 10 倍。

| 测了什么 | 之前 → 现在 | 通过数 | 吞吐倍数 |
| --- | ---: | ---: | ---: |
| 36 道留出的新题，两批合计 | 15.195 → 3.941 秒 | 32 → 36 | 3.86 |
| 固定 18 题，三轮中位数 | 同机 2.915 → 0.523 秒 | 54 → 54 | 5.57 |
| 72 道参与调试的题，四批合计 | 30.303 → 3.023 秒 | 57 → 72 | 10.02 |

新题多修好了 2 份学生提交的 Python 程序，另有 2 份数据简报通过了自动检查。程序按要求保留原始数字，模型选择分析方法或提出代码修改，修复结果必须通过隔离测试。遇到复杂函数仍要逐字生成代码，有一道题试了三次才通过，单题耗时 2.236 秒。

每轮都重启服务、清空存储，关闭答案复用和提示缓存。模型和检查容器就绪后，从首次提交计到取回全部结果。新题对照和候选都修复了数字被误脱敏的问题。固定题相对最初的 4.375 秒为 **8.37 倍**。只测模型同时生成 8 份等长文本时，吞吐提升 **7.7%**。

实验功能默认关闭。运行 `python -m scripts.latency_gate` 可复核[逐题记录、失败原因和测试方法](docs/quality/evolution/latency/README.md)。本次质量检查通过，速度检查未通过。

### 直接解码与简报格式

**固定任务吞吐为最初的 1.40 倍，未达到 10 倍。** 一张 RTX 3060 Laptop 6 GB 跑 Qwen3 4B，8 个客户端同时向空工作区提交不同任务。模型和检查容器就绪后开始计时，直到读完所有结果。没有复用答案或提示缓存。

| 本轮实测 | 对照 → 候选 | 通过数 | 结论 |
| --- | --- | --- | --- |
| 直接用主模型解码，54 道新题 | 29.176 → 29.528 秒 | 38 → 37 | 等长生成快了 7.9%，工作区反而变慢，弃用该配置 |
| 约束简报格式，另 18 道新题 | 9.261 → 4.183 秒 | 14 → 18 | 这批吞吐为 2.21 倍，新增通过均为简报 |
| 固定 18 题，三轮中位数 | 同轮 3.138 → 3.125 秒 | 54 → 54 | 和同轮对照基本持平，最初基线为 4.375 秒 |

用户要求原样保留记录并做定性分析时，实验功能在生成时限定小标题和句子格式，判断和建议仍由模型写。7 份简报共生成 7 次，之前需要 14 次。固定组没有触发该功能。18 道新题通过的是自动检查，其中一份天气简报对已有观测的描述仍有歧义。两项实验均默认关闭。[逐题结果、局限和复核命令](docs/quality/evolution/block-decoding/README.md)

### 上一轮长文本实验

**固定任务首次请求吞吐为原始基线的 1.37 倍，未达到 10 倍。** 单张 RTX 3060 Laptop 6 GB 运行 Qwen3 4B。8 个客户端向全新工作区提交不同请求，关闭答案复用和提示缓存。模型与检查容器就绪后计时，直到取回最后一份结果。

| 实验 | 对照用时 | 候选用时 | 吞吐倍数 | 任务通过 |
| --- | ---: | ---: | ---: | ---: |
| 固定 18 题，三轮中位数 | 4.375 秒 | 3.196 秒 | 1.37 | 候选 54/54 |
| 新题 54 道，三批合计 | 36.154 秒 | 24.955 秒 | 1.45 | 29 → 37 |

当用户明确要求原样列出整段记录时，程序负责保留原文，模型生成判断和复核建议。新增通过的 8 题都来自报告，编程题得分持平。另有一版格式优化在追加的 18 道新题上从 9 道提高到 12 道，但回测时丢了两道原先通过的题，已撤回。

单测模型服务，8 个并发请求各生成 256 个 token，吞吐从每秒 379 提高到 415 个 token。固定任务的 39 次模型调用里，有 32 次仅生成就超过整批目标 0.4375 秒。实验选项默认关闭。[查看长报告测试和逐题结果](docs/quality/evolution/long-generation/README.md)，在仓库根目录运行 `python -m scripts.long_gate` 可复核。

### 上一轮工作区并发实验

**还没达到 10 倍。** 单张 RTX 3060 Laptop 6 GB 跑 Qwen3 4B，8 个客户端向空工作区提交不同任务。每轮先加载模型，关闭答案复用和提示缓存，计时覆盖提交、生成、代码测试和取回结果。固定的 18 道任务跑了三轮，全部通过，整批耗时中位数为 3.219 秒。相对最初的 4.375 秒，吞吐为 **1.36 倍**，略慢于上一轮实验的 3.126 秒。

这次把候选补丁的隔离测试和模型重写并行执行。遇到明确的两条记录比较，程序保留原数值并计算排序，模型负责解释。新增 108 道未参与调试的题，逐题核对没有新增失败，新增通过的 4 道都是写作题。

| 每组 54 道新题 | 对照通过 | 候选通过 | 整批吞吐 |
| --- | ---: | ---: | --- |
| 15 个 Python 缺陷、21 份简报、18 次统计 | 42 | 45 | 三批中只有一批证据完整，为 1.53 倍 |
| 18 道函数补全、18 份简报、18 次统计 | 45 | 46 | 三批总耗时从 15.475 秒降到 12.071 秒，为 **1.28 倍** |

固定组 39 次推理中有 30 次仅生成就超过整批目标 0.4375 秒，执行排队中位数仅 0.03 毫秒。新配置默认关闭。运行 `python -m scripts.pipeline_gate` 可核验[分段用时、代码通过数和失败记录](docs/quality/evolution/pipeline/README.md)。本次验收返回 1。

### 上一轮单卡解码实验

8 个客户端提交 6 份写作、6 次统计和 6 个 Python 修复。三轮共 39 次推理，提示缓存命中均为零。

| 从提交到收齐结果 | 上次发布 | 本次优化 |
| --- | ---: | ---: |
| 三轮整批耗时中位数 | 3.231 秒 | 3.126 秒 |
| 请求 P95，取三轮中位数 | 2.776 秒 | 2.758 秒 |
| 三轮通过次数 | 54/54 | 54/54 |

相对最初固定的 4.375 秒基线，吞吐为 1.40 倍。目标是每轮在 0.4375 秒内收齐结果，39 次推理中有 28 次仅生成就超过了这个时间。

单测模型时，64 个不同请求各生成 80 个 token。相同 64 槽下，开启 `--gpu-greedy` 后耗时中位数从 6.916 秒降至 5.992 秒，吞吐为原来的 **1.15 倍**。与单槽逐个处理的 63.149 秒相比为 10.54 倍。这个探针不运行工作区、代码测试或任务验收。

新增 108 个未用于调优的任务。前 54 个按日志和记录统计，两组均通过 41 个，部分推理记录缺失。后 54 个逐题复核，两组都通过 42 个，写作 22/27、修复 20/27。三批合计用时从 39.589 秒增加到 40.528 秒，**新配置默认关闭**。

运行 `python -m scripts.decode_gate` 可核对[新增任务、失败记录与验收条件](docs/quality/evolution/decode/README.md)。未达到目标时命令返回失败。[上版推测解码实验](docs/quality/evolution/engine/README.md)保留供对照。

</details>

## 经验换个领域还能用吗？

系统先处理了 12 份软件运行记录，发现两次首稿里的数字有误。重写时保留原始记录，只让模型分析，核对通过后才把做法用于下一次。经验库里保存的是修正结果，新任务只使用自己的数据。

第一轮换成 128 份新材料，空历史通过 93 题，有历史只通过 66 题。比如用户要求先比较两桌的小费，再说明是否足以判断服务好坏。模型把第二个问题的回答放在了第一段，漏掉了比较结果。修正后，我们排除了这些记录，又抽了 128 份。

| 不同阶段使用不同的新材料 | 空历史 | 有历史 |
| --- | ---: | ---: |
| 第一轮，发现跨领域退步 | 93/128 | 66/128 |
| 第二轮，分开处理比较和判断 | 73/128 | 79/128 |
| 第三轮，程序核对数值，模型解释结论 | 58/64 | **61/64** |

**最后一轮多通过 3 题。** 其中两题本来就选对了对象，学习后按要求把代码或标本名放在了段首。另一题避免了把黎巴嫩错写成利比亚。两组各有 3 题的用车时数被误当成银行卡号，保留为失败。

三轮使用 640 条不同的公开数据记录，写作任务由项目编写。每轮内的两组使用同一版本，跨轮的题目和代码均有变化。最后一轮只支持这类对照写作的交付更符合要求，尚不能证明任意开放任务的语义判断有稳定提升。

[取样和评分规则、全部回答、失败案例与复现命令](docs/quality/evolution/transfer-gpu/README.md)

<details>
<summary>上一轮的 90 份材料与固定槽位性能测试</summary>

8 个客户端向网页工作区的 API 提交 18 个不同任务，包括 6 份写作、6 次统计、6 个 Python 缺陷修复。每轮启动新工作区，模型已加载。关闭答案复用，新版的 39 次推理都重新读取了输入。

| 三轮实测 | 上一版 | 本地连续批处理 |
| --- | ---: | ---: |
| 收齐整批结果的时间中位数 | 11.254 秒 | 6.232 秒 |
| 95% 的请求完成用时，取三轮中位数 | 10.61 秒 | 5.83 秒 |
| 通过验收的任务 | 51/54 | 52/54 |

**整批吞吐提高到 1.81 倍，未达到 10 倍。** 单独测模型，同时提交 16 个不同问题、每个生成 80 个 token，单槽到 16 槽为 6.15 倍。实际工作区还要等最长的回答、运行代码测试、保存和读取结果。

## 上一次出错，下一次能做得更好吗？

系统先处理 7 份材料，发现前两次都把数字写错了。之后遇到需要保留数字的新任务，它可以先原样列出这次的材料，再让模型写判断和建议。这个做法会跨任务使用，模型权重保持不变。

用同一个本地模型，对 90 份不同材料各跑两遍。两组都关闭答案复用，每题最多生成两次。

| 根据真实材料写交接或审查意见 | 空历史 | 有历史 |
| --- | ---: | ---: |
| 比较两个软件包维护方案的耗时 | 29/30 | 30/30 |
| 根据 Git 变更判断能否认定质量改善 | 29/30 | 30/30 |
| 把英文客服来信整理成中文交接 | 23/30 | 23/30 |
| **复核后合计** | **81/90（90.0%）** | **83/90（92.2%）** |

**多通过 2 题。** 例如，提交记录写着增加 27 行、删减 17 行。空历史时模型把净增加的 10 行说成了总改动量，工作区拦下了草稿。有历史时它保留了原始计数，并指出缺少测试结果，无法判断质量是否提高。

原评分多算了 4 题收益，包括把“无增删”判成遗漏了两个零。上表按等价表达重新计分。7 封来信触发审批，两组均计失败。这些样本参与过调试，结果只支持这批含数字的任务有小幅改善。

[实测方法、逐题回答和复现命令](docs/quality/evolution/inference/README.md)

</details>

<details>
<summary>之前的 27 份写作任务和两批性能实验</summary>

有一份报告写着，同一批 16 条任务，旧版做对 11 条，新版做对 16 条。模型却写成了“正确率无差异”。现在工作区会核对样本量和变化方向，发现冲突就要求重写。重写仍有问题，会标为草稿。

工作区还会记住自己在哪类任务上容易出错。读过 7 份计时和软件版本记录后，它发现前两份首稿都写错了数字。遇到另一份需要保留数据的材料时，就先引用本次的记录，再让模型分析。网页会显示为什么采用这种做法。模型权重不变。

我们用同一版程序和同一个本地 Qwen3 4B，分别在空历史和有历史时提交相同的新任务。两组都关闭答案复用，每题最多生成两次。

| 实际提交给工作区的任务 | 空历史通过 | 有历史通过 |
| --- | ---: | ---: |
| 根据项目记录写评审、复盘、交接 | 10/16 | 14/16 |
| 根据英文客服来信写中文交接 | 6/11 | 7/11 |
| **开放式写作合计** | **16/27（59.3%）** | **21/27（77.8%）** |

**6 份改善，1 份退步。** 3 封提到转账的来信触发审批，两组均计失败。评测检查数字、原文、结论和行动建议，仍可能漏掉语义错误。部分样本用于开发，结果只说明这批任务的变化。

另外核对了 12 张公开小票，两组都对了 12 张。这里用程序逐项相加，收益归于计算工具。

### 早期首批任务测速

8 个客户端同时提交 18 个不同任务，关闭答案复用，每轮使用新服务和空数据目录。从提交到取回全部结果计时，模型权重已经加载。

| 工作区首批任务 | 旧版 | 新版 | 吞吐变化 |
| --- | ---: | ---: | ---: |
| 读数评审、统计、代码修复，三轮中位数 | 14.600 秒 | 1.132 秒 | **12.90 倍**，两版均通过 18/18 |
| 换成需要模型生成的写作与修复任务，另含统计，两轮平均 | 12.064 秒 | 10.974 秒 | **1.10 倍**，通过 16/18 → 17/18 |

第一批可以直接比较读数、生成候选补丁，模型调用从 11 次降到 0 次。每个补丁都重新运行原项目测试。启用 12 个一次性空白容器后，API 启动中位时间增加约 1.34 秒。把这段启动时间算进去，第一批约为 4.53 倍。**全系统首请求尚未达到 10 倍。**

[查看逐题回答、失败案例和复测方法](docs/quality/evolution/fresh/README.md)

</details>

<details>
<summary>早期实验与旧版评分</summary>

我们先让本地 Qwen3 4B 处理 7 份材料，再让同一版程序分别在空历史和有历史的情况下做 40 个不同任务。两组都关闭答案复用，每题最多生成两次。

| 工作区写作任务 | 空历史 | 有历史 |
| --- | ---: | ---: |
| 容量评审、变更公告等开发样本 | 6/10 | 8/10 |
| 小票差异、平台验收等复核样本 | 2/6 | 4/6 |
| 新增的开发交接与实验评审 | 4/6 | 4/6 |
| Banking77 客服来信交接 | 7/12 | 7/12 |
| 用户未指定小标题的简报 | 3/6 | 4/6 |
| **自动验收合计** | **22/40（55%）** | **27/40（67.5%）** |

**8 题改善，3 题退步。** 测试使用真实项目记录和公开数据，按格式、事实保留和行动建议检查。自动评分漏过了“明明有题目通过，却说全部失败”的错误。开发中看过部分样本，结果还不足以证明对任意开放式任务都有效。模型权重保持不变。

**代码修复**在同一批 12 个 Python 缺陷上从 11 个提高到 12 个。新增的大小写检查修好了最后一个缺陷，补丁在隔离容器里通过测试。这项收益来自新修复方法，单独计分。

**并发性能**用 8 个客户端同时提交 18 个不同任务，首次执行从 16.69 秒降至 14.74 秒，吞吐达到上一版的 **1.13 倍**。两版都重复提交时，新版吞吐为上一版的 **6.41 倍**，其中 12 个请求复用了结果。全系统首次执行仍未达到 10 倍。

[逐题对照、失败案例与复测方法](docs/quality/evolution/transfer/README.md)

</details>

在网页「普通对话」里试试下面的任务。第一行写要求，下一行贴材料。工作区会自动组织段落。

```text
仅根据以下材料写评测简报，保留所有数字，建议如何测试真实路由能力。
路由样例共 60 条，研究 20 条、分析 15 条、执行 15 条、人工审批 5 条、结束 5 条。映射检查 60/60，只核对标签与文档的一致性，未运行模型。
```

<details>
<summary>上一轮升级记录（函数修复和材料核对）</summary>

以前，工作区修复逻辑错误主要靠替换运算符、调整常量。现在它还能让本地模型改写一个函数，再用原项目的检查验证补丁。比如一个统计不同字符的函数漏掉了“忽略大小写”，工作区给出了先转小写再去重的补丁。

| 用同一批任务比较 | 旧版通过 | 新版通过 |
| --- | ---: | ---: |
| 工作区修复 Python 缺陷，运行项目检查 | 3/12 | **11/12** |
| 写评审、复盘、成本提醒等材料分析 | 4/6 | **5/6** |
| 写教学说明、隐私问答等短文 | 4/6 | 4/6 |
| 独立实验，只看公开示例选补丁，再运行完整测试 | 10/60 | **36/60** |

**历史经验贡献了多少？** 系统按个人近期的检查结果，调整下一次先用哪种办法。60 题中，固定顺序和按经验排序都通过 36 题，新增的函数修复能力带来了主要收益。写作按指定要点和格式评分，建议是否合理仍需人工判断。

**8 个客户端同时提交 18 个不同任务**，从提交到取回全部答案，耗时从 22.37 秒降至 17.02 秒。总吞吐提高到 **1.31 倍**，每秒通过验收的任务数提高到 **3.00 倍**。首次执行没有复用旧答案。整套系统尚未达到 10 倍并发吞吐，代码修复单独跑也更耗时。

在普通对话里试试下面的任务。第一行指定材料范围和小标题，下一行粘贴材料。工作区会核对小标题和数字，发现问题会换一种办法重写一次。

```text
仅依据以下材料做复盘，分【现象】【依据】【下一步】三段，说明差值。
上午到访 32 人，下午到访 39 人。
```

[查看原始答案、失败案例、开关与复测方法](docs/quality/evolution/concurrent/README.md)

</details>

## 纠正一次，下次能做对吗？

在「普通对话」里，第一行写任务，下一行放数据。例如输入下面两行，按 Shift + Enter 换行。

```text
提取订单的编号，只输出编号。
订单编号=TR256
```

在回复下展开「教我处理同类数据」，填入 `TR256`，点「记住示例」。保持第一行不变，再用 `订单编号=PR312` 和答案 `PR312` 教一次。下一次输入 `订单编号=QX879`，工作区可以直接给出 **QX879**。示例互相矛盾或多种规则给出不同结果时，工作区会恢复普通对话。可以撤回反馈。

### 哪些任务快了，快了多少？

**在 32 条重复格式的任务上，工作区接口的中位耗时从 725 毫秒降到 55 毫秒，约快 13.1 倍。** 两个本地账号各处理 16 条测试数据，任务包括提取版本号、截取前七位、提取文件名和汇总用量。每类先用另外 3 条示例学习，模型用本机 Qwen3 4B。

| 工作区任务 | 没有经验 | 使用经验 | 怎么判定成功 |
| --- | ---: | ---: | --- |
| 普通对话，32 条 | 22/32 | **32/32** | 结果和要求的格式都正确 |
| 英文银行工单，77 类各一条 | 27/77 | **36/77** | 分到正确类别 |
| 从小票文字找总额 | 92/95 | **95/95** | 金额与标注一致 |

普通对话的 10 次改进中，9 次解决了多余说明、算式或路径问题，1 次修正了计算错误。计时从提交任务到取回最终结果，示例录入、首次加载模型和浏览器绘制另计。**13.1 倍只适用于这组学会了规则的任务**，开放式问答和代码修复没有测到同等加速。

工单和小票通过工作区接口用公开标注模拟反馈。工单改对 16 条，也改错了 7 条，仍需人工复核。小票使用转录文字，不含图片识别。只读分析不会执行正文中的转账等操作。

[查看计时和逐条答案](docs/quality/evolution/general/README.md) · [两张小票的演示](docs/quality/evolution/workspace/README.md#用两张小票试一次) · [工作区对照记录](docs/quality/evolution/general/routes.json)

## 代码修复与经验学习

一次修复可能暴露第二个错误。旧版 `requests-toolbelt` 修好标准库导入后，仍然缺少可选依赖。现在工作区会查找项目已有的备用方案，再运行原来的检查。检查不通过就保留原文件。

| 测试任务 | 对照 | 升级或学习后 |
| --- | ---: | ---: |
| 29 个旧版开源包，比较前后两个版本 | 27/29 | **29/29** |
| 60 道 Python 逻辑题，同样最多尝试 6 个局部补丁 | 11/60 | **13/60** |

开源包的提升来自修复流程改进，每个包只检查加载、常用功能和边界。逻辑题测试比较补丁尝试顺序，依据历史成功记录排序后多解出 3 题，丢失 1 题。这是局部修改工具的单独测试，和完整模型修复实验分开统计。

[查看补丁验证记录](docs/quality/evolution/general/releases.json) · [看工作区怎样学会一次修复](docs/quality/evolution/general/workspace-code.json) · [配置可修复的项目](docs/quality/evolution/workspace/README.md#网页兼容修复)

<details>
<summary>早期实验如何减少模型调用</summary>

### 修好一个项目，下次能少问几次模型？

旧版 Python 包升级到 Python 3.11 时，可能连启动都失败。例如，旧代码从 `collections` 加载 `Mapping`，新版 Python 要到 `collections.abc` 里找。

我们让 Agent 处理 4 个旧项目，再给它其他项目试一试。它在 `attrdict` 和 `Werkzeug` 里向模型求助，修改后实际运行功能检查。两个项目都指向同一个新位置，它就把这个规律记下来。

下次碰到 [urllib3 1.22](docs/quality/evolution/migrations/checked/case-03.json)，Agent 先查运行环境，确认哪些名字搬了家，再生成补丁。它会保留同一行里仍然有效的导入。**有经验和没经验生成了相同的补丁，有经验时不用再问模型。**

### 实际省了多少？

我们在 29 个会报错的旧版开源包上测试，每个包都检查加载、常用功能和边界情况。比如解析网址时，既检查端口号，也检查没有主机名的相对路径。

| 处理方式 | 修好的项目 | 调用模型 |
| --- | ---: | ---: |
| 每次都从头找修复办法 | 27 / 29 | 28 次 |
| 先查已学到的经验 | 27 / 29 | **0 次** |
| 由开发者提前写好这类修复规则 | 27 / 29 | 0 次 |

**早期实验中复用规则只节省了模型调用。** 前面 4 个学习任务共用了 2 次模型调用，另计。表中有 20 个项目曾用于改进工具。单看后来加入的 9 个新项目，两组都修好 7 个，模型调用从 8 次降到 0 次。另有 1 个本来就正常的项目，三种方式都没有修改它。

这些项目集中在同一类 Python 导入错误。对于这种已知问题，手写规则同样有效。

**怎么避免学错？** 补丁要通过全部检查才能进入本地技能草稿。复用后如果改坏了原本正常的功能，工具会丢弃这次修改。开启学习时，还会停用触发回归的旧规则，再尝试新办法。原始文件始终保留，由人决定是否应用补丁。

[看学到了什么](docs/quality/evolution/migrations/checked/learned/SKILL.md) · [看逐项结果与复现步骤](docs/quality/evolution/migrations/README.md) · [离线复核](#离线复核)

</details>

<details>
<summary>其他实验和历史修复记录</summary>

- 对本项目一次误判测试成功的历史缺陷，原版有 3 项检查失败，基线修复后仍有 2 项失败，候选补丁通过全部 5 项。[缺陷](examples/evolution/verdict.json) · [补丁](docs/quality/evolution/replay/demo/1/0000-F/patch.diff) · [独立测试](docs/quality/evolution/replay/demo/1/0000-F/receipt.json) · [草稿 PR #29](https://github.com/fanfanfan333/evoforge-agent/pull/29)
- [通用 Python 修复](docs/quality/evolution/adaptive/README.md)从 60 题通过 44 题降至 43 题，继续使用原策略。
- [人工构造的运算符错误](docs/quality/evolution/operators/README.md)共 161 题。学习前精确还原 24 题，两次学习后分别还原 50 题和 47 题。

[完整评测记录](docs/quality/evolution/README.md) · [历史实验复现](docs/operations/evolution.md)

</details>

## Skill 实测

2026-10-18，使用本地 Ollama `qwen3:8b` 对同一批 20 个单文档审阅案例分别执行一次。启用修订后的 Skill 后，20 个案例仍全部通过，模型调用从 40 次降至 21 次。

| 实际指标 | 无 Skill | 修订 Skill |
| :--- | ---: | ---: |
| 通过案例 | 20 / 20 | 20 / 20 |
| 总 Token | 63,955 | **44,904（减少 29.8%）** |
| 模型调用 | 40 | **21** |
| 工具调用（含报告） | 40 | 41 |
| 各案例耗时之和 | 259.474 秒 | 190.405 秒 |

Skill 将读取原文等只读步骤放到规划前执行，仍受父任务权限、工具白名单、预算和取消控制。该实验没有分别测量指令和准备步骤的贡献，节省比例仅适用于这批案例。业务候选仍为草稿。读取器后续修复通过了 41 次读取回放，尚未重新执行全部模型任务。

[逐案例实测 CSV](docs/quality/skill-paired-cases-2026-10-18.csv) · [机器可读汇总](docs/quality/skill-benefit-summary-2026-10-18.json) · [方法、失败实验与限制](docs/quality/skill-incremental-benefit-2026-10-18.md) · [此前无收益的对照](docs/quality/skill-verification-2026-10-17.md)

## 界面预览

![改名前的对话工作区中的真实模型回答与任务状态](docs/images/conversation-live.png)

[截图来源与运行环境](docs/images/README.md)

<details>
<summary>查看本地演示界面 · 内存存储与 mock 模型</summary>

2026-11-25 使用内置演示账号登录。智能任务页展示空状态，技能中心展示预置示例。

<table>
  <tr>
    <td width="50%"><strong>对话工作区</strong><br><a href="docs/images/home-chat.png"><img src="docs/images/home-chat.png" alt="对话工作区首页：新建对话与任务输入" width="100%"></a></td>
    <td width="50%"><strong>智能任务</strong><br><a href="docs/images/tasks.png"><img src="docs/images/tasks.png" alt="智能任务页：运行列表与任务产物（空态）" width="100%"></a></td>
  </tr>
  <tr>
    <td colspan="2"><strong>技能中心</strong><br><a href="docs/images/skills.png"><img src="docs/images/skills.png" alt="技能中心：预置示例技能列表" width="100%"></a></td>
  </tr>
</table>

</details>

<details>
<summary>查看技能导入、文件管理与实际模型回答 · Ollama</summary>

2026-10-18 使用 React、API、数据库和本地 Ollama 拍摄。技能包处于待确认草稿状态。

<table>
  <tr>
    <td width="50%"><strong>技能中心</strong><br>以操作指令组织可复用能力，管理技能、版本与候选经验。</td>
    <td width="50%"><strong>文件与数据</strong><br>集中管理上传资源，按名称和类型查找、预览与选择文件。</td>
  </tr>
  <tr>
    <td><a href="docs/images/skills-live.png"><img src="docs/images/skills-live.png" alt="实际运行的技能中心：导入技能包保持草稿" width="100%"></a></td>
    <td><a href="docs/images/files-live.png"><img src="docs/images/files-live.png" alt="实际上传并解析的公开样例文件" width="100%"></a></td>
  </tr>
  <tr>
    <td><strong>新对话</strong><br><a href="docs/images/workspace-live.png"><img src="docs/images/workspace-live.png" alt="实际运行的新对话工作区" width="100%"></a></td>
    <td><strong>真实模型回答</strong><br><a href="docs/images/conversation-live.png"><img src="docs/images/conversation-live.png" alt="Ollama 实际回答与折叠的任务完成情况" width="100%"></a></td>
  </tr>
</table>

</details>

## 核心能力

| 能力 | 实现方式 |
| :--- | :--- |
| **多智能体协作** | Supervisor 调度 Researcher、Analyzer 与 Executor。只读专家支持单次委派或 2–4 路并行委派，服务端校验权限和预算并隔离失败。[评估记录](docs/quality/multi-agent-assessment-2026-10-29.md) |
| **Skill 管理** | 导入、试运行、评估、发布和回滚。关键词与向量检索通过 RRF 合并，再按能力和权限筛选。 |
| **记忆与上下文** | 统一召回记忆、技能和任务经验，去重、排序并限制上下文预算。可接入 OpenViking。 |
| **工具执行** | 集中处理超时、熔断、重试与日志脱敏。写操作结果不确定时停止自动重试。 |
| **权限与治理** | RBAC、人工审批、审计和出站请求防护。PostgreSQL 使用独立迁移账户与运行账户，强制行级安全策略隔离租户。 |
| **业务连接** | 包含 GitHub、Jira、HubSpot、Salesforce、ServiceNow、SAP、QuickBooks 和 Microsoft Graph 连接器。 |

### 技能如何成为可复用能力

```text
任务经验 → 候选整理 → 明确输入、输出与边界 → 评估 / 审批 → 技能发布
                                                               ↓
新任务 → 权限与能力筛选 → 技能检索 → 工具执行 → 结果校验 → 文件交付
```

导入的技能包先保存为草稿。读取包内资源时不执行脚本。恢复任务时会核对技能版本和内容哈希，发现变化即停止。[实施与验证记录](docs/quality/professional-agent-implementation-status.md)

## 技术架构

```mermaid
flowchart TB
    UI[React 对话工作区 / 技能 / 文件管理] --> API[FastAPI · 鉴权与任务入口]
    API --> WS[工作区任务运行时]
    API --> LG[LangGraph 业务工作流]
    LG --> S[Supervisor]
    S --> R[Researcher]
    S --> A[Analyzer]
    S --> E[Executor]
    R --> S
    A --> S
    E --> S
    S --> H[人工审批]
    H --> E
    WS --> T[MCP 工具 / 文档处理 / 代码任务]
    E --> T
    API --> C[技能与上下文服务]
    C --> OV[OpenViking 集成]
    C --> DB[(PostgreSQL / pgvector)]
    LG --> DB
    WS --> DB
    T --> O[校验与产物交付]
```

工作区任务由运行时直接管理。命名业务工作流通过 LangGraph 调度智能体，并在需要审批时暂停。

| 层级 | 技术 |
| :--- | :--- |
| 前端 | React 19、TypeScript、Vite、TanStack Query / Router |
| API 与编排 | Python、FastAPI、Pydantic、LangGraph |
| 工具与协议 | FastMCP、MCP、A2A |
| 模型 | Ollama、OpenAI 兼容接口、用于离线开发的 mock 模型 |
| 存储与记忆 | PostgreSQL、pgvector、OpenViking 集成 |
| 工程化 | pytest、Playwright、Ruff、mypy、Docker Compose、GitHub Actions |

## 快速开始

以下命令检出包含经验学习实验的分支。已有该版本代码时，直接进入仓库根目录，按需选择下列入口。

```bash
git clone --branch codex/forgeflow-evolution-20261218 https://github.com/fanfanfan333/evoforge-agent.git
cd evoforge-agent
```

### 离线复核

使用 Python 3.12 创建虚拟环境。安装依赖后可以复算实验记录，无需启动数据库、Docker 或模型服务。

```bash
python -m venv .venv
# Bash
source .venv/bin/activate
# Windows PowerShell 请改用 .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,ollama]"
python -m pytest -q tests/unit/test_workspace_learning_evidence.py tests/unit/test_workspace_benchmarks.py
python -m scripts.migration_report docs/quality/evolution/migrations/checked
python -m pytest tests/unit/test_migration_agent.py tests/unit/test_operator_learning.py tests/unit/test_adaptive_repair.py --no-cov -q
```

管理员[配置受信任项目](docs/quality/evolution/workspace/README.md#网页兼容修复)后，有代码执行权限的用户可以在网页选择「代码修复」。工作区自动尝试已验证的规则，展示补丁和检查结果，原文件不变。也可[在命令行使用](docs/quality/evolution/migrations/README.md#在自己的项目上试用)。

### Docker Compose 启动完整工作区

安装 Docker 和 Compose。首次使用时将 [.env.example](.env.example) 复制为 `.env`，保留已有的本地配置。Bash 使用 `cp .env.example .env`，PowerShell 使用 `Copy-Item .env.example .env`。

| 配置 | 本地开发设置 |
| --- | --- |
| `POSTGRES_PASSWORD` / `POSTGRES_RUNTIME_PASSWORD` | 为迁移账户和受限运行账户分别设置不同密码。建议使用随机十六进制串，避免连接串转义问题。 |
| `API_SECRET_KEY` / `MCP_SERVICE_SECRET` | 分别生成两个独立密钥。可运行两次 `openssl rand -hex 32`，每次使用一个结果。 |
| `DEV_LOGIN_PASSWORD` | 替换示例值，用于本地开发登录。 |
| `LLM_PROVIDER` | 仅体验界面和流程时选 `mock`。使用本地模型时选 `ollama`，并配置下面两项。 |
| `OLLAMA_BASE_URL` | 填写容器可访问的地址。Docker Desktop 通常使用 `http://host.docker.internal:11434`，容器内的 `localhost` 指向容器自身。 |
| `OLLAMA_MODEL` / `OLLAMA_MODEL_STRONG` | 两项都填写已下载的模型名，需要时可设为同一模型。 |

```bash
docker compose --profile migration config --quiet
docker compose up -d postgres
docker compose --profile migration run --rm migrate
docker compose up -d --build mcp_server api frontend
```

打开[对话工作区](http://localhost:8501)，用 `manager-1` 和自设的 `DEV_LOGIN_PASSWORD` 登录。可通过[健康检查](http://localhost:8000/health)确认 API 已启动，或查看 [API 文档](http://localhost:8000/docs)。共享环境应关闭开发登录并配置正式身份认证。

### 本地开发

不使用 Docker 时，先按[离线复核](#离线复核)安装 Python 依赖，在已激活的虚拟环境中启动后端。以下 Bash 命令使用内存存储和 mock 模型，重启后数据清空。

```bash
read -rs -p 'Local login password: ' DEV_LOGIN_PASSWORD
export DEV_LOGIN_PASSWORD
export API_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export MCP_SERVICE_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
STORAGE_BACKEND=memory DEV_LOGIN_ENABLED=true LLM_PROVIDER=mock \
  python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 8010
```

在另一个终端用 Node.js 22.12+ 启动前端。打开 [Vite 开发页面](http://localhost:5173)，`/api` 请求默认转发至后端 8010 端口。

```bash
cd frontend
npm ci
npm run dev
```

OpenViking 需单独配置。更多集成与部署选项见[文档中心](docs/README.md)。

## 开发与验证

安装上述 Python 和前端依赖后，在仓库根目录执行以下命令。

| 命令 | 覆盖范围 |
| --- | --- |
| `make check` | 后端静态检查、格式、类型、单元与集成测试 |
| `make check-full` | 追加存量 lint 检查、API 契约、前端 lint、构建与浏览器测试 |
| `make realstack` | 使用真实 PostgreSQL 和 Ollama 的本地测试，需单独配置 |

真实栈测试需要先启动数据库并执行迁移，再设置 `FORGEFLOW_REAL_STACK=1` 和 `POSTGRES_MIGRATION_URL`。后者供测试侧核对和清理数据，应用继续使用受行级安全策略约束的运行账户。[完整测试说明](docs/testing.md)

## 项目结构

项目原名 ForgeFlow。为了兼容已有部署，Python 导入路径和环境变量前缀保持不变。历史截图与实验回执保留原名。

```text
forgeflow/
├── api/            API 与任务入口
├── graph/          LangGraph 编排
├── agents/         Supervisor / Researcher / Analyzer / Executor 与工具执行桥
├── runtime/        工作区任务运行时（含并行委派、事件日志）
├── skills/         技能检索、评估、版本管理与导入修复规则
├── memory/         任务记忆存储与召回
├── context/        上下文预算与 OpenViking 集成
├── experience/     任务经验、提示策略学习与运算符修复
├── evaluation/     修复验证、版本选择与交付检查
├── documents/      文档处理与修改校验
├── models/         模型提供方（Ollama、OpenAI 兼容接口、mock）
├── mcp/            工具服务与客户端
├── connectors/     企业系统连接器
├── sandbox/        代码执行沙箱后端
├── hitl/           人工审批
└── governance/     权限策略与执行治理
frontend/           React 应用
alembic/            数据库迁移
tests/              后端测试与测试样例
scripts/            开发、验证与运维工具
docs/               架构、部署与质量记录
```

## 能力边界

- 工作区执行以单 API 进程为当前运行约束。数据库检查点与事件持久化不等于已经完成分布式调度、跨实例取消和生产容灾验收。
- `sales_ops` 是已接线的参考工作流。`support_ops` 与 `finance_recon` 保留为模板，不能直接当作已验收的业务系统。
- 企业连接器的实际使用需要对应账号、凭证与沙箱验证。仓库包含实现，并不代表所有外部系统都已完成线上联调。
- 代码执行的隔离强度取决于配置的运行后端。当前不宣称具备 microVM 隔离。
- 安全控制与回归测试持续完善，具体已修复项和剩余限制见 [安全整改记录](docs/quality/security-audit-remediation-2026-10-10.md)。

## 文档与贡献

[架构说明](docs/architecture.md) · [文档中心](docs/README.md) · [测试说明](docs/testing.md) · [离线部署](docs/deployment/AIRGAPPED.md) · [贡献指南](CONTRIBUTING.md) · [安全策略](SECURITY.md)

采用 [Apache License 2.0](LICENSE)。
