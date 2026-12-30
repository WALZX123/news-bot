# 运维与恢复

## 日常检查

模型请求超时或 HTTP 失败时保留预留量，调用层不立即重发。成功响应即使缺少候选、正文为空或生成的 JSON 无法解析，只要输入和输出用量完整有效，仍按返回值结算。遇到 invalid_model_response、invalid_json 或 incomplete_model_output 时先核对记录，勿根据失败状态认定未计费。

状态字段 stop_reason 在持锁时为空。停止后 requested 表示收到停止请求，signal 表示调度器检测到退出信号，error 表示调度循环异常退出。若锁已释放而旧记录仍为 running 或 waiting，显示 unconfirmed。不能据此判定崩溃或重启。

先运行 `./automation.ps1 -Action Status`。运行锁空闲时返回 stopped，历史文件里的 waiting 不能证明调度器在线。持锁运行或等待时，心跳缺失、无法解析或超前超过 45 秒会返回 invalid_clock，落后超过 45 秒返回 stalled。先核对系统时间、运行锁和启动日志，避免重复启动。

运行历史最多保留最近 50 条记录。状态接口会跳过日期、消息类型或阶段列表结构损坏的记录。历史缺失时先保留本地状态文件排查，不据此重发。robots_denied 表示来源禁止访问，保留限制。model_budget 表示预算约束，先查用量。

`python -B main.py --check-db` 只读检查表结构、迁移状态、计数和未知送达批次。`succeeded` 表示本次实际完成；`partial`、`failed`、`waiting` 和 `busy` 分别说明部分失败、失败、等待窗口和已有任务占用。空源或没有新新闻不阻止独立报告检查。

AI 调用的模型、提示版本、用量和输出预算随分析保存。可通过 `ai` 配置控制 Token、调用数和总时限。评分不完整时保留待处理记录。

## 隔离验证重复投递

从仓库根目录运行 `python -B tools/integration_mysql.py "C:/Program Files/MySQL/MySQL Server 8.0/bin/mysqld.exe"`，按本机安装位置替换路径。不要使用 -O 或 PYTHONOPTIMIZE，关闭断言会使检查失效，入口会拒绝运行。

脚本启动临时 MySQL 和本地 RSS 服务。正常回执和读超时分别使用独立库，每个场景按两个镜像地址采集同一条新闻。模型与钉钉 HTTP 请求由测试替身处理。每个场景应只有一次入库、一次模型请求、一次消息提交。超时场景应先记录 unknown，再模拟人工确认。日志中的 DingTalk delivery unknown (transport) 是该场景的预期输出，最终应看到两行 RSS replay 通过并正常退出。

## 送达未知

外部发送和本地数据库无法组成一个原子事务。“远端收到但客户端超时”需要人工核对。先用 `--check-db` 找到未知批次，核对钉钉群里的实际消息、时间、标题和批次新闻 ID。

只有已经拿到可靠结果时才执行以下其中一个命令。占位符须换成真实批次 ID；note 填回执编号或核验记录，不填任何密钥。

```powershell
python -B main.py --resolve-batch BATCH_ID --delivery-outcome confirmed-sent --receipt-note '平台回执编号及核验记录'
python -B main.py --resolve-batch BATCH_ID --delivery-outcome confirmed-not-sent --receipt-note '已确认未送达的依据'
```

前者补记成功回执和该批次的实际新闻状态；后者允许后续正常流水线复用分析重试。这两个命令自身均不发送消息，也拒绝重复/冲突处理已经结案的批次。证据仍不清楚时继续保留 unknown。

## 备份与恢复演练

暂停写入后，备份到私密路径，选择全新文件名；程序拒绝覆盖既有备份：

```powershell
python -B tools/database_snapshot.py --backup backups/news-before-upgrade.json
```

备份包括建表定义和数据，不含连接密码。配置文件需单独保存在私密备份中。MySQL 8/InnoDB 一致性快照覆盖同一事务的数据；迁移等 DDL 期间不要同时备份。

