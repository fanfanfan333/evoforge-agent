# 网页工作区怎样从反馈学习

以下记录保留首版实验结果。[当前版本](../general/README.md)增加了普通对话学习，并将只读分析与操作审批分开。

首页选择任务类型后，发送仍走 `POST /workspace/tasks`。工作区按租户、账号、任务类型读取经验，执行后返回答案。工单和小票需要用户确认，系统不会把自己的猜测当答案。

## 用两张小票试一次

在一个没有小票经验的账号中选择「小票总额」。把下面三步分别发送，第一步不要确认。

1. 先试这张小票。初始结果为 10000。

```text
AIR MINERAL
8,181
SUBTOTAL 8,181
TAX 818
TL 8,999
CASH 10,000
CG 1,001
```

2. 换一张小票，把这一次的结果改为 `14000`，点「保存更正」。

```text
CRISPY CHOCO
14,000
TL 14,000
CASH 20,000
CG 6,000
```

3. 重新发送第一张，答案应为 `8999`。在第二张的回复下撤回反馈，下一次就不再使用这条经验。

浏览器验证使用的原件为 CORD 训练集第 25 行和测试集第 56 行，编号从 0 开始。上面保留了金额和相关行。另一个浏览器示例使用 Banking77 训练行 7 和测试行 1，确认新卡未送达的类别 `card_arrival` 后，测试行从 `transfer_not_received_by_recipient` 改为 `card_arrival`。两例是从成功案例中挑出的操作示范。

## 工作区接口测了什么

[接口逐条结果](routes.json)中的每行依次是公开测试集行号、正确答案、学习前答案、学习后答案。`null` 表示要求人工审批。未执行和未答都不能得分。比较只改变个人经验库，测试任务本身从不提交反馈。

| 数据 | 反馈通过 / 拦截 | 测试被拦截 | 学习前 | 学习后 | 改对 / 改错 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 银行工单 | 253 / 55 | 15 | 23/77 | 30/77 | 11 / 4 |
| 小票总额 | 184 / 6 | 5 | 87/95 | 90/95 | 3 / 0 |

工单按原始顺序每类取首条测试任务，每类尝试前 4 条合格训练样本。小票使用全部 95 条可评分测试任务，按顺序取到 184 条获准反馈为止。两轮保留相同的审批条件。工单只测了每类一个问题，不能据此推算线上成功率。

[集成测试](../../../../tests/integration/test_workspace_learning.py)使用 FastAPI TestClient，在临时目录里跑工作区和运行记录路由、异步调度、策略校验、反馈写入及再次执行。注入固定用户和租户，未经过外层登录和限流中间件。另用本地 API、Vite 和 Chromium 验证实际登录后的提交、确认、更正、撤回及项目选择。没有使用线上流量。

## 单独评估学习模块

[汇总及校验值](report.json)记录了三个阶段。第一列是空经验库，第二列用前四分之一的反馈，最后用全部反馈。直接使用网页同一套 SQLite 写入和预测代码，跳过 HTTP、任务审批和会话管理。这里和接口测试有重复的测试样本，两组数字不能相加。

| 任务 | 无反馈 | 部分反馈 | 全部反馈 | 改对 / 改错 |
| --- | ---: | ---: | ---: | ---: |
| [工单测试](ticket.csv) | 1139/3080 | 1356/3080 | 2210/3080 | 1220 / 149 |
| [工单复核](ticket_recheck.csv) | 2814/7528 | 3303/7528 | 5112/7528 | 2698 / 400 |
| [小票测试](receipt.csv) | 92/95 | 95/95 | 95/95 | 3 / 0 |
| [小票复核](receipt_recheck.csv) | 97/97 | 97/97 | 97/97 | 0 / 0 |

