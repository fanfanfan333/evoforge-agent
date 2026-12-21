# 单卡首次请求实测

**质量检查通过，10 倍吞吐检查失败。** 同一批 18 个任务从 3.791 秒降至 3.231 秒，每秒完成约 5.57 个任务。相对上一版吞吐为 1.17 倍，相对[最初冻结的 4.375 秒](../transfer-gpu/README.md)为 1.35 倍。原定上限仍是每轮 0.4375 秒。39 次推理中有 31 次仅生成就超过该上限。

## 哪部分变快了

| 配置 | 第一轮（秒） | 第二轮 | 第三轮 | 中位数 | 请求 P95 的中位数 | 通过 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [上一版](../first-request/README.md) | 3.791 | 3.735 | 3.855 | 3.791 | 2.830 | 54/54 |
| 只加推测解码 | [3.977](draft-only/run1.json) | [3.764](draft-only/run2.json) | [3.688](draft-only/run3.json) | 3.764 | 3.347 | 54/54 |
| 调整写作指令，关闭推测解码 | [3.666](plain1.json) | [3.584](plain2.json) | [3.602](plain3.json) | 3.602 | 2.661 | 54/54 |
| 同样指令，开启推测解码 | [3.241](before-checks/run1.json) | [3.195](before-checks/run2.json) | [3.189](before-checks/run3.json) | 3.195 | 2.693 | 54/54 |
| 加入语义检查后重新测量 | [3.349](run1.json) | [3.231](run2.json) | [3.214](run3.json) | **3.231** | 2.776 | 54/54 |

中间两组使用相同的任务、预算、写作指令和模型，开关顺序为开、关、关、开、开、关。开启时整批吞吐为关闭时的 1.13 倍。三轮共 21 次代码推理，输出均合计 732 个 token，生成耗时中位数从 802 毫秒降到 507 毫秒。18 次写作的请求耗时中位数从 1.987 秒升至 2.125 秒。只改引擎时，整批收益很小，长尾反而变慢，因此保留可选开关。

引擎用 llama.cpp 的 `ngram-simple` 在当前序列中查找相同的 6 个连续 token，最多提出 8 个后续 token，由目标模型验证。最终三轮代码任务共接受 360/624 个候选 token，写作接受 219/360 个。生成预算未降低。短材料整理尽量保留连续原文。判断、对比和证据范围需要另外核对。模型可能因批次产生不同输出，原始回答可在表内逐项查看。

## 新增任务是否退步

另取 6 个 HumanEvalPack Python 缺陷、6 组项目实测数据和 6 份根据项目记录编写的写作任务。与固定组没有重复输入。按固定种子 0x77a7747 从排除原有项目后的 Python 数据中抽取缺陷。初次试跑时，写作标题“执行”触发其他流程，缺少推理记录。将该标题改为“步骤”后两组统一重跑，未放宽推理检查。

| 实验 | 写作 | 统计 | 代码 | 合计 |
| --- | ---: | ---: | ---: | ---: |
| [原配置](control.json) | 6/6 | 6/6 | 5/6 | 17/18 |
| [最终配置](validation.json) | 6/6 | 6/6 | 5/6 | 17/18 |

两组都未修复 `hep-54`，要求判断两个字符串包含的字符集合是否相同。旧评分会放过[前一版回答](before-checks/validation.json)中的两处错误，一处列出通过数又声称没有结果，另一处把明确的测试限制写成“无”。新增检查能拒绝这两个输出。保留[只改引擎的回答](draft-only/validation.json)供比较。新增组已用于排错，且最终测量有部分时间与 CPU 测试重叠，只用来核对质量，不能作为盲测或稳定加速证据。

写作按标题、事实词、动作和上述矛盾判分，仍可能漏掉语义问题。例如截图提示提到了复测，未明确要求给截图加演示标识。统计由程序直接计算。代码必须先有失败，再在独立容器通过示例和正式测试。重复三轮只代表同一批任务在不同调度下的表现。

## 复核与重跑

在仓库根目录执行 `python -m scripts.first_request_gate` 核对已保存的记录。返回 0 需要三轮各自用时达标、每类保持 18/18、新增组没有原先成功但现在失败的任务。未达标返回 1，记录不完整或不一致返回 2。程序可以核对记录内部一致性，无法单凭 JSON 证明机器配置。

沿用[模型与本地账号配置](../inference/README.md)和[隔离测试项目准备](../concurrent/README.md)。单张 RTX 3060 Laptop 6 GB，Qwen3 4B Instruct 2507 Q4_K_M，CUDA 13 后端。需要支持相应参数的 llama-server。使用新的项目目录，各执行一次准备命令。

```powershell
python -m scripts.concurrent_study --prepare .pytest_cache/engine-fixed
python -m scripts.concurrent_study --mode extra --prepare .pytest_cache/engine-extra
python -m scripts.serve_parallel --server $server --model $gguf --backend $backend --slots 8 --context 4096 --pool 16384 --prompt-draft
```

每轮重启模型和 API，使用空的 `RESOURCE_STORE_ROOT`。设置 `FF_WORKSPACE_MIGRATIONS` 为对应项目目录的绝对路径，`WORKSPACE_MAX_CONCURRENT_RUNS=8`、`FF_WORKSPACE_CHECK_SLOTS=12`、`FF_WORKSPACE_REUSE_SECONDS=0`、`FF_LOCAL_BATCHING=1`。隔离检查容器提前启动，每个只用一次。服务端关闭提示缓存和空闲槽保存，客户端逐次要求 `cache_prompt=false` 并检查 `cache_n=0`。同批任务可以学习先完成任务的策略。无任务预热。

模型就绪并登录后，从首次提交计到收齐全部结果，包含 API、SSE、代码检查、保存和读取，不含服务启动、载入权重、登录或浏览器渲染。固定组分三轮分别输出 run1.json、run2.json、run3.json。切到新增项目目录，重启服务，运行新增组一次。

```powershell
python -m scripts.concurrent_study --first --mode extended --clients 8 --port 18528 --out .pytest_cache/gate/run1.json
python -m scripts.concurrent_study --first --mode extra --clients 8 --port 18528 --out .pytest_cache/gate/validation.json
python -m scripts.first_request_gate --folder .pytest_cache/gate
```
