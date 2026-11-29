# 双端 Python REPL 迭代记录

按公开提交追踪用户能看到的变化。功能验收说明某个输入能得到正确结果，整项工作的时间和成本需查同题实测。[测评记录与原始会话](../results/README.md) · [48 轮题本](../tasks.json)

| 公开提交 | 使用者能看到的变化 | 可复核的证据 |
| --- | --- | --- |
| `4dd797a` | DSH 与 AGY 共用安全检查逻辑。恢复旧副本时，绑定在函数里的数据和直接读到的副本保持一致。 | [副本测试](../../../python-repl-core/tests/test_recovery_copies.py) |
| `7a64a1e` | 可重新导入的模块在重启后恢复到原变量名。查看技能时先读摘要，完整清单仍可取得。 | [AGY 重启用例](../../../agy-python-repl/tests/test_kernel_restart.py) · [技能发现用例](../../../python-repl-core/tests/test_skills_runtime.py) |
| `c51d4f7` | 保存副本时明确传入变量名；搜索结果提供可直接取用的路径、行号和正文。 | [两端共享使用契约](../../../python-repl-core/tests/workbench_contract.py) · [AGY 工具用例](../../../agy-python-repl/tests/test_builtin_tools.py) |
| `714e9ff` | 预览及查询大小能辨认保存在副本里的内置工具回执。排名任务的引导收紧到用户所问的字段和并列项。 | [DSH 回执验收](../../../dsh-python-repl/test/python/test_result_safety.py) · [AGY 工作区验收](../../../agy-python-repl/tests/test_prelude.py) · [共享预览测试](../../../python-repl-core/tests/test_introspect.py) |

`714e9ff` 是长程题的首个受测 REPL 提交。 AGY 最早三组未能覆盖全部运行代码的指纹，其 48 轮作为独立观察保留。另从 94 个只读源文件锁定的同一提交冷启动，并用原生工具的返回值核实实际加载的模块。可核对[同一提交的两端成绩和原始会话](../results/round-001/README.md)，以及[版本趋势和四种模式的逐项对照](../results/README.md#版本趋势与四种模式对照)。

首轮之后，DSH 两种模式共用的交付设置进入修复验收。受影响的 DSH 原始成绩只用于复盘。修复试验单列新旧题包和实际答卷，后续重新启用版本对比需要同条件完整工作流。[DSH 修复记录](../results/dsh-format-repair/README.md)

在仓库中运行 `git show 714e9ff` 可以查看该次实现和同时增加的验收。后续追加记录时，写明受测提交、作用宿主、改动带来的实际差异，然后链接同一提交的成绩、固定基准和出现差异的原始轮次。
