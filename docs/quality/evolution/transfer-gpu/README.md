# 单卡首次请求与新领域迁移

## 可复查的先后顺序

1. 在上一版 [fdd5add](https://github.com/fanfanfan333/evoforge-agent/commit/fdd5add) 上建立三轮基线。
2. 在 [f211887](https://github.com/fanfanfan333/evoforge-agent/commit/f211887) 固定 [128 份材料的抽样和判分程序](../../../../scripts/unseen_domains.py) 与 [有序输入摘要](manifest.sha256)。只检查了数据表结构、样本数量和摘要，运行时开发没有读取选中的样本内容。此后仅给取样列表补了类型注解。
3. 在旧版工作区的真实推理记录上开发。按顺序提交 [12 份软件监控复盘](practice.json)，第 1、4 份首稿未通过，第二次通过。随后 8 份直接采用保留原始记录的办法。提交 [cb871ab](https://github.com/fanfanfan333/evoforge-agent/commit/cb871ab) 后冻结运行时、经验和评分。
4. 各运行一次空历史和有历史。每批 16 题、8 个客户端，奇数批先跑空历史，偶数批反过来。每批重启 API，空历史使用新目录，有历史只读训练后的经验，评测中没有追加学习。评测程序只给 API 提交任务说明和材料。调用真实 Qwen3 4B，无人工选答案，保留失败和重试。

## 学习前后

数据来自 Plotly 7.1.0 自带的 Gapminder、tips、carshare、stocks。每个领域按固定种子抽取 64 条互不重复的源记录，两条组成一个任务。桌号、区域和行情记录标签由程序分配，行情为归一化数值。每个领域用一个不同的中文指令，请模型整理记录、比较指标，并说明证据能否支持更广泛的结论。这是未参与调试的真实数据加自编任务，四个领域共用相近的对照结构。指令和评分规则开发前已知，不能视为任意用户流量或第三方盲评。

### 第一轮，历史经验造成退步

| 领域 | 空历史 | 有历史 | 改善 | 退步 |
| --- | ---: | ---: | ---: | ---: |
| 人口记录 | 29/32 | 26/32 | 2 | 5 |
| 餐厅账单 | 28/32 | 0/32 | 0 | 28 |
| 共享出行 | 28/32 | 29/32 | 1 | 0 |
| 行情读数 | 8/32 | 11/32 | 10 | 7 |
| 合计 | **93/128** | **66/128** | **13** | **40** |

模型调用从 209 次减到 128 次，成功率却下降了 21.1 个百分点。以 tips/194/55 为例，模型保留了账目，随后直接回答“尚不能确定服务质量存在差距”，漏掉了哪桌小费更低。迁移策略把后一个决策问题提前到了比较段，补回原始记录后又用删掉首段的标题列表核对全文，漏检了错误。

| 批次 | 空历史 | 有历史 |
| --- | --- | --- |
| 1 | [逐题回答](cold1.json) | [逐题回答](learned1.json) |
| 2 | [逐题回答](cold2.json) | [逐题回答](learned2.json) |
| 3 | [逐题回答](cold3.json) | [逐题回答](learned3.json) |
| 4 | [逐题回答](cold4.json) | [逐题回答](learned4.json) |
| 5 | [逐题回答](cold5.json) | [逐题回答](learned5.json) |
| 6 | [逐题回答](cold6.json) | [逐题回答](learned6.json) |
| 7 | [逐题回答](cold7.json) | [逐题回答](learned7.json) |
| 8 | [逐题回答](cold8.json) | [逐题回答](learned8.json) |

### 第二轮，修正后换用新数据

先在 [2255ae9](https://github.com/fanfanfan333/evoforge-agent/commit/2255ae9) 排除第一轮的所有源行，另行固定[新输入摘要](reserve.sha256)。前四个领域各 20 题，另加风向观测和选区汇总各 24 题。新增领域同样来自 Plotly，风向样本编号用数据行号，地区采用临时标签。四个旧领域的任务说明已经用于诊断，第二轮的记录内容均未用于开发，另两个领域的说明和取样规则在修改前固定。

[144a742](https://github.com/fanfanfan333/evoforge-agent/commit/144a742) 把比较和判断分开处理，在组装答案后按完整标题检查记录，并在选指标时排除随后提出的推断问题。两组继续使用相同的空库或原训练库。评分函数未变。不同批次的难度可能不同，只在同一批内比较学习前后。

| 第二轮 | 空历史 | 有历史 | 改善 | 退步 |
| --- | ---: | ---: | ---: | ---: |
| 人口记录 | 13/20 | 19/20 | 6 | 0 |
| 餐厅账单 | 8/20 | 0/20 | 0 | 8 |
| 共享出行 | 17/20 | 17/20 | 0 | 0 |
| 行情读数 | 19/20 | 10/20 | 0 | 9 |
| 风向观测 | 8/24 | 15/24 | 10 | 3 |
| 选区汇总 | 8/24 | 18/24 | 10 | 0 |
| 合计 | **73/128** | **79/128** | **26** | **20** |

第二轮提高 4.7 个百分点，调用 201 → 160 次。餐饮题中出现了只写“甲桌。”的极短判断，未达到预先规定的 4 字要求。行情题中模型会用日期代替用户指定的记录标签。保留原评分，不能从两组的总分推断所有领域都受益。

| 批次 | 空历史 | 有历史 |
| --- | --- | --- |
| 1 | [逐题回答](reserve-cold1.json) | [逐题回答](reserve-learned1.json) |
| 2 | [逐题回答](reserve-cold2.json) | [逐题回答](reserve-learned2.json) |
| 3 | [逐题回答](reserve-cold3.json) | [逐题回答](reserve-learned3.json) |
| 4 | [逐题回答](reserve-cold4.json) | [逐题回答](reserve-learned4.json) |
| 5 | [逐题回答](reserve-cold5.json) | [逐题回答](reserve-learned5.json) |
| 6 | [逐题回答](reserve-cold6.json) | [逐题回答](reserve-learned6.json) |
| 7 | [逐题回答](reserve-cold7.json) | [逐题回答](reserve-learned7.json) |
| 8 | [逐题回答](reserve-cold8.json) | [逐题回答](reserve-learned8.json) |

### 第三轮，把比较和解释拆开

[4f6379b](https://github.com/fanfanfan333/evoforge-agent/commit/4f6379b) 再次排除已用记录并[固定 64 对新输入](final.sha256)。除人口、餐饮和共享出行之外，加入新的鸢尾花测量数据。行情、风向和选区不在第三轮中。没有用这一轮结果回调参数。

[bacca19](https://github.com/fanfanfan333/evoforge-agent/commit/bacca19) 中，若任务明确把比较和证据判断分成两段，且指标、单位、对象和方向可以核对，系统在调用纠错策略时直接比较原始数值并写出完整结论，让模型单独回答剩下的解释问题。没有经验时，首稿失败也可以触发同一纠错方案。不是每次都需要重试。两组的模型、验证器和每题最多两次生成的限制相同。

| 第三轮 | 空历史 | 有历史 | 改善 | 退步 |
| --- | ---: | ---: | ---: | ---: |
| 人口记录 | 14/16 | 16/16 | 2 | 0 |
| 餐厅账单 | 16/16 | 16/16 | 0 | 0 |
| 共享出行 | 13/16 | 13/16 | 0 | 0 |
| 鸢尾花测量 | 15/16 | 16/16 | 1 | 0 |
| 合计 | **58/64** | **61/64** | **3** | **0** |

空历史组在首稿出错后有 24 题由程序完成比较，有历史组为 61 题。模型调用 91 → 67 次，交付合规率 90.6% → 95.3%。三道变化题均未满足原定段首要求。对照原文看，iris/77/47 先写“花瓣宽度更大的标本是”再写标本甲，gapminder/617/743 用伊拉克代替 IRQ，这两份首稿的比较方向已经正确。gapminder/1167/874 同时将 LBN 所指的黎巴嫩错写为利比亚，有历史组沿用原代码避开了这一错误。不能将三道改善都归为理解力提升。

两组同样未通过的三题是 carshare/213/153、220/51、240/192。实际响应中用车时数的小数部分被脱敏器标为疑似银行卡号，记录无法完整保留。未关闭保护，也未按原始输入补分。第三轮没有覆盖第二轮退步的行情任务，尚不能判断该领域是否恢复。

| 批次 | 空历史 | 有历史 |
| --- | --- | --- |
| 1 | [逐题回答](final-cold1.json) | [逐题回答](final-learned1.json) |
| 2 | [逐题回答](final-cold2.json) | [逐题回答](final-learned2.json) |
| 3 | [逐题回答](final-cold3.json) | [逐题回答](final-learned3.json) |
| 4 | [逐题回答](final-cold4.json) | [逐题回答](final-learned4.json) |

自动评分逐项核对标题、数据和对象的对应关系、数字是否来自原文、比较段开头和推断限制。语言有多种正确表达，精确匹配可能错拒，关键词也可能漏掉自相矛盾的结论。比如比较段先写对了对象，后面的理由仍可能错误。API 完成或历史规则被调用都不直接计分。三轮共用 640 条互不重复的记录，运行时代码不同，不能把三轮加总成一个学习成功率。

[学习策略](../../../../forgeflow/experience/record_pairs.py)对比原始记录和实际交付的各行数据。首稿未通过时，系统保留当前原始记录、复核能够唯一识别的比较指标，再让模型重写判断。最近 24 份不同材料里至少两次修正有效，且有效比例达到三分之二，下次才优先采用。最近四次应用里失败两次会暂停这一策略。经验表按用户和租户隔离，策略只记录材料指纹、运行号和结果，真实原文来自当前任务。原有精度保护仍然工作，主比较衡量的是全部经验的联合效果。

## 工作区首次提交

同一台 RTX 3060 Laptop 6 GB，同一份 Qwen3 4B Instruct 2507 Q4_K_M。[沿用上一轮](../inference/README.md) 的 8 个客户端、8 个执行槽和 12 个一次性空白 Docker 检查容器。每轮新 API、新数据目录，权重常驻。从提交任务计到收齐所有结果，含 SSE、推理、保存、容器中代码测试和结果读取。排除模型加载、API 启动、登录和浏览器渲染。

每轮同样 18 个不同任务，含 6 项开放写作、6 项统计、6 项 HumanEvalPack 修复。服务和请求禁用提示缓存，关闭答案复用。动态分配允许活动序列共用显存池，后端支持前缀共享。本次记录逐次核对零缓存命中。统计由程序计算。代码修复两版每轮均通过 6/6，未降低验证要求。

| 配置 | 三轮整批秒数 | 中位数 | P95 中位数 | 通过 | 推理次数 |
| --- | --- | ---: | ---: | ---: | ---: |
| 上一版固定槽位 | [6.896](old1.json)、[7.054](old2.json)、[5.796](old3.json) | 6.896 | 6.367 | 52/54 | 40 |
| 动态分配 | [4.375](fast1.json)、[4.208](fast2.json)、[5.004](fast3.json) | 4.375 | 3.134 | 50/54 | 41 |

整批吞吐 **1.58 倍**。同样的 18 个请求需要在 0.690 秒内完成才能达到本轮目标。新版有三份发布提醒和一份合并意见没命中原评分词表，例如“不宜外推”与“再评估合并”。保留原分。以往测试使用过这组输入，只用来比较性能及回归情况。动态分配和简洁写作提示一起变化，不能把提升全部归因于显存分配。

上表的新版为第一轮的 cb871ab。后续两轮调整了成对记录的比较逻辑。[最终版本追加一轮](confirm.json) 4.398 秒，通过 17/18，未与前三轮合并。此前还试过把修复限定为单行、写作限为短句，试跑只通过 15/18，已放弃。

## 仅模型生成

每条独立生成 80 个 token，服务和请求关闭提示复用，逐条核对输入用量、实际生成数和缓存计数。32 条共 2,656 个输入 token、2,560 个输出 token，64 条共 5,431 个输入 token、5,120 个输出 token。这项测试有上限截断，不计任务成功率。每种配置一轮。

| 并发提交 | 1 槽 | 8 槽 | 16 槽 | 32 槽 | 64 槽 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 32 | [32.500](wide1.json) | [6.748](wide8.json) | [4.633](wide16.json) | [4.048](wide32.json) | — |
| 64 | [64.420](large1.json) | [13.301](large8.json) | — | — | [7.170](large64.json) |

64 个并发请求时，1 槽到 64 槽约 **8.99 倍**，8 槽到 64 槽约 1.86 倍。这是模型吞吐，不能用来宣称工作区加速 8.99 倍。

将逻辑批大小改为 4096、物理子批改为 1024、两项线程数设为 4 的补充测试中，[64 槽](large-prefill.json) 为 7.158 秒。工作区三轮 [4.707](sized1.json)、[4.569](sized2.json)、[4.353](sized3.json) 秒，中位数未改善，因此没有采用这组配置。

另一组把活动池调到 12,288 token 并将 K 和 V 都设为 f16 的[64 槽测试](large-f16.json)耗时 9.120 秒，慢于 q8_0。

## 复现

不启动模型也可用以下命令按预先固定的规则重算原始证据。

```powershell
python -m scripts.report_transfer_gpu
python -m pytest -q tests/unit/test_transfer_gpu.py
```

重跑模型时沿用[本地服务和隔离目录配置](../inference/README.md)。新配置在固定的 16,384 token 池中按需分配，每个请求最多 4,096 token。8 个请求同时达到上限时可排队或抢占，长上下文吞吐未测。旧版使用 8 个独立的 2,048 token 槽。单槽模型探针使用 4,096 token，不加池参数。其余探针依次调整槽数。请先启动模型，再按实验分别启动 API。

```powershell
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384
python -m scripts.inference_probe --wide --out .pytest_cache/wide.json
python -m scripts.inference_probe --large --out .pytest_cache/large.json
python -m scripts.concurrent_study --first --mode extended --clients 8 --port 18528 --out .pytest_cache/full.json
python -m scripts.inference_study --arm train --part 1 --clients 1 --port 18528 --out .pytest_cache/practice.json
python -m scripts.inference_study --unseen --arm cold --part 1 --port 18528 --out .pytest_cache/cold1.json
python -m scripts.inference_study --unseen --arm learned --part 1 --port 18528 --out .pytest_cache/learned1.json
python -m scripts.inference_study --reserve --arm cold --part 1 --port 18528 --out .pytest_cache/reserve-cold1.json
python -m scripts.inference_study --reserve --arm learned --part 1 --port 18528 --out .pytest_cache/reserve-learned1.json
python -m scripts.inference_study --final-set --arm cold --part 1 --port 18528 --out .pytest_cache/final-cold1.json
python -m scripts.inference_study --final-set --arm learned --part 1 --port 18528 --out .pytest_cache/final-learned1.json
```

后 7 条命令各使用独立启动的服务。训练与写作评测的 `FF_WORKSPACE_CHECK_SLOTS=0`。训练写入空库。评测将 `FF_WORKSPACE_FREEZE_BRIEFS=1`，通过 `RESOURCE_STORE_ROOT` 切换到空目录或训练目录，前两轮分批运行 1 至 8，第三轮运行 1 至 4，每批使用新输出文件。重建取样需要 Plotly 7.1.0 和 pandas，脚本在提交任务前检查输入摘要。重现各轮需使用当时的运行时版本，后两轮保留最初的训练库。
