# 单卡并发首次请求实测

**36 道未参与调试的任务，通过数从 32 提到 36，耗时从 15.195 秒降到 3.941 秒，吞吐为 3.86 倍。** 逐题质量检查通过，10 倍速度要求未通过。新执行方式默认关闭。

## 第一次处理新任务

[108 道题](inputs.json)在 `a17c9d4` 封存。前四批 72 道用于发现问题和调试，最后两批共 36 道在 `1b01edf` 冻结代码后才第一次交给模型。两个对照共用同一次候选结果。每批只测一次。

| 18 题一批 | 原版通过 | 共同修复对照 | 候选 | 对照 → 候选用时 | 吞吐倍数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 第 5 批 | [10](confirm-control1.json) | [16](confirm-common1.json) | [18](confirm-candidate1.json) | 7.474 → 1.701 秒 | 4.39 |
| 第 6 批 | [11](confirm-control2.json) | [16](confirm-common2.json) | [18](confirm-candidate2.json) | 7.721 → 2.240 秒 | 3.45 |
| 两批合计 | 21 | 32 | 36 | 15.195 → 3.941 秒 | 3.86 |

原版有 11 次统计请求被误识别为敏感号码，缺少完整推理记录，不能据此计算加速比。表中用时和倍数均以同样修复了入口的版本为对照。对照 31 次模型调用、生成 2825 个 token，候选 28 次调用、生成 327 个 token，其中 18 次为单 token 选择。两边都没复用答案，全部模型调用的 `cache_n` 均为 0。

