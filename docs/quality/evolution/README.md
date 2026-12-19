# 代码修复验证记录

## 旧版 Python 包修复 · 2026-12-19

对 29 个真实报错的开源包，有经验和无经验时都修好了 27 个。使用历史经验后，评测阶段的模型调用从 28 次降到 0 次。前期学习另用了 2 次模型调用。手写迁移规则也修好 27 个。[查看逐项结果、两次失败和复现方法](migrations/README.md)

## 历史实验 · 2026-12-18

**结论**　保持线上稳定版。历史经验在合成单运算符错误上有收益，通用修复尚未证实改善。发布所需的独立多仓库增益和真实灰度证据仍缺失。

### 通用代码修复与合成错误

| 独立评测 | 无历史 | 第一轮 | 第二轮 | 离线保留 |
|---|---:|---:|---:|---|
| [MBPP 合成错误，首个补丁精确还原语法树](operators/README.md) | 24/161 | 50/161 | 47/161 | 第一轮 |
| [HumanEvalPack 新题，Qwen3 4B 通过测试](adaptive/README.md) | 44/60 | 44/60 | 43/60 | 基线 |

两组数据和指标不同，不能加总。实验后增加[离线选择规则](../../../forgeflow/evaluation/learning_gate.py)，候选须同时满足相对初始基线和当前保留版本的验收条件。该规则不授予发布权限。下文记录更早的开发评测和 30 题留出实验，旧留出题已转作新一轮训练数据。

## 同一调用预算下的六组开发评测

共 33 道开发题，来自 QuixBugs 的 31 个函数、ForgeFlow 和 Django 各 1 个历史问题。每题每组最多调用一次本地 Qwen3 4B，8192 上下文、1024 输出上限、种子 42。同一题使用同一代码快照、镜像和独立测试，禁网验证。每题打乱顺序，两题并发。耗时包含排队，不宜解释为生产延迟。每组 33 条记录均进入分母。

| 组别 | 通过 | 失败 | 回归 | 未测 | 实测 Token |
|---|---:|---:|---:|---:|---:|
| A OpenHands SDK | 10 | 13 | 2 | 8 | 至少 203,887 |
| B 原版 ForgeFlow 代码执行器 | 0 | 0 | 0 | 33 | 119,672 |
| C 结构化编辑基线 | 13 | 13 | 5 | 2 | 20,084 |
| D 加经验 | 14 | 11 | 6 | 2 | 20,426 |
| E 再加步骤 | 12 | 13 | 6 | 2 | 21,174 |
| F 再加执行策略 | 12 | 18 | 3 | 0 | 15,830 |

A、B 通过原有工具交互，C–F 直接生成编辑。B 在一次调用内没有产出可验证补丁，A 在 Django 问题上收到 HTTP 错误，缺少这次用量。B 的零通过不能解释为 33 次有效修复失败。F 对 C 在有效配对中多解决 2 题、丢掉 4 题，另有 2 题缺测。六组总计 198 条记录，197 次返回用量。未做付费 API 费用估算。详见[固定清单](matrix/experiment.json)、[逐题报告](matrix/report.json)和[原始回执](matrix/receipts.zip)。

## 两批学习与独立留出