恢复只允许**全新且不同于当前配置的库名**，不会 DROP 或覆盖现有库：

```powershell
python -B tools/database_snapshot.py --restore backups/news-before-upgrade.json --new-database news_bot_restore_check
```

只恢复自己生成并保管的可信备份，工具不是上传文件执行接口。先在新库核对表数、行数、关键状态、批次/回执和时间语义，再决定切换配置。升级前旧版快照仍需按旧时区初始化。恢复失败时保留目标库用于核验，不会自动删除用户库。

恢复验收时可再导出新库，按表比对列名和全部行（保留重复行，忽略记录顺序）。MySQL 快照不包含 runtime 下的 editorial、model-usage、rss-access、source-health 以及 workbench/runtime 下的 drafts 等 SQLite 文件。对每个现存库使用 SQLite 在线备份接口复制到私密目录，对副本运行 PRAGMA quick_check，保存 SHA-256。各文件分别取快照，不保证跨库同一时刻；需要一致切换时应暂停所有写入。

## 配置保存失败

保存先做完整校验，持有排他 `.lock`，写入独立字节备份，最后原子替换；编辑器摘要冲突要求重载。进程在保存过程中崩溃可能留下 `.lock`。先确认没有保存任务或其他编辑进程，备份当前文件后再移走这个**确切锁文件**，不能递归清理目录。不要为了恢复而删 `.bak`。

## 升级和灰度

1. 停止旧调度器和 Web。旧版没有新锁，不能让它与迁移同时运行。
2. 备份代码、配置、数据库，并核对原时区。初始化会保留旧记录和重复旧报告，用独立周期 ledger 管理新报告唯一性。
3. 在独立库运行迁移和故障回归；在原路径运行只读 `--check-db`。
4. 先仅启用 `--fetch-only`，检查源健康、入库和积压，不产生模型/推送副作用。
5. 确认模型费用和目标测试群后再运行一轮完整流程，核对群消息、成功历史与数据库 ID 一致，再恢复定时运行。

本次本地修复没有自动调用付费模型、向钉钉发送或启动长期调度器。真实模型稿件事实抽查、浏览器视觉验收与平台消息容量仍需对应运行证据。

## 回滚

先停止新进程，再从升级前文件备份恢复代码和配置。新表和附加列可以暂时保留，不必破坏性删除。不要把旧数据库快照直接覆盖在已发生新发送的库上，否则新回执丢失会导致再次发送。

故障期间优先暂停发送、保留批次/尝试记录并做只读核验。需要恢复数据时先恢复到新库，核对新旧成功回执后再切换。回滚不撤销已经发到外部群里的消息。

## 调度中止和模型异常

通过调度状态接口核对 active、state 与 stop_reason。未持锁时旧 waiting 不表示仍在运行。last_heartbeat_at 仅供核对系统睡眠、关机或退出日志，不能单独证明退出原因。先核对未决投递，勿重复外发。

选稿失败按 docs/ARCHITECTURE.md 的 scoring 系列错误检查返回结构。摘要支持模型选择本篇完整短字段，由程序取回原文。不得放宽引用校验或绕过预算。仅采集出现多个异常时，按环节分别核对。

## Windows 启动程序

项目根目录运行 `.venv\Scripts\python.exe -B tools\build_desktop.py`。构建器使用 Windows .NET Framework 4 的 csc.exe，不联网，核对前端导航和 PowerShell 白名单后生成未签名的本机 GUI 程序。源码仓库忽略程序文件。更新导航或启动器源码后重新构建。只更新网页时启动脚本会检查前端版本。

默认打开首页，传导航 ID 可直达页面，`--menu` 打开选择器，`--stop` 停止工作台。保留现有 Chrome、Python、Node 和 MySQL。移除入口前先关闭选择器，再删除根目录生成的 EXE 和自行创建的快捷方式即可。CMD、正式数据与配置均保留。

调度历史 unconfirmed 表示结果未知，不能推断投递失败。先核对新闻库和发送回执，不凭历史提示手动重发。旧版本缺少开始标记的历史无法追补。