| 类型 | 共同修复对照 | 候选 |
| --- | ---: | ---: |
| [Refactory](https://github.com/githubhuyang/refactory) 真实学生程序修复 | 4/6 | 6/6 |
| [MBPP](https://huggingface.co/datasets/google-research-datasets/mbpp/tree/4bb6404fdc6cacfda99d4ac4205087b89d32030c/sanitized) 按题意补全函数 | 6/6 | 6/6 |
| [Vega](https://github.com/vega/vega-datasets/tree/26a83be04c055de257b9807d189a8ee409a14935/data) 观测数据分析 | 4/6 | 6/6 |
| 使用本项目实验记录写通报 | 6/6 | 6/6 |
| 精确统计 | 12/12 | 12/12 |

两道新增修复都是同一 Top-K 作业的不同错误提交。6 份真实程序来自 3 个作业，写作也沿用已见过的题型。新输入来自公开数据和真实提交，不包含生产流量、跨文件修复或全新领域。对照与候选同时改变了执行方式和模型参数，本实验无法单独证明跨任务学习的贡献。

两批最慢的请求都是函数补全。第 5 批的 `mbpp-599` 先后生成 29、52 个 token，第二个补丁通过，耗时 1.696 秒。第 6 批的 `mbpp-579` 生成 14、55、54 个 token，第三个补丁通过，耗时 2.236 秒，其中模型报告的生成时间合计 1.747 秒。两题排队均不足 0.05 毫秒。删除重试会损失已通过的任务。

人工核读了候选的全部 12 份文字输出。通报保留了原始数字与实验范围，分析没有把航班、电影、大麦的观测直接当成因果证据。但 6 份分析使用相同的控制因素建议，电影分析没有指出样本中已有反例。例如第 5 批中 101 分钟的电影评分 6.6，高于 110 分钟电影的 5.8。自动检查通过不能代表开放写作已充分分析材料。

## 固定组为什么快了

同一批 18 道固定题，包括 6 份写作、6 次统计和 6 个代码修复。8 个客户端向全新服务提交不同任务，记录从首次 `POST /workspace/tasks`，经 SSE 结束标记，到所有 `GET /runs/{id}` 返回的总用时。计时包含推理、检查、写入和读取，未计入启动、加载权重、登录、创建隔离环境或浏览器渲染。每轮使用全新模型服务和空存储，未预跑题目。

| 版本 | 第一轮 | 第二轮 | 第三轮 | 中位数 | 通过数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [最初基线](../transfer-gpu/README.md) | — | — | — | 4.375 秒 | 50/54 |
| 上一版同机重跑 | [3.133](prior1.json) | [2.886](prior2.json) | [2.915](prior3.json) | 2.915 秒 | 54/54 |
| 冻结候选 | [0.508](run1.json) | [0.523](run2.json) | [0.532](run3.json) | 0.523 秒 | 54/54 |

候选相对最初基线为 **8.37 倍**，相对上一版为 **5.57 倍**。每轮单请求 P95 的中位数从 2496.59 降到 334.06 毫秒。三轮均超过[事前约定](protocol.md)的 0.4375 秒上限。

* 能从输入提取完整事实时，程序负责保留数字、按要求排版，模型判断分段、证据边界或复核方法。能定位小范围源代码改动时，模型给候选排序，或直接补全一个表达式。无法可靠处理时回到常规生成。修复仍要先证明原程序失败，再检查改动后的示例和额外测试。
* 上一版三轮共 39 次推理，输入 7347 个 token、生成 1874 个。候选的 36 次推理全部是单 token 选择，输入 822 个、生成 36 个。统计由程序直接求值。两组的提示缓存命中和答案复用均为零。固定组的结果只适用于这种可以把生成变为选择的任务。
* 工作区提前准备空的执行环境，隔离容器只处理一次检查。恢复记录和经验笔记在 SQLite WAL 下合并相邻写入。服务仍执行身份校验、权限检查、限流和审计。实验开关默认关闭。

### 等量长文本仍需数秒

同一张卡，8 条不同提示并发，各生成 256 个 token。每种配置重启测三次。上一版使用当前序列中的片段提出后续 token，让主模型验证。候选直接用主模型解码，主机线程从 4 个调到 1 个。两者均禁用提示复用。三轮中位数从 [5.0516 秒](probe-prior2.json) 降到 [4.6893 秒](probe-selected1.json)，等量吞吐提升 **7.7%**。同样使用四个主机线程时，[另一次对照](probe-control3.json)为 5.0572 秒，[直接解码](probe-candidate2.json)为 4.7141 秒。两次试验不能相乘。这项测试不包含工作区流程，也不评价回答质量。

### 调试期间的波动

用相同固定组试过的四组配置，三轮耗时依次为 0.477 / 0.437 / 0.433、0.456 / 0.401 / 0.439、0.441 / 0.441 / 0.416、1.501 / 0.478 / 0.439 秒。冻结前另两组三轮为 0.580 / 0.430 / 0.529 和 0.567 / 0.512 / 0.540 秒。这些试跑每次均通过 18 题，时间波动明显，全部排除在正式统计之外。

## 历史题与开发题

[补充题](validation.json)从 17/18 到 18/18，新增修复字符集合判断。上一轮的三组[代码与简报一](old1.json)、[二](old2.json)、[三](old3.json)合计从 46/54 到 49/54，多通过 1 道代码、2 道写作。[长简报组](old-guided1.json)保持 18/18。共 81/90 → 85/90，逐题无新增失败。这些任务参与过开发，只检查回归。

[首轮](followup.md)用 `6ca7b6d` 对比 `102f53a`，前四批共 43/72 → 48/72。有 17 道统计题被识别为手机号或卡号，双方都失败且缺少推理记录。保留这 17 道失败，四批速度均记为无效。修复后，只有满足严格格式的短整数序列可以在入口直接计算统计量，发给模型或写入历史的原文仍做脱敏。给两边都加上相同修复后复测如下。

| 开发题 | 共同修复对照，秒 | 最终候选，秒 | 吞吐倍数 | 通过数 |
| --- | ---: | ---: | ---: | ---: |
| 第 1 批 | [8.824](common1.json) | [0.677](tuned1.json) | 13.03 | 14 → 18 |
| 第 2 批 | [7.427](common2.json) | [0.826](tuned2.json) | 8.99 | 15 → 18 |
| 第 3 批 | [7.401](common3.json) | [0.771](tuned3.json) | 9.60 | 14 → 18 |
| 第 4 批 | [6.651](common4.json) | [0.749](tuned4.json) | 8.88 | 14 → 18 |
| 合计 | 30.303 | 3.023 | 10.02 | 57 → 72 |

代码修复 5/12 → 12/12，补全函数 10/12 → 12/12，分析简报 7/12 → 12/12，实验通报 11/12 → 12/12，统计均为 24/24。合计用时之比只描述这四批开发题，其中三批各自未达 10 倍。

## 怎么复核

在仓库根目录运行 `python -m scripts.latency_gate` 即可离线重算。退出码 0 表示全部通过，1 表示验收未通过，2 表示归档无法校验。脚本核对题目顺序、原始程序、模型与容器标识、逐题得分、缓存计数和两组测试。已知拒绝请求仍留在分母里，缺记录的比较不报倍数。归档只能检查记录内部一致性，不能独立证明机器配置或完全排除预训练见过公开题。

### 实机重跑

本次使用 Windows、Python 3.12.15、Uvicorn 0.54.0、单卡 RTX 3060 Laptop 6 GB、llama-server `22089e2be` 的 CUDA 12 后端。模型为 Qwen3-4B-Instruct-2507 Q4_K_M，GGUF 的 SHA-256 为 `85e4a5b7b8ef0e48af0e8658f5aaab9c2324c76c1641493f4d1e25fce54b18b9`。8 个模型槽，每个请求最多 4096 个 token，共享 16384 个活动 token 的空间。两个版本都使用 12 个一次性检查容器，镜像标识为 `sha256:1285061c48e86d9fcd9b4c63e07e5fbd398884fd84658f96c96112a28086d4ea`。

1. 按[本地模型与账号设置](../inference/README.md)和[隔离检查设置](../concurrent/README.md)准备环境。按[协议](protocol.md)取得固定版本的源文件，在 `.pytest_cache` 放置 `lat-refactory.zip`、`mbpp-validation.parquet`、`lat-flights-2k.json`、`lat-barley.json` 和 `lat-movies.json`。同时准备[用于排重的 MBPP 文件](../operators/README.md) `mbpp-test.parquet` 和 `mbpp-train.parquet`。Refactory 压缩包根目录应包含 `data/`。安装 PyArrow 后运行 `python -m scripts.latency_inputs`，核对[五个源文件摘要](../../../../scripts/latency_inputs.py)和 108 道题。
2. 评测客户端使用包含本次题集的版本。服务端对照为 `6ca7b6d`，共同修复版在该版本上只应用 `git diff b2c5761~1 b2c5761 -- forgeflow` 的改动，最终候选为 `1b01edf`。两个对照都使用 `--long-generation`，关闭下方候选专用的六个开关。初次试验用的是 `102f53a`，保留[首次结果](followup.md)。
3. 下面以第 5 批候选为例。先设定独立的 `API_SECRET_KEY`、`OPENAI_COMPATIBLE_API_KEY` 和 `DEV_LOGIN_PASSWORD` 环境变量。`$server`、`$gguf`、`$backend` 分别指向服务程序、权重文件和 CUDA 后端库。模型、API 和客户端分别在继承同一环境的终端运行。每轮新建空的资源目录，重启 API、模型和容器，只允许初始化、健康检查和登录，不预跑任务。允许学习同批已完成任务的策略。

```powershell
$env:APP_ENV = "dev"
$env:DEFAULT_TENANT_ID = "web-study"
$env:DEV_LOGIN_ENABLED = "true"
$env:FORGEFLOW_SINGLE_PROCESS_DEV = "1"
$env:STORAGE_BACKEND = "memory"
$env:AGENT_RUNTIME_MODE = "react"
$env:LLM_PROVIDER = "openai_compatible"
$env:OLLAMA_MODEL = "qwen3:4b-instruct-2507-q4_K_M"
$env:OLLAMA_THINK = "false"
$env:OPENAI_COMPATIBLE_MODEL = $env:OLLAMA_MODEL
$env:OPENAI_COMPATIBLE_BASE_URL = "http://127.0.0.1:11517/v1"
$env:MODEL_FALLBACK_CHAIN = "[]"
$env:WORKSPACE_MAX_CONCURRENT_RUNS = "8"
$env:FF_WORKSPACE_IMAGE = "sha256:1285061c48e86d9fcd9b4c63e07e5fbd398884fd84658f96c96112a28086d4ea"
$env:FF_WORKSPACE_CHECK_SLOTS = "12"
$env:FF_WORKSPACE_REUSE_SECONDS = "0"
$env:FF_WORKSPACE_FREEZE_BRIEFS = "0"
$env:FF_LOCAL_BATCHING = "1"
$env:FF_RECOVERY_WAL = "1"
$env:FF_WORKSPACE_TIMINGS = "1"
$env:FF_WORKSPACE_FUNCTION_REPAIR = "1"
$env:FF_WORKSPACE_COMPACT_GENERATION = "1"
$env:FF_WORKSPACE_PIPELINE = "1"
$env:FF_WORKSPACE_GUIDED_SECTIONS = "1"
$env:RESOURCE_STORE_ROOT = Join-Path $env:TEMP ([guid]::NewGuid().ToString("N"))

# 仅最终候选
$env:FF_WORKSPACE_CHECK_FRAMES = "1"
$env:FF_WORKSPACE_PLAN = "1"
$env:FF_WORKSPACE_INLINE_HTTP = "1"
$env:FF_RECOVERY_GROUP_COMMIT = "1"
$env:FF_WORKSPACE_NOTEBOOK_WAL = "1"
$env:FF_WORKSPACE_FAST_START = "1"

# 客户端准备项目，每个模式只需在新的目录准备一次
python -m scripts.concurrent_study --mode latency5 --prepare .pytest_cache/recheck/tasks5
$env:FF_WORKSPACE_MIGRATIONS = (Resolve-Path .pytest_cache/recheck/tasks5).Path

# API
python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 18615
# 模型
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384 --direct-decode --low-latency
# 两者就绪后，客户端提交任务
python -m scripts.concurrent_study --first --clients 8 --mode latency5 --port 18615 --out .pytest_cache/recheck/confirm-candidate1.json
```

固定组模式是 `extended`，按 prior1、run1、run2、prior2、prior3、run3 顺序测量。回归依次用 extra、block1 至 block3、guided。前四批复测用 latency1 至 latency4，对应 common 和 tuned。第 5、6 批用 latency5 和 latency6，顺序见[复测约定](followup.md)。单独测解码时，只启动模型，运行 `python -m scripts.inference_probe --long --out <输出文件>`。保留同名的各次记录，在新目录运行 `python -m scripts.latency_gate --folder <记录目录>`。