从 [HumanEvalPack Python](https://huggingface.co/datasets/bigcode/humanevalpack/tree/9a41762f73a8cb23bb5811b73d5aab164efcf378/python) 中预选 12 个学习任务、30 个留出任务，使用不同的任务 ID 和函数名。只把问题描述和错误实现交给模型，评测器单独加载测试，不读取标准实现。属于同一数据集，未经过独立维护者的跨仓库近重复审计。公开题可能出现在预训练数据中。

每轮加入 6 个训练任务。每题比较基线、先复现、先回归三种策略，独立验证通过计 1 分，引入回归计负 1 分，其他计 0 分，同分保留基线。第一批三组均得 6 分，两批累计均得 12 分。冻结三个[策略快照](continual/snapshots.json)后，同一策略只运行一次并复用相同结果。总计 36 次训练和 60 次留出推理。选择器仅用于离线实验，不会写入在线租户。

- 初始和两轮后的策略相同，均为 25/30。没有新策略替换，不能据此宣称学会了新能力或证明不会遗忘。
- 固定先复现策略为 22/30，仅多解决 `Python/99`，丢掉 77、87、91、115，其中 77、91、115 出现原先通过的断言失败。基线自身在 99 上也有断言回归。
- `Python/76` 未修改版本在 15 秒时超时。保留空基线和超时记录，后续样本继续运行。该题两组均未测，分母不变，不输出完整配对置信区间。该批任务已公开结果，不可在调参后重复用于确认。

[计划](continual/plan.json) · [留出报告](continual/report.json) · [逐条测试状态与补丁摘要](continual/receipts.zip)。压缩包保留当时的执行脚本。当前脚本新增自动保存基线超时记录和离线重算。任务正文、隐藏测试和标准答案不随回执发布。

## SWE-bench Lite 单题

使用官方 `swebench==4.1.0` 和官方镜像运行 `pallets__flask-4045`。按问题人工指定 `Blueprint.__init__`，模型生成补丁。首次完整方法生成未能通过签名校验，[记录在此](lite/initial-invalid.json)。随后限制为方法体编辑，保留初始化代码。校验后两组预测均在读取官方测试前冻结。只覆盖一个人工定位的问题，未提交排行榜。

| 预测 | 目标通过 | 保持通过 | 官方判定 |
|---|---:|---:|---|
| [仅增加注释的原版对照](lite/original-tests.json) | 0/2 | 50/50 | 未解决 |
| [C](lite/C-tests.json) | 1/2 | 50/50 | 未解决 |
| [F](lite/F-tests.json) | 1/2 | 50/50 | 未解决 |
| [官方参考补丁对照](lite/gold-tests.json) | 2/2 | 50/50 | 已解决 |

两组预测均修复蓝图名称中的点号校验，未覆盖路由端点中的点号校验。镜像中存在额外的依赖警告导致的测试失败，但官方计分项已由对照验证。不能把本次失败归因于环境。复现见[运行手册](../../operations/evolution.md)。

## 早期开发评测

以下三批题的提示、验证器和尝试次数有差别，分开报告。实验组使用同一 Qwen3 4B 模型，采用规则化指引。手工和模拟来源不代表真实用户接受了建议。

| 开发样本 | C 无新增学习 | D 加经验 | E 加步骤 | F 加策略 |
|---|---:|---:|---:|---:|
| [ForgeFlow 历史题](replay/demo/1/report.json) | 0/1 | 0/1 | 0/1 | 1/1 |
| [QuixBugs](quix/report.json) | 13/31 | 13/31 | 12/31 | 14/31 |
| [Django 3.1](django/1/report.json) | 0/1 | 1/1 | 1/1 | 0/1 |

## 如何解释差异

- ForgeFlow 的退出码判断错误曾参与调试。F 的第二轮修正使目标断言全部转绿，保住 2 个原通过用例。可下载[增量 Git bundle](verdict.bundle)，它依赖基准提交 `88bf7a45aa9433ad7b1c6859172da61ef8b92ba1`。这是历史版本的补丁，不能直接覆盖当前源码。
- [QuixBugs 固定版本](https://github.com/jkoppel/QuixBugs/tree/4257f44b0ff1181dedaedee6a447e133219fcebf) 选择 `json_testcases` 中有 JSON 文件的全部 31 项，单次生成，每次最多输出 1024 Token。模型只读含错误的 Python 程序和文档，独立检查在断网容器运行，单例计时限 0.4 秒，比较 JSON 规范化后的结果。未使用正确实现。该检查是本项目的适配，公开任务可能曾出现在预训练数据中。
- C 与 F 共有 29 个有效配对。F 单独解决 5 题，同时丢掉 `bitcount`、`gcd`、`lcs_length`、`pascal`、`rpn_eval`。两组在 `find_in_sorted`、`kth` 上存在缺测，均保留在 31 题分母。F 对 `longest_common_subsequence` 和 `max_sublist_sum` 引入回归。没有完整的成对置信区间。C 使用 14,243 Token，F 使用 12,392 Token，P95 耗时分别为 3.484 秒和 4.157 秒。耗时包含生成、应用和补丁测试，不含共享的基线检查。Token 下降无法抵消回归。
- [Django 原始文件](https://github.com/django/django/blob/ec5bc3a991bf6f2b9afe9b1b4068e4a1e62001c2/django/utils/text.py) 的 `slugify` 做首尾连字符和下划线清理。完整文件放入临时 Git 快照，独立测试仅提取目标函数，跳过框架延迟求值装饰器。D、E 通过，C、F 未通过。[F 的补丁](django/1/0000-F/patch.diff)还添加了不在需求内的空值处理。该检查不覆盖整个 Django 应用。

## A、B 参考运行

仅回放同一条 ForgeFlow 历史题。A 使用 OpenHands SDK 默认智能体和原有工具，B 使用 `eb102f62` 的 ForgeFlow 代码执行器。两组使用同一固定镜像、公开测试与独立检查，各最多调用模型 6 次，每次最多输出 1024 Token。C–F 采用另一套编辑协议和预算，这些记录只能用于排查失败，无法估算整个平台的提升。

| 12 月 18 日单独重跑 | 用时 | 结果 |
|---|---:|---|
| [A 回执](references/dec18/A/receipt.json) | 49.750 秒 | 调用 6 次，补丁为空，记为未测 |
| [B 回执](references/dec18/B/receipt.json) | 101.359 秒 | 调用 6 次，执行器达到时间上限，取得的[补丁](references/dec18/B/patch.diff)仍有 3 项失败 |

12 月 17 日的[参考 A](references/dec17/A/receipt.json) 和[参考 B](references/dec17/B/receipt.json) 均超时，保留为未测。复跑需本机装有 `forgeflow-codeplane:1.49.6` 和 Ollama 模型，在仓库根目录运行 `python -m scripts.repair_reference --output .pytest_cache/ab-fresh`，使用空的新目录。

## 复查与重跑

在仓库根目录执行。重算不连接模型。

```powershell
python -m scripts.summarize_evolution docs/quality/evolution/replay/demo/1
python -m scripts.summarize_evolution docs/quality/evolution/django/1
$folder = Join-Path .pytest_cache ([guid]::NewGuid().ToString('N'))
Expand-Archive docs/quality/evolution/quix/receipts.zip $folder
python -m scripts.summarize_evolution $folder
python -m scripts.repair_predictions $folder --export "$folder/predictions.jsonl"
git bundle verify docs/quality/evolution/verdict.bundle
```

[逐题回执压缩包](quix/receipts.zip)包含补丁、原始检查、许可与[清单](quix/experiment.json)。SHA-256 为 `e077b4c42fb6bc8d0b43c90ce907440c1276f80da65c8db987828e88e7b1acda`。下列命令使用本地 Ollama 和测试镜像。中断后可用同一个输出目录恢复 QuixBugs，清单改变时程序拒绝续跑。

```powershell
$revision = '4257f44b0ff1181dedaedee6a447e133219fcebf'
Invoke-WebRequest "https://codeload.github.com/jkoppel/QuixBugs/zip/$revision" -OutFile .pytest_cache/quix.zip
python -m scripts.quix_evolution .pytest_cache/quix.zip --image forgeflow-linux-test:1214 --output .pytest_cache/quix-new
```

Django 固定文件重放命令如下。临时仓库仅含上游单文件，提交哈希与完整 Django 仓库不同。许可见 [Django LICENSE](../../../examples/evolution/django/LICENSE)。

```powershell
$repo = Join-Path .pytest_cache ([guid]::NewGuid().ToString('N'))
$upstream = 'ec5bc3a991bf6f2b9afe9b1b4068e4a1e62001c2'
New-Item -ItemType Directory "$repo/django/utils" | Out-Null
Invoke-WebRequest "https://raw.githubusercontent.com/django/django/$upstream/django/utils/text.py" -OutFile "$repo/django/utils/text.py"
git -C $repo init -q
git -C $repo -c core.autocrlf=false add django/utils/text.py
$tree = git -C $repo write-tree
if ($tree -ne '3e3f618fa205c48c7499227955d7c31f3eb870df') { throw 'Source differs' }
python -c "import os,sys,subprocess; e=dict(os.environ); [e.update({'GIT_'+k+'_NAME':'Benchmark','GIT_'+k+'_EMAIL':'fixture@localhost','GIT_'+k+'_DATE':'2026-01-01T00:00:00Z'}) for k in ('AUTHOR','COMMITTER')]; subprocess.run(['git','-C',*sys.argv[1:]],env=e,check=True)" $repo commit-tree $tree -m $upstream
$env:FF_REPAIR_SUITES = (Resolve-Path examples/evolution).Path
python -m scripts.repair_worker --demo --demo-suite django --repo $repo --image forgeflow-linux-test:1214 --output "$repo/output"
```

`scripts.repair_predictions` 按[官方预测格式](https://www.swebench.com/SWE-bench/guides/evaluation/)导出。仅在原始任务 ID 与正式数据集一致时交给官方 harness。`--official-report` 接收其报告，分别列出通过、未解决和未知。上面的 Flask 实验只运行了官方测试分区的一题。

## 对照原方案

| 验收项 | 已有证据与剩余边界 |
|---|---|
| T01 修复 | 固定历史版本，原版 3 个目标失败，补丁后 5 项通过。独立索引和 Git bundle 已验证 |
| T02 无效结果 | 未测、回归、非白名单编辑、跳过与缺证据不计成功 |
| T03 候选 | 真实工具调用与提交标记约束正向信号。失败类型经规则映射生成草稿。浏览器演练使用模拟来源 |
| T04 不合理演进 | 根任务去重、冷却、代数阈值、环境错误和评测排除。跨进程历史消息的所有变体尚未穷尽 |
| T05 迁移 | 临时租户审查角色读取授权版本，实际调用 git.diff 与本地 Qwen。模型给出输入 5 和上限 5，核验原始结果 true、改后 false，代码未写回。越权及回滚后不注入。使用模拟任务，未测团队收益 |
| T06 隔离 | 固定用途、委派和恢复保护、来源交叉检查。问题簇和先前样本须由维护者提供，未验证所有队列恢复组合 |
| T07 撤回 | 用户与租户隔离、版本递归撤回。新修复经验没有写入向量库或 OpenViking，历史独立经验副本不在撤回范围 |
| T08 接管 | 并发领取、租约失效、旧结果被拒、重复请求、同一 Git 草稿复用。未实测远端并发建 PR |
| T09 发布 | 临时 PostgreSQL 导入 20 条模拟冻结样例，30 题模拟签名报告通过真实准入代码与 Docker 隔离预检。模型或策略变化时停止扩量。开发评测仍未达到发布条件 |
| T10 回滚 | 测试库注入时间窗口和样本，5% → 25% → 100%。分别验证紧急停用和连续失败退化，第 29 条失败时保持观察，第 30 条触发退化回滚。两次演练均恢复稳定版，每次仅一条回滚记录 |
| T11 对照 | 六组开发实验、两轮学习留出、官方单题已运行。B 缺少有效观测，未证明增益 |
| T12 降级 | 后端单元测试与 T13/T15 独立 QA 合计 4667 通过、23 跳过、409 条警告，耗时 239.84 秒。新增只读交付测试后另跑修复相关测试 30 项通过。未对生产环境做故障注入 |
| T13 交付 | Chromium 验证提交、下载与哈希、撤回。[Issue 28](https://github.com/fanfanfan333/evoforge-agent/issues/28) → [草稿 PR 29](https://github.com/fanfanfan333/evoforge-agent/pull/29)。本地批准后通过 Git 推送与 GitHub 连接器创建，重复生成复用同一提交，两次只读核验均匹配[完整文件树](delivery.json)。直接 REST 创建路径仍为模拟接口测试 |

12 月 18 日用空库迁移至 053，低权限应用账号运行 5 项集成测试，全部通过（59.62 秒）。[浏览器截图](browser.png)来自单独一次重跑，使用测试身份和模拟任务，调用实际 Worker、Ollama 和 Docker。该次 C 消耗 4,644 Token，F 消耗 1,924 Token。截图中的 4/8 指浏览器测试租户尚未预检时的状态。灰度测试使用另一个临时租户。

另一次临时库演练接通代码审查角色，5 项测试通过，耗时 11.62 秒。模型读取差异消耗 324 个输入 Token 和 30 个输出 Token，未改动测试仓库。历史草稿 PR 的[远端检查](https://github.com/fanfanfan333/evoforge-agent/actions/runs/50202094596/job/154825660151)中，前端和数据库任务通过，历史版本的 `make check` 失败。本地分别对历史基线和草稿提交运行同一 Makefile 指定的 Ruff 检查，二者均在格式检查中报告 `forgeflow/skills/candidate_compiler.py:517`。远程摘要只标出失败步骤，未核实远端完整日志。该文件不在补丁允许范围内，保留草稿，未合并。升级分支的受管格式及类型检查通过。

后端回归命令如下，数据库集成测试环境见[运行手册](../../operations/evolution.md)和[测试入口](../../../tests/integration/test_repair_learning_pg.py)。

```powershell
python -m pytest tests/unit tests/qa_independent/test_qa_t13_independent.py tests/qa_independent/test_qa_t15_interlock_probe.py --no-cov -q --disable-warnings --tb=short
```
