# 模块职责与排障入口

先确定出错的操作、记录编号和时间，再查下面的模块。复现使用隔离数据。不要把配置、密钥、正文或完整请求写入日志或工单。

## 原始目标与运行验收

以首个公开版本 `b271c89` 的 README 为基准。后续迭代优先维护下列工作流，研究、引用和多格式导出保持兼容。工作台或外部模型不可用时，仍应可以单独采集。

| 原始目标 | 实现位置 | 已验证范围 | 正式运行还要确认 |
|---|---|---|---|
| 本机 RSS 采集与入库 | fetcher、rss_policy、news_store | 回环 RSS、重复入库与访问限制 | 逐源核对可访问性与时效 |
| 自动选稿和预览 | selection、pipeline.preview_digest | 排序、预算、增量、超长稿及重试 | 真实样本的选稿质量 |
| AI 摘要与简报 | editorial、analyzer、model_api、usage | 模拟响应、用量、异常及恢复 | 模型授权、账单和内容抽查 |
| 人工预览与钉钉发送 | editorial、delivery_store、sender | 预览一致性、双轮防重、未知回执 | 接收端确认消息和链接 |
| 周期报告、单周期重跑 | reports、report_store | 日历、任务认领、失败重跑与补跑 | 首个真实周期的材料及结果 |
| 定时执行 | automation、automation.ps1 | 锁、心跳、停止、切换、故障恢复 | 观察连续调度与时间窗 |

### 架构取舍

继续维护模块化单体。命令行与工作台共用 Python 业务模块。MySQL 持久化新闻、批次和报告，SQLite 保存本地辅助状态。React 工作台通过 Node 网关访问 FastAPI。旧版 Flask 入口保留兼容。没有引入新服务或额外存储。

`selection.py` 负责候选过滤、去重、排序、模型预算适配和排名快照。工作台预览与正式任务共用选稿规则，预览只操作内存快照。选稿阶段通过传入的存储接口标记不合格新闻，超出预算的稿件仍待处理。`pipeline.py` 负责时间窗、任务编排、批次认领、重试和投递。重试尽量沿用原始排名快照。

### 运行前检查顺序

1. 核对项目虚拟环境、Python 锁文件、Node 版本和前端锁文件。执行依赖检查、构建与隔离验收。
2. 通过正式用户环境核对配置读取、凭据可用性、数据库结构和未知批次。不要记录凭据或用离线检查推断服务端授权。
3. 按[运维与恢复](OPERATIONS.md)确认正式数据、配置及必要本地状态的私密备份与恢复条件。数据库恢复演练只覆盖已纳入快照的表。
4. 在允许的来源、费用和发送范围内验证采集、模型、预览及接收端，确认后观察至少两个调度周期。回执未知时先核对再处理。

## 业务归属

model_api 解析兼容响应，保留可用的用量并归一化结束原因。analyzer 在输出解码后结算，记录解码错误码。每个 Token 计数只接受小于 2 的 31 次方的非负整数，为 SQLite 汇总留出空间。缺失或异常的输入、输出计数不替换原预留。后续业务证据校验独立进行。

analyzer._evidence 逐条核对输入编号和原文链接。必填引用缺失链接时返回 invalid_evidence，可选观察和报告事件沿用各自的无效项处理规则。related 与 sender 复用 summary_validation 的摘录判断。自动简报摘要若复述来源标题，则优先使用有效摘录，材料不足时提示查看原文。

自动单篇摘要由 editorial._recent_pages 按创建时间和编号倒序取候选，每页 240 条，每轮最多 4 页。summary_validation 复用模型摘录的 850 字符输入范围整理空白。_uncached 排除已有结果及未到期的处理任务，达到 summary_limit 即停止取数。更早的记录可能不在扫描范围内。

src/automation.py 在调度循环退出时保存原因码，状态查询结合运行锁解释历史记录。工作台只显示返回的原因，不推断进程死因。

| 变更或故障 | 入口与责任 | 验收重点 |
|---|---|---|
| 调度、心跳 | `src/automation.py` 管理运行锁、任务状态与时间，`workbench/src/operations.tsx` 展示 | 运行锁、时间损坏、有效心跳保留 |
| 来源抓取 | `src/fetcher.py` 执行采集，`rss_policy.py` 及 `url_safety.py` 约束访问 | 站点权限、主机间隔、冷却和超时 |
| 分析与用量 | `src/analyzer.py` 组装分析，`model_api.py` 处理模型请求，`usage.py` 管理预算记录 | 模型异常、预算耗尽、缓存复用 |
| 投递 | `src/pipeline.py` 编排任务，`delivery_store.py` 保存处理状态，`sender.py` 解释回执 | 结果未知先核查，防重复发送 |
| 工作台 | `workbench/server.ts` 管同源网关与白名单，`backend/service.py` 管应用生命周期、授权、连接和路由组装 | 接口路径、授权、工作区、超时、释放 |
| 工作台页面 | `workbench/src/main.tsx` 组装页面，领域交互放到对应页面文件 | 路由、加载失败、重试、窄屏和键盘 |

