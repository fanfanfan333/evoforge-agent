# 首次请求和经验迁移实测

## 首次提交的 18 个工作区任务

在 Windows 11、RTX 3060 Laptop 6 GB、Python 3.12 上运行单进程 API，使用内存后端、8 个执行槽和 12 个空白一次性 Docker 检查容器。每轮使用新的 API 进程和空数据目录。登录后，8 个客户端从提交 `/workspace/tasks` 开始计时，持续读取事件流，直到取回最后一个 `/runs/{id}` 结果。计时包含排队、生成、代码测试和结果保存，排除服务启动、模型加载、登录和浏览器渲染。没有预执行任务。

每轮都是 6 份自由写作、6 组统计和 6 个 HumanEvalPack Python 修复。同一组 18 题重复三轮，不能当成 54 道不同的题。统计使用计算工具。所有修复都在 Docker 中重新执行示例和测试，两版每轮均通过 6/6。未测跨仓库的大型修复。

| 版本 | 第一次 | 第二次 | 第三次 | 三轮通过 | 每轮推理 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [2e6f735](https://github.com/fanfanfan333/evoforge-agent/commit/2e6f735e7b9713d8d07208f2420baf0b371e60b4) 原有 Ollama 路径 | [11.953](base1.json) | [11.167](base2.json) | [11.254](base3.json) | 51/54 | 15 |
| 本地连续批处理，8 槽 | [6.232](final1.json) | [6.495](final2.json) | [5.982](final3.json) | 52/54 | 13 |

整批秒数中位数 11.254 → 6.232，吞吐 **1.81 倍**。三轮 P95 中位数 10.610 → 5.827 秒。要达到 10 倍，同一批需要在 1.1254 秒内完成。两次新版未通过的发布提醒用了“不支持外推”等措辞，原验收词表没有匹配，保留原判。另一次容器准备超过 30 秒，尚未提交请求便停止，延长启动等待后重新运行。这里无法证明从关机冷启动到交付的速度。

两版都用 Qwen3 4B Instruct 2507 Q4_K_M，同一 GGUF 的 SHA-256 为 `85e4a5b7b8ef0e48af0e8658f5aaab9c2324c76c1641493f4d1e25fce54b18b9`。两版均关答案复用，旧版未报告逐次前缀缓存。新版关闭服务端和请求端提示缓存，逐次检查 `cache_n=0`，39 次都有实际生成。新版还缩短了部分提示、调整了校验和补丁处理，不能将整批收益全部算给并发。

### 分开看模型和工作区

- 同一版本、同为 13 次推理、均通过 17/18 的一轮控制实验中，[单槽](serial.json) 10.247 秒，[8 槽](parallel.json) 6.245 秒，约 **1.64 倍**。该轮在最后一次语义校验调整前运行。
- 只测模型时，用 [16 份不同的项目材料](../../../../scripts/open_cases.py) 同时请求，每份生成 80 个 token，三组均生成 1,280 个 token，缓存命中均为零。[单槽](probe-one.json) 15.259 秒，[8 槽](probe-eight.json) 3.393 秒，[16 槽](probe-sixteen.json) 2.481 秒，分别为 1、4.50、6.15 倍。加载另耗 3.85 至 4.17 秒。单槽与 8 槽每槽 2,048 token，16 槽每槽 1,024 token。固定长度可能截断答案，此处只测生成速度。
- 一批任务中最长的生成决定了最早交付时间。增加槽数有助于同时处理多条请求，也需要更多显存。短请求配置无法容纳部分工具调用记录，长上下文可降低并发并增加每槽上下文，例如 `--slots 2 --context 8192`，这组参数未参加测速。

## 空历史与有历史的对照

[训练的 7 份材料](teach.json) 中，前两份首稿出现数字错误。工作区记住了这类风险。新任务遇到同类风险时，程序会直接展示当前输入中的记录，模型继续负责分析和建议。使用的是历史错误统计，没有复制历史答案或更新模型权重。需要逐字保留的客服原文，两组都直接引用。

| 批次 | 空历史 | 有历史 |
| --- | --- | --- |
| 第一批 | [前 18 题](first-c1.json) · [后 18 题](first-c2.json) | [前 18 题](first-h1.json) · [后 18 题](first-h2.json) |
| 第二批 | [前 18 题](second-c1.json) · [后 18 题](second-c2.json) | [前 18 题](second-h1.json) · [后 18 题](second-h2.json) |
| 新增 18 题 | [逐题记录](additional-c1.json) | [逐题记录](additional-h1.json) |

使用 [30 组软件包迁移计时](../migrations/checked/)、从固定提交向前的 30 份非合并 Git 变更统计和 [Banking77](../transfer/README.md) 的 30 封公开来信。计时交替交换甲乙标签，Git 使用 `diff --numstat`，来信分别从测试集索引 300、1600、2400 起按类别取样。材料取自真实记录，三类写作指令由项目编写。每个请求经过真实 API 和本地模型，审批拦截也计入分母。服务按组冻结经验，每题最多两次生成。评测不向模型提供评分条件。

| 结果 | 空历史 | 有历史 |
| --- | ---: | ---: |
| API 交付完成 | 82/90 | 83/90 |
| 原自动评分 | 77/90 | 83/90 |
| 等价表达复核 | 81/90 | 83/90 |
| 其中软件包计时 | 29/30 | 30/30 |
| 其中 Git 审查 | 29/30 | 30/30 |
| 其中客服来信 | 23/30 | 23/30 |
| 实际生成次数 | 93 | 84 |

按复核结果，第一批 34 → 34，第二批 30 → 31，新增批 17 → 18。两组各有同样 7 封来信被审批拦截，均计失败。实际生成 177 次，均记录零缓存和非零输出。60 份有数字的材料触发了历史精度检查，客服任务没有触发。总通过率提高 **2.2 个百分点**，2 题改善，0 题退步。只做了一次配对，批处理也可能改变生成结果，无法证明稳定的通用提升。

复核保留原始 JSON 和判分，用 [meaning_checks](../../../../scripts/inference_study.py) 在同一份答案上重算。它认可计数为零时的“无删减”“无增删”，也认可解读段中明确的验证建议，前提是复查段没有反过来说无需验证。空历史组的 case-02、case-14 和提交 00f8024afd、21cfb5a4e2 因此改判通过。两组适用相同规则。

剩下两个差异可以直接对照。

- [空历史的 Git 草稿](second-c1.json)把提交 40a4f7aba1 的净增加 10 行写成了总变更 10 行，工作区拒绝交付。[有历史的回答](second-h1.json)保留增加 27 行、删减 17 行，指出缺少质量证据。
- [空历史的 case-25](additional-c1.json)先要求验证耗时与调用的关系，后面又说无需补充数据。[有历史的回答](additional-h1.json)建议核对实际调用路径和计时记录。此项是对建议是否前后一致的判断，存在主观空间。

这些材料在调试中用过，包含固定标题和相似指令，不能视作独立盲测或线上用户成功率。早期 20/36 → 34/36 的统计已废弃，旧评分会把正确净变化算作编造，也会误读比较方向。当前评测检查标题、数字与原文、比较方向、归因、判断和最后一节的建议，词表仍会误判。检查脚本与生成服务分开。

## 复现

按[项目准备](../concurrent/README.md)和[本机测试账号、存储设置](../transfer/README.md)准备独立环境。使用本地支持相应参数的 llama-server、GGUF 和可选的 GPU 后端库。在项目根目录运行以下 PowerShell 设置，并让模型、API、测试客户端继承同一套环境变量。密钥只用于本地实验。

```powershell
$env:LLM_PROVIDER = "openai_compatible"
$env:MODEL_FALLBACK_CHAIN = "[]"
$env:FF_LOCAL_BATCHING = "1"
$env:OPENAI_COMPATIBLE_BASE_URL = "http://127.0.0.1:11517/v1"
$env:OPENAI_COMPATIBLE_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
$env:OPENAI_COMPATIBLE_API_KEY = [guid]::NewGuid().ToString("N")
$env:FF_WORKSPACE_REUSE_SECONDS = "0"
$env:FF_WORKSPACE_FUNCTION_REPAIR = "1"
$env:FF_WORKSPACE_CHECK_SLOTS = "12"
$env:WORKSPACE_MAX_CONCURRENT_RUNS = "8"
$env:FF_RECOVERY_WAL = "1"
$env:FF_WORKSPACE_MIGRATIONS = "$PWD\.pytest_cache\concurrent-projects"
$env:FF_WORKSPACE_IMAGE = docker image inspect forgeflow-linux-test:1214 --format "{{.Id}}"
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 2048
```

`$server`、`$gguf`、`$backend` 分别指向本机程序、模型文件和后端库。无需显式库时省略 `--backend $backend`。默认不开启本地批处理。另起终端，按上面的环境配置启动工作区，下面以端口 18528 为例。每批使用新输出路径。模型单测分别重启为 1、8、16 槽，按上文设置上下文。

```powershell
python -m scripts.inference_probe --out .pytest_cache/probe.json
python -m scripts.concurrent_study --first --mode extended --clients 8 --port 18528 --out .pytest_cache/first.json
python -m scripts.transfer_study --arm train --port 18528 --out .pytest_cache/teach.json
python -m scripts.inference_study --arm cold --port 18528 --part 1 --out .pytest_cache/cold1.json
python -m scripts.inference_study --arm learned --port 18528 --part 1 --out .pytest_cache/learned1.json
python -m pytest -q tests/unit/test_local_parallel.py
```

训练前另启独立空目录，关闭冻结。评测前在 API 设置 `FF_WORKSPACE_FREEZE_BRIEFS=1` 和 `FF_WORKSPACE_CHECK_SLOTS=0`，每批重启 API。`--arm` 只标记组别，空历史和训练组分别设置独立的空目录和训练后的 `RESOURCE_STORE_ROOT`。第一批分别运行 `--part 1`、`--part 2`，第二批追加 `--holdout`，新增批仅使用 `--extra --part 1`。历史命名中的 holdout 是取样区段。若只核对已提交证据，最后一条测试即可，无需 GPU。
