# 让旧版 Python 包重新运行

一次实际修复从 [urllib3 1.22 的运行记录](checked/case-03.json)就能看懂。它在 Python 3.11 下加载失败，Agent 把 `Mapping` 和 `MutableMapping` 的导入移到 `collections.abc`，保留原来的 `namedtuple`。修改涉及两个文件。随后重新加载网址解析器，检查带端口的网址和只有路径的网址。三项都通过才输出补丁。

用相同源码单独运行命令行工具，有经验和无经验产生的补丁字节一致，均通过 `git apply --check`，未修改原始文件。无经验组使用 1 次模型调用、129 Token。读取历史后直接复用规则，调用 0 次。

## 学习和纠错过程

1. **找到失败原因。** 每次先在本地断网 Docker 中运行检查。只把缺失的模块名、接口名和源码引用的名称交给本地模型。模型只提议接口迁移位置，不能提供可执行脚本。未识别的错误保留为失败。
2. **验证成功才记录。** [修复流程](../../../../forgeflow/runtime/migration.py)按语法结构改动导入和属性引用，保留别名。所有原本失败的检查必须转为通过，已有通过项也必须保留。开启学习后生成 [SKILL.md 草稿](checked/learned/SKILL.md)和[规则变更记录](checked/learned/history.json)。记录保留代码摘要与名称映射。
3. **在新项目上复用。** [规则库](../../../../forgeflow/skills/import_migration.py)可直接复用已验证的名称。来自至少两个不同源码摘要的规则一致时，可提出同一模块中未见过的名称迁移。工具在目标 Python 镜像里逐一检查旧位置是否缺少该名称、新位置是否确实提供它。无经验组也使用相同的环境检查。
4. **出错时回退。** 如果第一步使用的经验破坏原有通过项或没有改变报错，工具丢弃该候选。学习模式会记录停用事件，剩余预算允许时改用模型。只读评测不会更改技能。多步混合失败不会直接归责给某一条旧经验。退化处理经过[回归测试](../../../../tests/unit/test_migration_agent.py)，本次新版真实任务没有触发自动停用。

## 测试任务怎么选

使用 PyPI 上的原版发行文件，提取其中的 Python 源码。未注入错误，也没有在宿主机上安装这些旧包。按可能存在历史导入问题筛选，并在原始包上预先确认报错。每个项目有 3 项人工编写的功能检查，通常覆盖加载、常用操作和边界值。结果只代表这些检查，不能替代上游完整测试。测试未覆盖网络服务或生产仓库的维护流程。