## 本地存储异常

工作台未单独处理的 SQLite 异常返回 503。按请求操作区分 content.storage（正文）、usage.storage（模型用量）、reading.storage（阅读标记）、research.storage（选题）、draft.storage（草稿），其他操作使用 local.storage。代码标识受影响的操作，具体库表仍需核对。日志只记录错误码、请求方法、路由模板和异常类型。

## 本地引用边界

ParagraphReference.tsx 在 localStorage 中按工作区和新闻编号记录正文版本与非空行号。ArticleContent.tsx 仅在版本相同时从当前正文取段落。选题展开时 GET content 携带 expected 新闻版本，service.py 比对新闻快照，冲突时返回 409。选题不提供正文删除入口。

## 本地正文版本

src/fetcher.py 调用 article_content.feed_excerpt 读取显式摘录。有 content 却无 summary_detail.value 时忽略 feedparser 自动填入的 summary。纯文本和 Markdown 保留比较符，HTML 清洗后以空格分隔段落。长正文只走原有 local_body 分支。

ArticleContent.tsx 只在浏览器中筛选段落。src/article_content.py 按缓存键、正文类型、文本、截断状态及保存时间生成 SHA-256 版本。DELETE /news/{id}/content 的 JSON 必须携带 version，缺失或格式错误返回 422。SQLite 在 BEGIN IMMEDIATE 后重新比对版本，再写失效标记并删除。版本不匹配或不可用返回 409，不写标记。

## 事件与选题

1. `workbench/src/research.tsx` 负责选题编辑、筛选焦点、保存与导出。`researchData.tsx` 管理历史、用量、事件三个独立查询及失败重试，切换查询时隔离旧结果。
2. `workbench/backend/event_search.py` 按版本和关键词共享进行中的查询，最多 16 个不同任务，最多 2 个同时执行。取消一个等待者不会取消共享工作。变更新闻后调用 invalidate，退出时先 drain 再关库。标题分组规则属于 `src/related.py`。
3. `workbench/backend/research.py` 定义选题输入、核验新闻版本和逐字证据，按需从服务注入的新闻读取函数加载新增材料。旧证据使用已保存的服务器快照。导出格式交给 `research_export.py`。
4. `workbench/backend/research_store.py` 负责选题表、工作区隔离、快照解码与版本冲突。连接由调用方提供，存储层不处理 HTTP。沿用原表，初始化时幂等创建 research_history 工作区与更新时间、编号联合索引。

`TopicHistory.tsx` 管理历史筛选、防抖和翻页。GET /research 传 limit（1 至 50）返回 topics、next、skipped 和 invalid，后两项为本次扫描跳过的数量和前十个编号。游标按更新时间和编号倒序，继续查询时沿用相同条件。无 limit 时保留旧数组接口。关键词逐条匹配已解码字段，未命中可能扫描整个工作区。

## 新闻与报告存储

- `src/storage.py` 保留 Storage 调用入口、连接池、事务、初始化和核对锁。数据库连接及游标只在上下文内使用，领取任务、失败登记和最终提交仍由各自短事务负责。
- `src/delivery_store.py` 管理批次、投递尝试、重试、发送日志和人工回执。核对前通过注入的上下文取得流水线锁并检查数据库。待核对列表先限制批次数再关联稿件编号，不读取分析正文。
- `src/job_store.py` 管理旧版 Web 任务容量、心跳与终态。更新时加行锁，拒绝已结束、已过期或不存在的任务。与自动化调度器心跳分开排查。
- `src/news_store.py` 统一单篇与批量写入，按 URL 哈希去重。负责候选新闻、待处理数量与周期取样。新增新闻时指定的已通知状态只作用于新行，重复写入不覆盖旧状态。批量中任一写入失败回滚整批。
- `src/report_store.py` 负责周期台账、租约预检和正式领取、失败状态、报告与完成标记的原子写入。预检仅用于避免无效取样，不能代替报告锁和正式领取。
- `src/storage_values.py` 提供 UTC、数据库时间及 JSON 转换。四个存储模块通过注入的游标访问数据库，禁止彼此导入或反向依赖 Storage。
- `src/reports.py` 先检查周期是否已完成或仍在租期内。可处理周期调用 period_sample，共用一次 MySQL REPEATABLE READ 只读快照。先计数，不足十条直接返回，符合条件再按时间和编号取样。读取结束即释放连接，模型调用期间不占用该事务。

