# 首次请求实测，含 72 个新输入

**验收未通过。** 选项短任务只在三轮中的一轮达到 10 倍。统一简报入口后，混合任务相对早期版本合计快 3.87 倍，相对上一版快 1.07 倍，少通过一道函数题。候选未晋升为默认配置。

## 哪些题有变化

锁定[题单与验收方法](protocol.md)后，在首次请求前登记[两组额外对照](routing.md)。开发时知道写作指令的形式，使用其他程序和旧材料调试。测试题来自公开数据和实测记录，不能代表所有开放任务。每组各提交 72 个不同请求，C 只跑一次。

| 组别 | 简报 / 12 | 观测判断 / 12 | 计算 / 24 | 学生程序修复 / 12 | 函数补全 / 12 | 合计 / 72 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A 早期版本，共同修复 | 12 | 0 | 24 | 10 | 6 | 52 |
| B 上一版 | 12 | 0 | 24 | 12 | 6 | 54 |
| A 加入相同的材料识别 | 12 | 4 | 24 | 10 | 6 | 56 |
| B 加入相同的材料识别 | 12 | 12 | 24 | 12 | 7 | 67 |
| C 本轮 | 12 | 12 | 24 | 12 | 6 | 66 |

* A、B 各有 12 份观测材料走入通用流程，服务日志各记录 24 次超出单请求 4096 上下文的拒绝，输入长度 4888 至 4918。缺少完整推理记录的任务按失败计，四批均不计倍数。
* 对照统一入口后，C 相对早期版多完成 8 份判断和 2 个修复。与上一版的差异在[第 3 批第 15 题](candidate3.json)。`mbpp-360` 在[同入口上一版](routed3.json)通过，C 三个候选都未通过两组测试。两边第二个补丁的摘要不同。原 B 也没通过这道题。并发下不能仅凭一次结果推断原因。
* 核读 C 的 24 份回答，12 份结果简报保留了对应数字和限制。8 份顺序判断各指出一对反例，4 份关于因果关系的回答保留不确定性，建议仍较相似。没有独立人工盲评，自动通过不能等同于通用写作能力。本轮未隔离经验学习的贡献。

## 整批经过多少时间

| 批次 | A 原始记录 | B 原始记录 | A 同入口（秒） | B 同入口（秒） | C（秒） | A 同入口 ÷ C | B 同入口 ÷ C |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | [缺测](common1.json) | [缺测](previous1.json) | [4.551](matched1.json) | [2.619](routed1.json) | [2.321](candidate1.json) | 1.96 | 1.13 |
| 2 | [缺测](common2.json) | [缺测](previous2.json) | [9.769](matched2.json) | [3.232](routed2.json) | [2.893](candidate2.json) | 3.38 | 1.12 |
| 3 | [缺测](common3.json) | [缺测](previous3.json) | [8.421](matched3.json) | [3.508](routed3.json) | [3.956](candidate3.json) | 2.13 | 0.89 |
| 4 | [缺测](common4.json) | [缺测](previous4.json) | [20.184](matched4.json) | [2.534](routed4.json) | [1.912](candidate4.json) | 10.56 | 1.33 |
| 合计 | — | — | 42.925 | 11.893 | 11.082 | 3.87 | 1.07 |

第 4 批早期版异常慢，单批占其总耗时的 47%。不删除这一批，也不用这一批代表系统表现。C 有 73 次已计量推理，共生成 2271 个 token，同入口 B 为 69 次、2034 个。第 3 批最慢的函数题耗时 3.874 秒，其中一次重写生成 214 个 token，解码 2.837 秒。并行生成减轻等待，也会多生成一些没用上的代码。

固定的 18 题中，三轮全部 54 次通过。B 用时 [0.489](prior1.json)、[0.437](prior2.json)、[0.449](prior3.json) 秒，C 用时 [0.427](run1.json)、[0.470](run2.json)、[0.492](run3.json) 秒。C 中位数相对 4.375 秒的原始基线为 9.31 倍，相对同机 B 为 0.96 倍。三轮共 36 次单 token 决策，不代表生成长文本的速度。