[新版清单](checked/plan.json)固定下载 URL、版本、SHA-256、依赖、检查脚本、模型摘要、镜像 ID 和实验代码摘要。4 个学习项目按顺序为 [attrdict](https://pypi.org/project/attrdict/2.0.1/)、[Werkzeug](https://pypi.org/project/Werkzeug/0.14.1/)、[sortedcontainers](https://pypi.org/project/sortedcontainers/1.5.9/) 和 [Cerberus](https://pypi.org/project/Cerberus/1.2/)。评测集没有复用学习项目。前两个项目各调用一次本地 Qwen3 4B，后两个通过复用完成。学习共计 246 Token，见[学习记录](checked/training.json)。

每个评测项目分别从原始源码开始，各组最多尝试两次。按项目随机打乱组别次序，最多两项目并发。已学习组只读固定版本，测试结果不再参与学习。另设知道正确迁移目标的[手写规则](../../../../scripts/migration_study.py)作对照。测试中断后的残缺记录另存，归档只包含相同计划下完整重跑的结果。

## 两轮实验分别说明了什么

### 第一版只按已知名称复用

[初版代码](https://github.com/fanfanfan333/evoforge-agent/tree/00f8024afdefed06cf06f55c9cae07ba41e54599) · [初版计划](plan.json) · [统计结果](report.json) · [训练记录](training.json)

| 20 个故障项目 | 修好 | 模型调用 | Token | 尝试补丁 |
| --- | ---: | ---: | ---: | ---: |
| 无经验 | 14 | 22 | 2,671 | 22 |
| 完成第 1 个学习任务 | 15 | 13 | 1,569 | 26 |
| 完成全部 4 个学习任务 | 17 | 7 | 866 | 24 |
| 手写规则 | 20 | 0 | 0 | 20 |

首版 4 个学习项目中仅 2 个通过，另 2 个未写入规则。虽然净增 3 个成功项目，但 [funcy](case-12.json) 从能修复变成失败，未达到保留所有原有成功项目的要求。仅记住部分名字会漏掉同一项目内其他需要迁移的接口。因此新版增加了环境检查，修复数变化包含这项工程改动。

### 新版在目标环境里确认每一个名称

[新版计划](checked/plan.json) · [完整统计](checked/report.json) · [补丁记录示例](checked/case-03.json)

| 29 个故障项目 | 修好 | 模型调用 | Token | 尝试补丁 | 各项目耗时之和 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 无经验，模型选择目标模块 | 27 | 28 | 3,415 | 28 | 95.98 秒 |
| 有经验，历史规则选择目标模块 | 27 | 0 | 0 | 28 | 77.17 秒 |
| 手写规则直接指定目标模块 | 27 | 0 | 0 | 28 | 60.36 秒 |

- 旧的 20 个项目中，三组都通过 20 个。新增 9 个项目在新版规则确定后评测，三组都通过 7 个。新增项目中模型调用由 8 次降到 0 次。另一个原本正常的项目 `toolz` 在全部组别都没有修改，未计入修复分母。
- [requests-toolbelt 0.8.0](checked/case-28.json) 修正导入后还依赖当前 `urllib3.contrib` 中缺失的 `appengine`。[configparser 3.5.0](checked/case-29.json) 遇到 `pkg_resources` 初始化错误。两者都保留在失败分母中，未交付补丁。
- 每组耗时加总包含容器启动、排队和测试，未包含下载、学习和模型预热。每项只跑一次正式对照。零调用仍有执行成本。手写规则在已知迁移场景里更快。尚未验证其他错误类型或通用代码任务上的准确率提升。

## 在自己的项目上试用

在仓库根目录安装项目 Python 依赖。需要本地 Ollama 模型 `qwen3:4b-instruct-2507-q4_K_M` 和已有的 Python 3.11 Docker 镜像。镜像需包含任务所需依赖。仅使用可信的本地源码、检查脚本和规则历史。工具不会把草稿自动发布到工作区。

准备源码目录和独立的检查文件。例如，为旧版 urllib3 创建 `checks.json`，源码目录应直接包含 `urllib3/`。

```json
{
  "load": "from urllib3.util import parse_url",
  "use": "from urllib3.util import parse_url\nassert parse_url('https://example.org:443/foo').port == 443",
  "boundary": "from urllib3.util import parse_url\nassert parse_url('/foo').host is None"
}
```

```bash
python -m scripts.migration_agent ./src ./checks.json ./trial-1 --learn
python -m scripts.migration_agent ./another-src ./another-checks.json ./trial-2 --library ./trial-1/draft/history.json --learn
```

默认使用本地 `python:3.11-slim` 镜像，可通过 `--image` 指定其他已准备好的镜像。每次使用新输出目录。检查 `report.json` 后再审阅 `proposal.diff`。只有验证成功才生成补丁。去掉 `--learn` 可以只读复用规则。需要回滚时，指定上一次输出的 `history.json`。学习库按本地文件隔离，需由使用者明确指定，不会自动跨工作区加载。

## 复核

从仓库根目录离线重新统计两版结果。核对运行记录并不需要模型、Docker 或网络。

```bash
python -m scripts.migration_report docs/quality/evolution/migrations
python -m scripts.migration_report docs/quality/evolution/migrations/checked
python -m pytest tests/unit/test_migration_agent.py --no-cov -q
```

以下命令会按清单下载发行包，检查摘要并重建每次候选补丁。这个步骤不会重新执行测试。

```bash
python -m scripts.migration_report docs/quality/evolution/migrations/checked --verify-sources .pytest_cache/legacy-release
```

完整重跑需要 Python 3.12、Docker 和上述 Ollama 模型。归档使用的本地镜像标签为 `forgeflow-linux-test:1214`。可用 `--image` 指定本地镜像，镜像中的依赖版本会影响结果。第一次命令记录新计划，第二次检查计划并执行。原始归档始终保留。

```bash
python -m scripts.migration_study docs/quality/evolution/migrations/checked/plan.json .pytest_cache/new-study
python -m scripts.migration_study docs/quality/evolution/migrations/checked/plan.json .pytest_cache/new-study --run
python -m scripts.migration_report .pytest_cache/new-study
```