- [Banking77](https://huggingface.co/datasets/PolyAI/banking77) 来自 PolyAI，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。使用英文客户问题和 77 个意图类别。空库按问题与类别名的词和相邻词组合重合度判断，学习后根据 TF-IDF 相似度检索最多九条反馈并投票，保留类别名得分。按训练集顺序每类取前 32 条，共 2,464 条，部分阶段为 616 条。剩余 7,528 条去重后作为复核。官方测试集保留全部 3,080 行，其中有一组文本重复。
- [CORD v2](https://huggingface.co/datasets/naver-clova-ix/cord-v2) 来自 NAVER CLOVA，采用 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。输入仅拼接 `valid_line` 中的词，使用数据集给出的行筛选和顺序。类别、坐标和 `gt_parse` 不进入预测。只对有单个可解析总额的记录评分，训练、测试、验证分别符合 777/800、95/100、97/100。训练去重后用 736 张，部分阶段为 184 张。金额统一千位分隔和小数写法，再精确匹配。初始规则认识常见合计、税和找零等词，之后根据已确认金额所在行及相邻行、位置和数字长度学习排序。没有测试图片识别。
- 输入统一大小写和空白后计算摘要。反馈去重，剔除与评测文本重合的样本。不同措辞和近似版式仍可能相似。仅导出输入摘要、行号和判断结果。全部反馈来自公开标注，用来模拟确认，未重新训练大模型。
- 调整过程中看过测试结果。第一版只有 616 条工单经验时答对 708 条，错误集中在未见过的类别。加入相似度限制及类别名分数后为 1,356 条。工单复核集在这次调整后才评测。小票验证集曾从 97 条正确降到 96 条，原因是把礼品卡编号当成总额。随后对两组同时降低无明确合计标签的长编号权重，同时补充常用合计写法。最终小票结果包含修正后的回测，不能当作从未见过的盲测成绩。

## 数据隔离与撤回

接口 `POST /workspace/learning/{run_id}` 只接受当前租户、当前用户已完成的对应任务。提交 `{"value":"card_arrival"}` 或 `{"value":"14000"}` 确认或更正，提交 `{"value":null}` 撤回。相同输入以最后一次确认覆盖，旧任务的撤回不会删除其他任务的新反馈。删除会话会清除该会话仍持有的分类和金额反馈。

每个账号在资源存储根目录下的 `workspace-learning` 有独立 SQLite 文件，工单和小票各最多保留 5,000 条。工单保存散列特征和类别，小票保存候选特征及命中标记。特征散列不提供匿名化保证，正常会话记录仍包含原文。请使用脱敏数据。代码修复规则单独保留，未提供逐次撤回。

## 复现

在仓库根目录按[快速开始](../../../../README.md#快速开始)安装开发依赖。只核对仓库记录可运行第一条命令。重新评测需要 PyArrow，首次运行从固定版本下载公开数据，CORD 原始分片包含图片，需预留数 GB 空间。数据缓存写入 `.pytest_cache/experience`。

```bash
python -m pytest -q tests/unit/test_workspace_learning_evidence.py
python -m pip install pyarrow==26.0.0
python -m scripts.workspace_study --out .pytest_cache/workspace-result
```

再运行带公开数据的接口对照。PowerShell 可用以下命令。

```powershell
$env:EVO_ROUTE_REPORT = '.pytest_cache/workspace-result/routes.json'
python -m pytest -q tests/integration/test_workspace_learning.py
```

Bash 可运行 `EVO_ROUTE_REPORT=.pytest_cache/workspace-result/routes.json python -m pytest -q tests/integration/test_workspace_learning.py`。对照[当前路由结果](../general/routes.json)和本目录的 `report.json`。未设置变量时，日常测试仅运行无需下载数据的用例。

## 网页兼容修复

仅在服务端开启。将 `FF_WORKSPACE_MIGRATIONS` 指向管理员维护的只读目录，放在普通用户不可写的位置。每个子目录代表一个项目，名称仅用英文字母、数字、点、下划线、连字符和 @。该目录中的项目对本服务所有有代码执行权限的用户可见，仅放可共享的源码和测试。

```text
projects/
  my-package/
    src/          待检查的 Python 包
    deps/         可选的 Python 依赖
    checks.json   检查名称到 Python 断言脚本的映射
```

检查文件示例为 `{"load":"import my_package","use":"import my_package as m\nassert m.add(1, 2) == 3"}`。使用可信的管理员检查脚本。本地 API 进程需要可用的 Docker CLI、预装的 Python 3.11 镜像和本机 Ollama 模型 `qwen3:4b-instruct-2507-q4_K_M`。用 `FF_WORKSPACE_IMAGE` 指定镜像，默认 `python:3.11-slim`，运行前解析为本地镜像 ID。重启 API，选「代码修复」和项目名。浏览器不能指定主机路径或提交执行脚本。

这次用[已固定的包与断言](../migrations/checked/plan.json)注册 attrdict 2.0.1、Werkzeug 0.14.1、urllib3 1.22，通过工作区按顺序运行。前两个项目各调用一次模型，第三个复用了前两次确认的迁移方向。三个补丁都通过各自三项检查。[实际执行记录](migrations.json)保留每次改动的来源、测试结果和镜像 ID。这验证了接入，三例没有独立的无经验对照。原先的 [29 项对照](../migrations/README.md)中，两组都修好 27 项。