历史回归维持 258/270，逐题无退步。前 198 题 193 道通过，上轮 72 道中 65 道通过。41 批合计 738 次工作区请求，含对照和重测。对照本地服务日志，658 次模型请求中 48 次超上下文，其余 610 次的提示长度与逐批计量一致，共 50403 个输入 token。已计量调用的 `cache_n` 均为零，各行 `reused` 均为假。原始服务日志留在本机。

## 同一张卡上同时生成八份等长文本

每次 8 个不同请求，各输出 256 个 token。直接解码与小模型起草、主模型验证按先后、后先、先后的顺序交替，新进程逐轮运行。回答只存摘要。六份记录均通过 `scripts.long_gate.probe` 的输入、计数、时间与零提示复用检查。

| 方案 | 第一轮（秒） | 第二轮（秒） | 第三轮（秒） | 中位吞吐（token/s） |
| --- | ---: | ---: | ---: | ---: |
| 主模型直接解码 | [18.2501](probe-direct1.json) | [17.9813](probe-direct2.json) | [18.2875](probe-direct3.json) | 112.22 |
| 草稿模型每步最多提 3 个 token | [56.8304](probe-draft1.json) | [68.6254](probe-draft2.json) | [61.9049](probe-draft3.json) | 33.08 |

主模型采纳了 9114 个草稿 token 中的 3055 个，保留直接解码。当前机器上直接解码也比[历史运行](../latency/README.md)慢得多，避免跨时段拼接速度。该测试不评任务质量，也不参与工作区倍数计算。

直接解码沿用 C 的服务参数。草稿组将 `--spec-type none` 改为 `--spec-type draft-simple`，增加 `--spec-draft-model 路径 --spec-draft-ngl all --spec-draft-n-max 3 --spec-draft-type-k q8_0 --spec-draft-type-v q8_0 --spec-draft-n-ubatch 256 --spec-draft-threads 1`。草稿文件为 [Qwen3-0.6B Q8_0](https://huggingface.co/Qwen/Qwen3-0.6B-GGUF/tree/23749fefcc72300e3a2ad315e1317431b06b590a)，SHA-256 为 `9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031`。服务就绪后运行 `python -m scripts.inference_probe --long --out 新文件.json`。

## 如何复核

运行 `python -m scripts.dispatch_gate` 读取此目录。退出码 1 表示未达约定，2 表示数据损坏或不完整。逐题比较、原始对照和额外对照均保留否决权。运行 `python -m pytest -q tests/unit/test_dispatch_study.py tests/unit/test_dispatch_gate.py` 核对题单与记录。

实机按[上轮环境](../stream/README.md#实机复测)及[模型和工作区命令](../latency/README.md#实机重跑)配置。单张 RTX 3060 Laptop 6 GB、Qwen3-4B-Instruct-2507 Q4_K_M、CUDA 12、8 槽、单请求 4096 上下文、活动池 16384、8 个客户端、12 个一次性 Docker 检查容器。单进程开发模式，内存存储和 SQLite WAL。每批都重启模型和 API，清空存储，不预跑任务，允许同批内的历史经验。计时从首个 `POST /workspace/tasks` 到 SSE 结束、全部 `GET /runs/{id}` 返回。启动、准备空容器、登录和浏览器渲染不计入。

* A 使用 `6ca7b6d`，依次应用 `git diff b2c5761~1 b2c5761 -- forgeflow` 和 `git diff 1daddae 6756d70 -- forgeflow`。启用 `--long-generation`，关闭上述六个候选开关和 `FF_WORKSPACE_PARALLEL_REWRITE`。
* B 为 `5aca198`，C 为 `6c47f09`。启用 `--direct-decode --low-latency`、上述六个候选开关和 `FF_WORKSPACE_PARALLEL_REWRITE=1`。统一入口的两组只替换[事先约定的识别逻辑](routing.md)，保留本组的生成与检查。
* 按[题单说明](protocol.md)准备数据。评测客户端统一使用 C，运行 `python -m scripts.dispatch_inputs` 检查题单。按上轮命令将模式改为 `dispatch1` 至 `dispatch4`，输出按上表链接命名，另选空目录保存。固定组顺序见[协议](protocol.md)。198 道历史题的文件名同上轮，另 72 题用 `stream1` 至 `stream4` 模式，保存为 `recheck1.json` 至 `recheck4.json`。执行 `python -m scripts.dispatch_gate --folder 新目录`。
