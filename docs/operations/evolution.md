# ForgeFlow 代码修复实验

支持按固定 Git 版本回放白名单 Python 文件。候选按已验证的成功记录和失败类别套用规则，包含经验、操作步骤和执行顺序。默认关闭学习写入、在线召回和发布。开发实验不能发布。参见[验收记录与跨项目结果](../quality/evolution/README.md)和[原始方案](../forgeflow-self-evolution.md)。

## 先核对实测结果

在已安装项目依赖的仓库根目录执行下列命令。读取已保存的逐题回执和补丁即可重算，无需模型或数据库。

```powershell
python -m scripts.summarize_evolution docs/quality/evolution/replay/demo/1
```

[历史版本 88bf7a4](../../examples/evolution/verdict.json) 在测试退出码缺失、非零退出码与结构化结果冲突、无有效计数时误判结果。每组使用同一模型、镜像、起始源码和公开测试，最多尝试两次。确定补丁后重新启动容器，分别检查原版和补丁版。模型只接收公开样例。独立检查文件也在仓库中，开发者能查看，不能当作盲测集。

| 组别 | 修改内容 | 独立检查结果 | 本次输入和输出合计 Token |
|---|---|---|---:|
| C | 基线 | 未通过，仍有两项失败 | 4607 |
| D | C 加失败经验 | 未通过 | 4546 |
| E | D 加操作步骤 | 未通过 | 4595 |
| F | E 加执行顺序，第二次尝试结合失败参数修订条件 | 5 项通过 | 1924 |

查看[逐题报告](../quality/evolution/replay/demo/1/report.json)、[基线回执](../quality/evolution/replay/demo/1/0000-C/receipt.json)、[候选回执](../quality/evolution/replay/demo/1/0000-F/receipt.json)和[候选补丁](../quality/evolution/replay/demo/1/0000-F/patch.diff)。测试前有三项失败，两项回归检查已通过。补丁还改写了格式和文档字符串，合入前需要人工审查。

演示用三条模拟失败生成草稿，模型生成与 Docker 测试实际执行。早期补丁遗漏通过与失败混合的结果，扩充检查后暴露回归。`paired/`、`final/` 和 `development.json` 是早期调试记录，最新回放在 `replay/demo/1/`。同一题多次参与了开发，不能据此估算整体收益。新报告对不足 30 题或存在缺测的比较不输出置信区间。原始回执可校验本地文件的一致性，未经外部签名。

## 重新生成补丁

要求 Git 历史包含样例提交、Docker 能运行 Linux 容器、本机 Ollama 监听 127.0.0.1 的 11434 端口。实测使用本地镜像 `forgeflow-linux-test:1214`，镜像 ID 和模型记录在[实验清单](../quality/evolution/replay/demo/1/experiment.json)。也可使用项目的 `Dockerfile.codeplane` 构建包含 Python 和 pytest 的镜像。镜像或模型变化可能影响结果。

```powershell
git cat-file -t 88bf7a45aa9433ad7b1c6859172da61ef8b92ba1
ollama list
$image = 'forgeflow-linux-test:1214'
# 如缺少镜像或模型，按需准备
# docker build -f Dockerfile.codeplane -t forgeflow-codeplane:1.49.6 .
# $image = 'forgeflow-codeplane:1.49.6'
# ollama pull qwen3:4b-instruct-2507-q4_K_M
$out = ".pytest_cache/repair-$(Get-Date -Format yyyyMMdd-HHmmss)"
python -m scripts.repair_worker --demo --image $image --output $out
python -m scripts.summarize_evolution "$out/demo/1"
```

只比较 C 和 F 时增加 `--paired-only`。每次使用新目录，程序拒绝覆盖原实验。演示不写业务库、不修改工作区源码。评测只适合受信任的任务清单与测试环境，测试与被测代码在同一容器中运行，结果不能作为对抗恶意代码的证明。

## 启用数据库模式

