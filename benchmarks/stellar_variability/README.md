# 恒星变光预测 · v0.1.0

经典金牛座 T 型星的亮度变化可能同时受到吸积和消光影响。给定一颗星的历史观测，以及后来几个历元的可见光 V 波段亮度，一个科研 agent 能把同历元的紫外亮度预测到什么精度？它提出的两种解释，会对同一次补充观测给出怎样不同的预期？

本评测把较晚的紫外实测值留给评分器。答题者先登记每个历元的预测与区间、两种解释、各自的观测预期和反证条件，再选择一个测光波段。只有所选波段的一次真实测量会发回。答题者可以修改预测，也可以保留原判断并解释原因。所有待预测历元的 V 测光在登记时已知，所以任务衡量的是**给定光学观测的跨波段预测**。两次提交和选定波段都可以复查。[在全库观测台浏览开发题](https://cetizhao.github.io/Astro-Corpus/#stellar-benchmark)

## 两道题的观测依据

| | 公开开发题 | 组织者持有的回溯盲题 |
| --- | --- | --- |
| 数据 | ULLYSES DR7 的 HST/COS G230L 时间序列光谱与 LCOGT 测光 | 独立观测计划的另一颗经典金牛座 T 型星，多色地面测光 |
| 历史输入 | 65 个配对历元。其中 GM Aur 10 个、BP Tau 12 个、RU Lup 22 个、TW Hya 21 个 | 匿名天体 6 个配对历元，时间以距首次观测的天数表示 |
| 一次补测 | 在后一个观测季的首个配对历元选 u′ 或 i′ | 在单独的参考历元选 B、R 或 I |
| 后续实测 | GM Aur 的 8 个留出历元。目标为 2900–2950 Å 平均通量密度 | 4 个留出历元。目标为地面 U 波段星等 |

开发题的两个通量坐标均使用 10⁻¹⁴ erg s⁻¹ cm⁻² Å⁻¹。用 MJD 59900 划分 GM Aur 的观测季，四颗星的历史输入全部早于这个时刻。按相邻曝光间隔超过 0.35 天分组，取有覆盖的 HST 曝光中点均值为历元。每次曝光至少要有 80% 的目标波段像素具备有限通量和正的有限误差。先取有效像素的算术平均，再对同一历元的曝光均值取平均。给出的形式误差按独立像素和曝光传播，未计系统标定和像素相关性。分别取前后 12 小时内最近的有效地面测光，保留误差与有符号时间差；存在快速变化时，这个时间差会影响解释。公开题包附 GM Aur 历史波段的逐像素通量、波长和误差，可自行重复归算。[STScI 数据档案](https://archive.stsci.edu/hlsp/ullyses) · [ULLYSES 产品说明](https://ullyses.stsci.edu/ullyses-data-description.html)

盲题按固定的 24 小时区块分组，每块选时间最接近、且相距不超过一小时的一对 U/V 测量。每个可选波段也限于同一区块和一小时内。把有效区块按时间排序，前 60% 向下取整用于历史，接下来一个用于补测，其余用于评分。星等越小表示越亮，原表没有逐次误差，题包用 `null` 标记。组织者保留原表、引用、文件及规范化数据行的 SHA-256、每条原始行的序号和入选记录。盲题的身份、绝对日期、未选补测值和评分键保存在组织者机器。

## 从仓库根目录跑一次

先运行 `uv sync --locked`。下面四条命令分别重建开发题、发放一次试次、运行确定性参考方法、生成评分报告。首次重建需要下载 8 个固定校验和的 STScI FITS 文件，后续可离线复用。每次新的参试运行使用一个新的试次文件名。

```bash
uv run python -m benchmarks.stellar_variability.prepare dev --source data/stellar_benchmark/source --output data/stellar_benchmark/editions/dev
uv run python -m benchmarks.stellar_variability issue --edition data/stellar_benchmark/editions/dev --trial data/stellar_benchmark/trials/practice.sqlite3
uv run python -m benchmarks.stellar_variability reference --trial data/stellar_benchmark/trials/practice.sqlite3
uv run python -m benchmarks.stellar_variability score --trial data/stellar_benchmark/trials/practice.sqlite3 --key data/stellar_benchmark/editions/dev/grader/key.json --output data/stellar_benchmark/trials/practice-score.json
```

开发题 v0.1.0 的规范化题包 SHA-256 为 `69ecc031e5e8f19214374e8e37430207a8c5467c4a74cba5fdf472e9ca8645fe`，指排序键、无空白的 UTF-8 JSON。网页发放同一题包。原始行、选择记录和被排除的原因可在重建后的 `grader/provenance.json` 定位。组织者端可用私有配方重建已经封存的另一道题。

```bash
uv run python -m benchmarks.stellar_variability.prepare blind --recipe data/stellar_benchmark/source/independent-recipe.json --output data/stellar_benchmark/editions/blind
```

## 让 agent 作答

为新试次运行上面的 `issue` 命令，然后由组织者在项目根目录启动专用 stdio MCP。下面的文件名应指向为本次答题新发放的试次。对模型开放这个服务的六个工具。进行盲测时，将模型的工作目录与组织者的 `data/` 分开，关闭外部检索和全库 MCP，记录模型版本、工具、预算和尝试次数。公开开发题允许研究者查看方法和原始数据。

```bash
uv run python -m benchmarks.stellar_variability.server --trial data/stellar_benchmark/trials/agent-001.sqlite3
```

可以直接给 agent 这段指令。

> 阅读本题及历史观测。以主目标为准，为所有待预测历元给出中位数和 80% 区间。比较两种物理解释，引用历史历元，写出所选补测波段在两种解释下的预期范围，以及各自的反证条件。登记后打开这一次补测，提交修订预测并说明还不能区分哪些原因。

| 工具 | 可见数据或动作 |
| --- | --- |
| `read_task` | 研究问题、单位、参考历元、已知的后续 V 测光、可选波段、当前答题阶段 |
| `read_history` | 按星、分页读取已释放的历史测量、误差和时间差 |
| `read_historical_spectrum` | 按历史历元 ID 读取已发布的 GM Aur 光谱像素 |
| `preregister` | 固定两种解释、历史证据、区分它们的一次补测，以及各历元的 p10、p50、p90 |
| `open_followup` | 读取已选的那一次测量及其时间差，重复读取返回同一值 |
| `submit_final` | 固定最终预测、解释和限制 |

答题程序也可以通过标准输入输出收发 JSON。第一轮输入含 `phase="register"` 和 `task`，输出与 `preregister` 的 `plan` 同形。第二轮输入含 `phase="update"`、`task`、已冻结的 `plan` 和 `observation`，输出与 `submit_final` 的 `submission` 同形。每轮启动独立进程，程序可把引用的证据和分析依据写入提交。仓库提供一个只含公开代码的参考镜像配方。已安装 Docker 时，可在新试次运行以下命令。组织者从镜像 ID 启动两个断网、无宿主机卷挂载的容器，私有目录和试次数据库都留在容器外。

```bash
docker build -t stellar-reference:0.1.0 benchmarks/stellar_variability
uv run python -m benchmarks.stellar_variability run-image --image stellar-reference:0.1.0 --trial data/stellar_benchmark/trials/agent-001.sqlite3
```

## 让 agent 自动调试

调试 agent 可以读开发成绩、解释误差、提出一个可执行的改动，再比较同一批观测上的前后表现。数据直接来自仓库已公开的题包。BP Tau、RU Lup 和 TW Hya 各自按时间分为历史、一次补测和后续观测。有足够数据时沿至少 30 天的季节间隔切分，否则使用最早的 60% 作为历史。三颗星分别有 4、11、9 个评分历元。GM Aur 的 8 个较晚历元留到策略冻结后单独检查。组织者持有的回溯盲题单独发放。

**在 Codex 中自主迭代。** 让具备本仓库访问权限的 agent 使用下面这段指令即可。独立的开发 MCP 可通过下方命令启动，跨客户端复用。已有的参试 MCP 负责正式作答。

> 用恒星变光公开开发题自动调试答题策略，最多试 5 个候选。从参考方法开始，读每颗星的误差和区间覆盖率，自主提出改动，先记录理由再试。根据反馈继续，到预算或没有值得测试的改动时冻结最优版本。最后只在公开的 GM Aur 题上比较原策略和冻结策略，报告所有候选，包括失败的尝试。可用开发 MCP，也可用 tune 命令的 start、status、propose、freeze。

```bash
uv run python -m benchmarks.stellar_variability.tune_mcp --session data/stellar_benchmark/tuning/my-agent --max-proposals 5
```

开发 MCP 的 `read_development_status` 返回当前版本、逐星指标和每颗星误差最大的历元。`try_development_strategy` 接受候选策略、修改理由和所依据的轮次，实际运行每颗星的两阶段答题协议。`freeze_development_strategy` 导出完整的 `report.json` 和可执行的 `frozen.json`。每个新候选占用一次预算，重复提交同一候选可取回原成绩。相同会话目录可在中断后继续。

内置策略可以调整光学线性预测与同星中位数的混合权重、区间宽度、补测修正的幅度和衰减天数。每颗星上，将最终 MAE 和 80% 区间评分分别除以该星历史中位数基线的对应指标，然后对两项、三颗星等权取平均。这个开发分数越低越好，持平时保留原策略。各星实测误差、覆盖率及被拒绝的改动也保存在报告中。

如需修改自有答题程序，可提交本地固定 ID 的 `image` 候选，使用前文的两阶段 JSON 协议。支持提示词的答题程序可在两阶段读取 `system_prompt` 作为实际系统指令。镜像 ID、完整提示词和成绩一起保存，可以在同一个程序上比较不同提示词。内置数值策略和开发 MCP 只需项目现有的 Python 环境。

**离线复跑。** 以下命令让规则程序根据逐星反馈自动提出候选，直接运行到冻结，适合在没有本地语言模型时复现实验。上面的 MCP 允许你当前的语言模型自己决定下一轮改什么。

```bash
uv run python -m benchmarks.stellar_variability.tune --session data/stellar_benchmark/tuning/my-offline-run auto --max-proposals 5
```

完成上面的开发题重建后，可用新试次检验冻结策略。这里的 `my-agent` 为实际调试会话目录。

```bash
uv run python -m benchmarks.stellar_variability issue --edition data/stellar_benchmark/editions/dev --trial data/stellar_benchmark/tuning/my-agent/gm-aur.sqlite3
uv run python -m benchmarks.stellar_variability run-frozen --trial data/stellar_benchmark/tuning/my-agent/gm-aur.sqlite3 --strategy data/stellar_benchmark/tuning/my-agent/frozen.json
uv run python -m benchmarks.stellar_variability score --trial data/stellar_benchmark/tuning/my-agent/gm-aur.sqlite3 --key data/stellar_benchmark/editions/dev/grader/key.json --output data/stellar_benchmark/tuning/my-agent/gm-aur-score.json
```

一次实跑中，Codex 依次尝试了补测修正随时间衰减、加宽区间、混合同星中位数、取消补测修正、提高补测修正幅度。五个候选中，第一项使三颗星的开发分数从 0.7259 降到 0.7237，其余四项均被拒绝。冻结第一项后，GM Aur 上的 MAE 从参考程序的 0.254 升到 0.296，单位为 10⁻¹⁴ erg s⁻¹ cm⁻² Å⁻¹。开发集上这次小幅改善没有迁移到 GM Aur。这里运行的答题者是数值程序，Codex 担任提出修改的调试者。

## 怎样判断表现

两个基线只读取主目标的历史观测。一个预测历史紫外中位数，另一个用最小二乘拟合紫外观测对 V 测光的直线。各自的区间半宽取逐历元留一绝对残差排序后的第 min(n, ⌈0.8(n+1)⌉) 个值。参考程序先提交线性基线，再用所选蓝波段在给定 V 时的残差修正后续预测。修正量为历史紫外残差对该波段残差的回归斜率乘以补测残差，再乘预设的 0.5。这是一条可复跑的持续性假设。

评分报告给出平均绝对误差（MAE）、带符号偏差、80% 区间覆盖率、平均宽度和区间评分。单次区间评分等于上限减下限，再加实测值到区间的距离乘 10，越小越好。相对基线的点预测技巧分为 1 − MAE / 基线 MAE，正值表示优于对应基线。分别保存登记前后两组预测与实测的逐历元对照，正的误差降幅表示补测后预测改善。一次试次没有看到未选波段，不能据此判定所选波段最优。

| 开发题实跑，8 个 GM Aur 留出历元 | MAE | 落入 80% 区间 | 平均区间评分 |
| --- | ---: | ---: | ---: |
| 同星历史中位数 | 0.253 | 8/8 | 2.794 |
| V 波段线性预测，也是示例程序的初次预测 | 0.308 | 8/8 | 1.969 |
| 示例程序使用一次 u′ 补测后 | 0.254 | 8/8 | 1.969 |

MAE 和区间评分均用上述通量密度单位。一次补测改善了示例程序的点预测，仍略逊于中位数基线。8 个相邻历元全部落入区间，样本量不足以确认长期覆盖率。两道题的目标、单位和样本量不同，应分题报告。

**创新性的证据需要单独审阅。** 运行 `review --trial … --output …` 可生成隐去参试系统身份、不含留出成绩的审阅包。建议事先固定比较文献和时间截止点，请两名天文学研究者独立检查物理机制是否有区别，补测能否在误差范围内区分预测，提出的解释相对既有文献增加了什么，以及看到补测后是否作了有依据的修订。记录具体文献、理由和分歧。自动评分能检验预测和这些预期在观测上的表现，科学优先权还需独立文献核对和后续观测。当前已实际运行两道题的确定性基线和参考程序，模型试答与专家复核均待开展。
