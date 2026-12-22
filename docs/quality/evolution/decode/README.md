# 单卡解码与工作区首次请求

**整体验收未通过。** 固定任务相对上一版吞吐提高 3.4%。新增的写作和修复任务中，三批总用时增加 2.4%。开关默认关闭。模型单独运行的加速倍数不能直接用于工作区。

对照代码为 cec5d2d，首份题单和规则在 3a6d4e1 提交，候选在 e7930c6 冻结。随后只改评测、测试和文档，未再改运行时、模型或引擎配置。补充题单在 c7dffc5 固定。详见[事先约定的规则和补充说明](protocol.md)。

## 纯模型吞吐

一张 RTX 3060 Laptop 6 GB，CUDA 13 后端，llama-server 22089e2be，Qwen3 4B Instruct 2507 Q4_K_M，沿用[相同模型文件](../inference/README.md)。每轮向已加载模型的服务同时发送 64 个不同问题，每题生成 80 个 token。服务端关闭提示缓存，逐条核对提示缓存命中和使用量中的缓存计数，两者均为零。测量包含提示处理和 HTTP 往返。原始记录包含输入与输出摘要，80 个 token 可能截断回答，不能衡量正确率。

| 处理方式 | 第 1 轮（秒） | 第 2 轮 | 第 3 轮 | 中位数 |
| --- | ---: | ---: | ---: | ---: |
| 单槽逐个处理 | [63.1487](large-serial.json) | — | — | 只测一次 |
| 原版 64 槽 | [6.8627](large-control1.json) | [6.9155](large-control2.json) | [7.0037](large-control3.json) | 6.9155 |
| 候选 64 槽 | [6.0159](large-gpu1.json) | [5.9921](large-gpu2.json) | [5.9880](large-gpu3.json) | 5.9921 |

候选每秒生成约 854 个 token。同为 64 槽时吞吐提高 15.4%，相对单槽为 10.54 倍。单个请求在批次内的生成耗时中位数从 5.474 秒降至 4.188 秒，提示处理从 0.655 秒增至 1.593 秒。单槽和多槽共用相同权重及每请求 4096 token 上限，多槽共享 16384 token 活动池。

`--gpu-greedy` 面向温度为零的专用服务。请求在后端采样，只使用温度采样器，逻辑批上限 8192，物理批上限 1536。纯模型探针两组均关闭推测解码。工作区两组均开启 `--prompt-draft`，候选在同一请求内匹配 4 个连续 token，最多试写 10 个，原版分别为 6 和 8。每段都由原模型验证。未修改任务预算或测试。另一次[已排除的试验](cuda-dev.json)虽通过旧评分，却出现连续重复的文字。当前检查会拒绝这类输出。

## 工作区

8 个客户端。每轮重启模型服务和工作区 API，使用空存储、12 个提前启动的一次性检查容器。登录后从首次提交计至收到最后一个结果，含 SSE、持久化、代码检查和读取，不含启动、登录、模型载入与浏览器渲染。固定组每轮 6 份写作、6 次统计、6 个代码修复。

| 同一批任务 | 整批用时（秒） | 中位数 | 通过 |
| --- | --- | ---: | ---: |
| [上一版](../engine/README.md) | 3.349、3.231、3.214 | 3.231 | 54/54 |
| 本次候选 | [3.043](run1.json)、[3.282](run2.json)、[3.126](run3.json) | 3.126 | 54/54 |

固定组 39 次模型调用中有 28 次仅生成就超过原定的整批上限 0.4375 秒。相对最初 4.375 秒基线为 1.40 倍。另有[上一轮新增组](validation.json)维持 17/18。

## 新增 108 个任务

原有三个数据领域继续使用不同的源行。问题来自 Gapminder 人口、餐厅账目、共享出行数据与 HumanEvalPack Python 缺陷，题面由项目生成。写作检查数字、对象对应、比较选择和推论边界，不能代表全面的语义判断。代码在隔离容器中检查原始失败与修改后两套测试。各组按题比较，每个任务在两组中各提交一次。

**[第一组](inputs.json)** 包含 18 个写作、18 个统计、18 个修复任务。两组按记录均通过 41/54，分别为 16、13、12 个。首批的两条统计请求在两组中都触发通用推理，输入为 4839 和 4844 个 token，超过单请求上限。客户端在缺少推理记录时抛出异常。两份日志各记录 16 个结果，其中 14 个通过，另两项计失败。保留[对照日志](control1-partial.txt)和[候选日志](candidate1-partial.txt)，未重跑、补写计时或假定逐题一致。随后修正客户端，拒绝的请求仍计失败并保留其余记录。[对照二](control2.json)和[候选二](candidate2.json)各通过 13/18，[对照三](control3.json)和[候选三](candidate3.json)各通过 14/18。这两批也缺少完整推理记录。第一组无法证明加速或全部任务无退步。

**[补充组](supplement.json)** 使用另外 27 份写作和 27 个代码缺陷。三批均取得完整记录。

| 批次 | 原版（秒） | 候选（秒） | 原版通过 | 候选通过 |
| --- | ---: | ---: | ---: | ---: |
| 1 | [16.279](more-control1.json) | [18.168](more-candidate1.json) | 15/18 | 15/18 |
| 2 | [13.287](more-control2.json) | [12.197](more-candidate2.json) | 14/18 | 14/18 |
| 3 | [10.023](more-control3.json) | [10.163](more-candidate3.json) | 13/18 | 13/18 |
| 合计 | 39.589 | 40.528 | 42/54 | 42/54 |

逐题无回退也无新增通过，写作 22/27，修复 20/27。两组均有 78 次真实推理，缓存命中均为零。代码修复单请求中位数从 2.107 秒降至 1.931 秒，写作从 3.716 秒升至 3.976 秒。生成总量从 8059 增至 8362 个 token。长任务影响收齐结果的时间，例如未修好的 hep-129 从 10.445 秒增至 12.201 秒。

## 如何核验

在仓库根目录运行 `python -m scripts.decode_gate` 检查归档。所有门槛通过返回 0，本次返回 1，无法解析的输入返回 2。运行 `python -m scripts.decode_holdout` 可在有完整 Git 历史和 Plotly 7.1.0 的环境重建两份题单。支持复核记录一致性，硬件和进程启动状态仍需实机复现。

实机重跑沿用[账号、数据文件和环境变量](../engine/README.md)。每次执行使用新输出路径。以下命令分属独立终端。纯模型对照去掉 `--gpu-greedy`，单槽再将槽数设为 1 并去掉 `--pool`。工作区服务还要加 `--prompt-draft`。

```powershell
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 64 --context 4096 --pool 16384 --gpu-greedy
python -m scripts.inference_probe --large --out .pytest_cache/recheck/large-gpu1.json

python -m scripts.concurrent_study --mode supplement1 --prepare .pytest_cache/recheck/tasks1
$env:FF_WORKSPACE_MIGRATIONS = (Resolve-Path .pytest_cache/recheck/tasks1).Path
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384 --prompt-draft --gpu-greedy
python -m uvicorn forgeflow.api.main:app --host 127.0.0.1 --port 18528
python -m scripts.concurrent_study --first --clients 8 --mode supplement1 --port 18528 --out .pytest_cache/recheck/more-candidate1.json
```

固定组用 extended，旧补充组用 extra，新任务依次用 sealed1 至 sealed3、supplement1 至 supplement3。各模式使用对应的项目目录，完整命名见本目录。用 `python -m scripts.decode_gate --folder .pytest_cache/recheck` 复核全套新记录。