排查数量差异时先核对北京时间周期边界、发布时间缺失时的入库时间、无效材料及模型预算。检查重复生成时先核对周期状态与租约。隔离验证见 `tools/integration_mysql.py`，涵盖另一连接提交数据时的快照可见性。

## 新闻阅读摘要

`src/summary_validation.py` 构建输入、校验整组身份并逐条核验引文，不访问模型或数据库。`analyzer.py` 负责请求及共享任务预算，`usage.py` 预留日月额度。预留成功后才扣任务次数与预留量。`editorial.py` 负责领取、写入和失败冷却。`pipeline.py` 将失败编号及代码写入摘要阶段，`run-diagnostics.tsx` 展示，错误明细不保存模型原文。

## 定位规则

| 错误码 | 核查位置与处理 |
|---|---|
| scoring_count / scoring_index / scoring_value | src/analyzer.py 校验每批评分条数、编号唯一性和整数范围。只接受数组或仅含 scores 的对象，不填补缺失评分 |
| summary_quote_length | src/summary_validation.py 检查引文长度。full_field 仅从对应新闻取完整标题或摘录，仍执行长度、原文和重复检查 |
| server_backoff | 来源要求退避，等候服务端允许的下一次访问 |
| rss_cooldown | 所有来源都在冷却，未请求。src/diagnostics.py 统计冷却数量，两个页面读取结果 |
| summary_identity / summary_missing | 核对整组编号是否合法，或模型是否遗漏个别新闻 |
| summary_text / summary_evidence / summary_quote / summary_duplicate | 检查摘要格式、证据结构、逐字引用与去重 |
| summary_lease | 写入时处理权已变更，刷新后核对实际缓存 |
| budget_calls / budget_time / budget_input / budget_tokens | 本轮调用次数、总时限、输入字符或 Token 预留上限 |
| budget_daily / budget_monthly / budget_ledger | 日、月剩余额度或账本预留失败 |
| delivery.invalid_analysis | 检查批次快照、消息正文及发布方式，保留原始数据，不自动重试 |
| job.inactive / job.regression | 检查旧版 Web 任务是否已过期、结束或发生状态回退 |
| research.cursor | 游标无效，回第一页重新查询 |
| research.busy | 事件请求已达容量，先等待现有检索结束 |
| research.quote_mismatch / research.support_missing | 按新闻编号核对原句、待验证事实和核实状态 |
| research.article_changed | 按新闻编号重新选稿并核对版本 |
| research.conflict | 按选题编号检查多窗口覆盖，先导出未保存资料再刷新 |
| research.snapshot_invalid | 按选题编号核查工作台 drafts.sqlite3 中的快照。历史列表跳过损坏记录，单条导出和修改仍拒绝读取。保留原库，不自动删除或重写 |

## 防止职责回流

`python -B tools/check_project.py` 检查静态 Python 导入。核心层不能依赖 web 或 workbench，工作台后端业务文件不能反向导入 service，选题存储层不能导入 FastAPI 或选题路由。失败显示文件、行号和依赖名。动态导入、前端依赖和业务语义仍需评审。

按 [开发准则](../CODING_STANDARDS.md) 选择回归。审阅时核对模块职责、异常是否可定位、敏感信息是否外泄、跨库和并发边界、前端及入口文档是否同步。现存发布、报告和采集路由仍在 service.py，后续按业务改动逐步拆出。

## Windows 入口

tools/Desktop.cs 仅负责页面选择与调用固定的 workbench/start.ps1。tools/build_desktop.py 在构建时从前端读取页面并与 Page 白名单核对。GUI 默认使用 AppWindow 打开 Chrome 独立窗口，CMD 仍以原方式打开标签页。两者共用现有启动锁、版本检查和本机地址检查。启动程序不调用 automation.ps1，不驻留。

调度器在执行前写入 pending_started_at，完成后原子替换状态文件，同步移除标记并保留本轮结果，再读取下一周期配置。失去运行锁后，残留标记在历史中显示为 unconfirmed。重启继承这条记录，不据此重放任务。