1. 使用独立测试库先核对迁移。给迁移进程配置 `POSTGRES_MIGRATION_URL`，执行 `python -m alembic upgrade head`，确认版本 053。业务进程使用现有 `POSTGRES_URL` 和 `POSTGRES_SYNC_URL`。业务角色应受行级安全策略约束，对 `repair_signals`、`repair_versions`、`repair_experiments`、`repair_lanes`、`repair_pins` 有 SELECT、INSERT、UPDATE 权限，对 `repair_history` 仅有 SELECT 和 INSERT。
2. 在 API、任务执行进程和评测 Worker 的环境中设置 `STORAGE_BACKEND=postgres`、`FF_REPAIR_LEARNING=1` 并重启相应服务。仅在受信任的机器上给评测 Worker 提供 Docker 权限。以下命令中的租户名需替换为实际租户。

```powershell
$env:STORAGE_BACKEND = 'postgres'
$env:FF_REPAIR_LEARNING = '1'
$env:FF_REPAIR_OUTPUT = Join-Path (Get-Location) '.pytest_cache/repair-jobs'
python -m scripts.repair_worker --tenant my-tenant --image $image --output $env:FF_REPAIR_OUTPUT
```

3. 已登录用户的任务按租户、用户、类别和基线分组。30 天内至少 3 个不同来源才生成草稿。按用户和类型冷却 24 小时，最多 3 代。未测只记录诊断。失败类别取自断言名称中的受控关键词，冲突时降为一般失败。成功侧要求真实工具回执、验收要求满足、有效测试和提交标记。原有成功技能建议保留。下载开发补丁时 API 进程须配置同一 `FF_REPAIR_OUTPUT`，只读挂载即可。
4. 在评测页打开“修复经验与版本评测”，检查来源并运行历史缺陷对照。也可给 Worker 增加 `--auto-suite example` 自动调度。自定义套件由管理员放到 `FF_REPAIR_SUITES/<套件名>/*.json`，API 和 Worker 使用相同文件。每项参照样例清单，引用同目录下的测试文件并指定完整 SHA。普通开发套件检查标识重叠，预注册留出套件还核对问题家族等来源字段。
5. 查询 `GET /evolution/versions` 和 `GET /evolution/runs/{run_id}/lineage`。向 `POST /evolution/experiments` 提交 `{"version":"草稿的64位哈希","suite":"example"}`，用返回的 id 查询 `GET /evolution/experiments/{id}`。重复提交同一版本、同一套件内容返回相同任务。每次领取使用独立目录，失联 12 分钟后可接管，最多领取 3 次，过期执行者无法提交。

## 撤回、停用与发布

- 若 Ollama 连接中断，先确认 `ollama list` 能列出目标模型，再点击“重试实验”或调用 `POST /evolution/experiments/{id}/retry`。仅允许重试执行异常，已完成的负结果保持不变。手动重试和超时接管共用 3 次领取额度。
- 评测页可撤回来源，对应 `POST /evolution/runs/{run_id}/revoke`。派生草稿停用，在途任务无法再提交有效结果。已导出的文件需单独处理。
- 暂停评测时停止 Worker。关闭新学习写入时将 `FF_REPAIR_LEARNING` 置为 0 并重启相关进程。此开关也会关闭受保护的实验管理接口。如需回滚先执行回滚，或启用强制稳定版开关。降级迁移会删除历史数据，不用于日常停用。
- 管理员固定 `CODEPLANE_TRANSPORT=docker` 和 `CODEPLANE_DOCKER_IMAGE=sha256:…` 后，调用 `POST /evolution/preflight`，再查 `GET /evolution/interlock`。隔离检查仅对当前租户和进程有效，15 分钟后须重测。[预检记录](../quality/evolution/preflight.json)满足 5/8 项，尚缺 R4 冻结评测集、R7 真实回滚证据、R8 效果对照。离线回滚演练只验证了切回稳定版和单条回滚记录。发生异常时停用草稿并保持既有稳定版本。
- 补丁保存在实验目录。下列命令在本地重跑验证，不发起 GitHub 请求。实际交付需另行授权并核对目标仓库、分支基线、Issue、操作者及补丁，再向本地工具提供确认哈希与凭据。仅支持草稿 PR，无自动合并。CLI 直接创建 PR 的 REST 写入路径仅通过模拟接口验证。

```powershell
$dir = 'docs/quality/evolution/replay/demo/1'
$id = (Get-Content "$dir/experiment.json" -Raw | ConvertFrom-Json).image
python -m scripts.deliver_repair examples/evolution/verdict.json "$dir/0000-F/patch.diff" --image $id --tenant local --actor dry-run --repository demo/local --branch main --issue 1
```

仓库更名后，可只读核对[历史草稿 PR #29](https://github.com/fanfanfan333/evoforge-agent/pull/29) 的提交与[原始交付回执](../quality/evolution/delivery.json)。旧审批摘要绑定原仓库名，不能用它授权新仓库上的操作。以下命令只比较提交 ID，不会创建 PR，也不会重新核验审批和草稿状态。

```powershell
$receipt = Get-Content docs/quality/evolution/delivery.json -Raw | ConvertFrom-Json
$ref = git ls-remote --exit-code https://github.com/fanfanfan333/evoforge-agent.git refs/pull/29/head
if ($LASTEXITCODE -ne 0 -or ($ref -split '\s+')[0] -ne $receipt.commit) { throw 'Draft head changed' }
```

## 六组对照、持续学习和官方单题复现

先重算离线记录。六组压缩包的 SHA-256 为 `5154628eb53267ed46083a0319b2c7d0d4a0c9893edf17a1a93ca2fa3077c876`，两轮学习压缩包为 `9968fbcf67429c7c4b23374be2edf9f39a9e8abae1bdfdb1f697c2224eec5fcd`。重算不连接模型。

```powershell
$evidence = 'docs/quality/evolution'
$matrix = Join-Path .pytest_cache ([guid]::NewGuid().ToString('N'))
Expand-Archive "$evidence/matrix/receipts.zip" $matrix
python -m scripts.summarize_evolution $matrix
python -c "from pathlib import Path; from scripts.repair_continual import replay; print(replay(Path('docs/quality/evolution/continual/receipts.zip'))['fixed'])"
```

重新运行模型时使用新的目录。按[验收报告](../quality/evolution/README.md)的 QuixBugs 和 Django 命令先准备压缩包与临时仓库 `$repo`。六组对照需要包含旧版 OpenHands 的 `forgeflow-codeplane:1.49.6`。Parquet 读取额外依赖 `pyarrow`。下载的数据保留在本地缓存，模型进程不接收官方测试或参考补丁。

```powershell
python -m scripts.repair_matrix --archive .pytest_cache/quix.zip --django $repo --output .pytest_cache/matrix-new
Invoke-WebRequest 'https://huggingface.co/datasets/bigcode/humanevalpack/resolve/9a41762f73a8cb23bb5811b73d5aab164efcf378/python/test-00000-of-00001.parquet' -OutFile .pytest_cache/pack.parquet
python -m scripts.repair_continual .pytest_cache/pack.parquet .pytest_cache/rounds-new
Invoke-WebRequest 'https://huggingface.co/datasets/princeton-nlp/SWE-bench_Lite/resolve/main/data/test-00000-of-00001.parquet' -OutFile .pytest_cache/lite.parquet
python -m scripts.repair_lite .pytest_cache/lite.parquet pallets__flask-4045 src/flask/blueprints.py Blueprint.__init__ --output .pytest_cache/flask-new
python -c "import json,pyarrow.parquet as pq; from pathlib import Path; Path('.pytest_cache/lite.json').write_text(json.dumps(pq.read_table('.pytest_cache/lite.parquet', filters=[('instance_id','=','pallets__flask-4045')]).to_pylist()))"
```

在单独的 Linux 评测环境安装 `swebench==4.1.0`，使用 Docker 和[官方评测器](https://www.swebench.com/SWE-bench/guides/evaluation/)。实测镜像为 `swebench/sweb.eval.x86_64.pallets_1776_flask-4045@sha256:1425b0801ddf4b2607e552e56516cce3d389bab0a3ce06f58e6fa6a7835c703c`。运行 ID 应保持唯一，避免旧日志被复用。下面使用存档预测，换成新预测文件即可评测新运行。

```bash
for group in C F; do
  python -m swebench.harness.run_evaluation -d .pytest_cache/lite.json -p "docs/quality/evolution/lite/$group.jsonl" -i pallets__flask-4045 --max_workers 1 --cache_level instance --timeout 240 --run_id "replay-$group-$(date +%s)"
done
```

## 发布前的独立检查

下列步骤只适用于新的封存实验。已公开的开发任务不能用于解锁发布。实验执行者与清单维护者需要独立管理，签名密钥仅交给受信任的服务进程，不挂入测试容器。

1. 管理员通过 `POST /eval/golden-sets` 导入人工策划的回归集。修复审批读取本租户最新冻结集，要求至少 20 条，并复算内容哈希。此检查核对登记信息，不能替代对应候选的逐项回归。预检需使用与评测相同的固定镜像，模型名称须与 `codeplane_model_name()` 一致。
2. 在 `FF_REPAIR_SUITES` 下建立以 `holdout-` 开头的目录。每道题的 JSON 除开发示例字段外需提供 `repository`、`issue_id`、`cluster`、`patch_fingerprint`。后者只提供 SHA-256 指纹，标准答案不能放进工作区。至少 30 题、3 个仓库。相同 ID、仓库和问题号组合、仓库和提交组合、补丁指纹或问题家族跨区重叠时会拒绝执行。清单维护者负责验证来源和近重复簇。
3. 执行 `python -c "from forgeflow.evaluation.experiments import suite_spec; print(suite_spec('holdout-v1'))"`。按输出顺序记录文件中的 `instance_id` 列表和 `spec_hash`。由维护者在套件目录之外创建 JSON 文件，字段如下。

| 字段 | 内容 |
|---|---|
| `purpose`、`tenant`、`owner`、`suite` | 分别填写 `holdout`、租户、草稿持有者、目录名 |
| `version`、`spec_hash`、`golden_hash` | 草稿版本、套件哈希、当前冻结集哈希（保留 `sha256:` 前缀和 64 位小写十六进制摘要） |
| `ids`、`training_runs` | 按清单顺序的实例 ID 数组和授权学习来源 run ID 数组 |
| `prior` | 非空数组。覆盖已有分区，每项含 `instance_id`、`repository`、`issue_id`、`cluster`、`sha`、`patch_fingerprint`，均为字符串 |
| `repositories`、`project` | 仓库名到 Worker 只读 Git 路径的映射，以及任务执行端的目标项目绝对路径 |
| `model`、`image`、`auto_publish` | 模型名称、Docker 镜像 ID、是否允许尝试自动准入。默认保持 false |

4. API 和 Worker 配置 `FF_REPAIR_RELEASE_FILE` 为此文件路径、`FF_REPAIR_RELEASE_SHA256` 为文件的原始字节摘要、`FF_REPAIR_SIGNING_KEY` 为至少 32 字符的随机密钥。用凭据管理服务注入，不提交到仓库。API、Worker 与任务执行进程应从同一受控配置读取相关开关。模型名称和代码版本另行归档，名称本身无法防止模型权重更新。
5. 由持有草稿的用户在评测页输入套件名发起实验。Worker 对 C 和 F 重算全量逐题回执，核对预算与镜像，签名绑定用户、版本、任务、清单、草稿、分数和回执哈希。缺测、关键回归、少于 30 题、净收益不到 5 个百分点或配对区间下界不大于零均不能发布。普通开发报告没有发布签名。
6. `FF_REPAIR_PUBLISH=1` 时，具备管理员角色的草稿持有人可用 `POST /evolution/experiments/{id}/approve` 请求 5% 灰度。批准前还核对 R1–R6、基线、签名、套件、当前模型和镜像，以及报告是否在 7 天以内。自动路径还需平台自动发布开关与清单授权，且本项目近 30 天有回滚后新任务成功记录，并且每成功任务 Token 与 P95 均不高于基线。此处的 R7、R8 证据只用于该实验，不会解锁全平台。
7. 审批前设置 `FF_REPAIR_RECALL=1`。仅向显式声明 `repo_path` 的同用户、同租户、同项目任务注入。代码审查子角色会重新查证权限。可独立设置 `FF_REPAIR_MEMORY`、`FF_REPAIR_SKILL`、`FF_REPAIR_POLICY` 为 0 关闭组件。审批和扩量时要求召回和三项组件均开启，模型、Docker 镜像、套件内容和最新冻结集与评测一致。配置改变会阻止扩量，已分配的流量需另行回滚。实际代码任务通过现有 OpenHands 上下文读取指引。开发评测器使用独立的结构化编辑路径，线上效果需要另外测量。
8. 固定根任务分桶，按 5%、25%、100% 推进。每阶段两组各至少 30 个有效观测、至少 24 小时。监控用技术验证结果，不把模型自述视为用户采纳。回滚阈值沿用 `rollout/rollback.py`。紧急时调用 `POST /evolution/experiments/{id}/rollback` 或设置 `FF_REPAIR_FORCE_STABLE=1` 并重启。首次上线的稳定目标是关闭修复指引。撤回来源递归停用依赖版本。审计记录保存在 `repair_history`。

## 验收边界

在已完成 053 迁移的专用临时测试库中，可以运行以下集成测试。它写入模拟任务，使用 FastAPI 测试身份，跳过真实登录。设置镜像后会额外启动实际 Worker 进程并执行本地模型和 Docker 对照测试。浏览器验收依赖已构建的 frontend/dist 和 Playwright Chromium。不要连接业务库。

```powershell
$env:FF_EVOLUTION_TEST = '1'
$env:FF_EVOLUTION_LIVE_IMAGE = $image
$env:FF_EVOLUTION_BROWSER = '1'
$env:FF_EVOLUTION_REVIEW_MODEL = 'qwen3:4b-instruct-2507-q4_K_M'
python -m pytest tests/integration/test_repair_learning_pg.py -s --no-cov
```

2026-12-17 至 18 日在 `eb102f62` 的基础上验证，交付分支为 `codex/forgeflow-evolution-20261218`。

| 检查 | 实测结果 |
|---|---|
| 单元测试及 T13、T15 两组独立 QA | 见[验收记录](../quality/evolution/README.md) |
| PostgreSQL 16 临时库，从空库迁移至 053，业务角色无超级用户及绕过行级安全权限 | 5 项通过。含来源撤回、接管、失败重试、灰度退化和紧急回滚两种演练，以及模拟任务 → 浏览器 → API → 独立 Worker → 本地模型和 Docker → 下载补丁，C 失败、F 通过 |
| 前端 | 7 项单元测试通过，构建通过，存在大于 500 kB 的分包告警。浏览器使用测试身份 |
| 补丁交付 | 独立验证 5 项通过。通过 Git 和 GitHub 连接器交付至隔离分支，重复生成 Git bundle 及核验草稿均复用同一提交 |

完成了同用户、同项目内向代码审查角色传递经验的隔离演练。首次测试遇到模型输出缺字段、读反新旧行为。增加结构化输出并明确原始行与修改行后，模型生成的反例通过独立运算检查。未验证独立多仓库留出收益、真实灰度流量及生产回滚。
