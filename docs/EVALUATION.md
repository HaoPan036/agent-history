# Agent 历史阅读库的开源组合实测

2026-12-18 · macOS Apple Silicon · 立项前的本地合成样例测试

本页保留立项前的选型证据，测试使用过的隔离环境已清理。当前仓库的实现与测试见 [README](../README.md)，后续开发顺序见[产品方案](PLAN.md)。

## Alpha.3 的首次保存

2026-12-21 查看上游文档和仓库信息。以下日期为 GitHub 最近推送日期（UTC）。本轮只借鉴交互设计，没有安装或运行这些工具。

| 项目 | 许可证与维护 | 取舍 |
| --- | --- | --- |
| [claudexer](https://github.com/matplo/claudexer#readme) | MIT，2026-09-13 | 可浏览和导出 Codex、Claude Code 会话。借鉴纯终端的编号选择，不引入 Textual 界面。 |
| [ccsession](https://github.com/sorafujitani/ccsession#readme) | MIT，2026-10-20 | 可按工作目录筛选并借助 fzf 续聊。借鉴目录筛选，不需要额外安装 fzf 或启动客户端。 |

会话选对后还需核对最后一轮、助手的文件链接和实际文件。用项目已有的只读解析、目录遍历及交付库实现，选中后再次验证，保持 Python 标准库即可使用。

## Alpha.2 的复用与取舍

2026-12-21 复查三款工具，均采用 MIT 许可证。以下为上游 GitHub 最近推送日期（UTC），功能取舍结合[同一批合成数据对照](COMPARISON.md)。

| 仓库 | 最近推送 | 本次选择 |
| --- | --- | --- |
| [sessionwiki 0.35.1](https://github.com/youdie006/sessionwiki/releases/tag/v0.35.1) | 12 月 18 日 | 继续调用独立 CLI 复核逐文件搜索。跨目录短 ID 会变化，交付归属仍按原生会话和轮次核对。 |
| [Chatdex 0.2.0](https://github.com/cygmris/chatdex/releases/tag/v0.2.0) | 11 月 1 日 | 借鉴备份覆盖检查，分别显示入库与跳过清单。接入服务和备份仓库仍需自己核验每次交付。 |
| [LinnkLabs/AgentHistory](https://github.com/LinnkLabs/AgentHistory/tree/79b940b387bef946fac19df0eca311b46a185644) | 11 月 25 日 | 适合看板和消息浏览。合成用例的事件提问与中文片段仍有漏检，暂不引入额外运行环境。 |

沿用 SQLite 的 [FTS5 合并](https://sqlite.org/fts5.html#the_optimize_command)和[自动回收](https://sqlite.org/pragma.html#pragma_auto_vacuum)。每次追加都合并全库会增加其他会话带来的开销。保留旧轮次的全文索引片段，只写新轮，按会话去重后逐字核对。改写旧文本或删除旧会话时才执行合并。合成回归对比 [20 次追加与重建](../tests/test_growth.py)，同时核对前后轮次和独有原话。

## 立项时的建议

后续已用同一批合成输入复测 Chatdex、sessionwiki、AgentHistory，并用 restic 比较两次保存与覆盖后才保存的恢复差异。详见[三方对照与复用建议](COMPARISON.md)，这批结果单独计数。

**建议先复用检索、文件复制和分段解析。自研集中在把原话与对应版本的交付物连起来，以及管理每周这一轮有没有真正完成。** 若目标只是用中文找回历史对话，优先试用 sessionwiki，暂时可以省去独立开发。

## 最重要的反例

第一次交付的文件名是“课件演示.pptx”，幻灯片中写有“海风实验第1版”。第二次在相同路径写入第2版。分别试了两种时机。

- 分两次保存后，把原目录和原索引隔离，在新目录里恢复。两份包都能通过各自的成果索引找到 PPT，读取幻灯片确实为第1版和第2版。
- 先覆盖再导出第一轮对话。Session Preserve 自动识别了回复中的链接，将第2版收进第一轮的成果目录，导出状态仍为 COMPLETE。两轮均引用同一路径时，另一份导出将文件归属标为未确定。文件后移走再导出，仍能得到标为 COMPLETE 的对话包，但里面没有 PPT。

**严格每周处理一次，能保留的是运行时仍存在的版本。** 建议今后的正式交付直接命名为“课件演示-v1.pptx”“课件演示-v2.pptx”，每轮回复指向自己的文件。版本命名减少覆盖风险，无法单独证明历史内容。只有保存过的副本或可追溯的版本记录，才可用来确认当时版本。无法证明时应显示“仅找到当前文件”。不额外启动实时监控。

## 14 个场景的判断依据

下列是单项验收计数。各项工作量不同，部分复用项也需要开发。实机接入前还缺真实历史格式抽样和云端恢复验证。

| 场景 | 状态 | 观察 |
|---|---|---|
| Codex 和 Claude Code 中文检索 | 本地通过 | sessionwiki 能在模拟双源中查到中文短语，包含两字词和句中片段。 |
| 压缩归档检索 | 本地通过 | 直接搜到 archived_sessions 中的 .jsonl.zst，也能找到由普通记录转为压缩归档后的内容。 |
| 续聊与重复执行 | 本地通过 | 主记录由 4 条消息增至 6 条，重复同步仍是 6 条。 |
| 生成可读包 | 本地通过 | Session Preserve 对带完整轮次事件的 Codex 样例生成 Markdown 和 PPT 成果目录。Claude 样例保留问答，覆盖状态为 NON_COMPLETE。 |
| 识别包内文件缺失或被替换 | 本地通过 | 独立移走、替换已收录的 PPT 后，校验两次均失败。只检查已经进入清单的文件。 |
| 模拟换机离线阅读 | 本地通过 | 禁网，屏蔽原工作区，复制原始会话和导出包到空目录。未复制原搜索索引，重新索引后可搜到中文问答，并分别读取两版已保存的幻灯片内容。 |
| 单向复制及旧版找回 | 本地通过 | rclone 本地到本地测试。源端删除不传播，启用独立版本目录后能取回旧内容。默认策略会漏掉同名、同尺寸、修改时间也相同的变更。 |
| 跨目录稳定定位 | 需要适配 | 同一会话移到归档目录、再压缩，sessionwiki 的短 ID 两次变化，旧短 ID 失效。可利用原生 ID 另存关联，保留同一会话的多个历史段。 |
| 子任务及历史分段 | 需要适配 | sessionwiki 能识别子任务，样例只显示子段。codex-trajectory 能在完整分页元数据下继承第一轮，正确排除切分点之后的父对话。缺少分页标记的样例出现静默漏读。 |
| 不同格式的正文完整性 | 需要适配 | 同时含事件和消息的简化样例，sessionwiki 展示了重复回复，Session Preserve 漏掉提问，标出格式异常。直接指定压缩源也能得到校验通过但不含目标正文的包，先解压同一份完整格式的样例后导出正常。 |
| 附件范围与安全 | 需要适配 | 模拟回复中有两条项目外链接。Session Preserve 拒收符号链接，却自动收进工作区外的普通文件。导出器需要限制可见目录，链接本身不代表同意收录。 |
| Google Drive 增量与云端确认 | 需要实云验证 | 本地目标失败后重跑可补传。未验证真实断网、同名冲突、账户权限、服务器落盘或云端版本恢复。 |
| 原话与交付版本的长期关联 | 需要自研 | 搜索命中后原始链接仍指向旧目录。需要从具体轮次定位保存的副本，区分已保存版本、当前文件、缺失和多个候选。 |
| 每周维护和异常恢复 | 需要自研 | 可复用系统排程。仍须记录待处理清单、断点、远端确认、失败重跑、文件增长和轮换抽查结果。 |

前七项是组件级或本地组合测试。其中离线换机使用普通本地复制，rclone 传输另做了独立测试。没有把一次局部成功当作端到端备份已经成立。未登录原客户端、未连接私人云盘，未测试真实原生会话恢复、Gemini、Cursor 或大规模性能。

## 双源只读解析的选型与验证

2026-12-18 开发前复查了以下公开源码。维护日期取自 GitHub 仓库最近推送的 UTC 日期，代码链接固定到本轮核对的提交。

| 依据 | 许可证与维护日期 | 本轮取舍 |
| --- | --- | --- |
| OpenAI Codex 的 [JSONL 记录](https://github.com/openai/codex/blob/a67574a9447e0b3aef3b2e3d4e476c3727f64faf/codex-rs/history/src/rollout_payload.rs#L48-L94)、[轮次事件](https://github.com/openai/codex/blob/a67574a9447e0b3aef3b2e3d4e476c3727f64faf/codex-rs/protocol/src/protocol.rs#L1593-L1616)与[消息块](https://github.com/openai/codex/blob/a67574a9447e0b3aef3b2e3d4e476c3727f64faf/codex-rs/protocol/src/items.rs#L229-L245) | Apache-2.0 · 12-18 | 按原生字段构造输入，沿用轮次标识和阶段。直接引入 Rust 客户端会增加构建依赖。 |
| [Claude Agent SDK Python](https://github.com/anthropics/claude-agent-sdk-python/blob/1988d83c66b805b6cb46e9745731fe487549d2a5/src/claude_agent_sdk/_internal/sessions.py#L1279-L1338)及[同一消息分块](https://github.com/anthropics/claude-agent-sdk-python/blob/1988d83c66b805b6cb46e9745731fe487549d2a5/src/claude_agent_sdk/_internal/sessions.py#L1122-L1136) | MIT · 12-17 | 借鉴消息可见性和按消息 ID 合并文本。SDK 的会话入口会查找本机目录，本轮只接收调用方提供的记录。压缩摘要不当作用户原话。 |
| sessionwiki 的 [Codex](https://github.com/youdie006/sessionwiki/blob/543f4d245a8fce225c6b78378f669f17d7b38548/src/adapters/codex.rs#L305-L325) 和 [Claude Code](https://github.com/youdie006/sessionwiki/blob/543f4d245a8fce225c6b78378f669f17d7b38548/src/adapters/claude_code.rs#L143-L229) 适配器 | MIT · 12-18 | 借鉴双写提问配对和文本块过滤。检索可复用其 CLI，问答层还需区分进度、最终回复及缺题。 |
| [codex-trajectory 消息投影](https://github.com/icesixgod/codex-trajectory/blob/0deeec042a6da3b9e1aacdc8d9016851625db579/plugins/codex-trajectory/scripts/codex_trajectory/projection.py#L1866-L1885) | MIT · 11-19 | 借鉴按角色选取消息来源。当前不依赖其分页、压缩及工具分析模块，分段阶段再评估复用。 |

本轮用 Python 标准库实现。两份[合成输入和独立期望](../examples/)逐字段比对通过。额外将 Codex 样例的提问和回复各改成五种组合（缺失、仅一种表示、两种表示的不同顺序），并分别保留和去掉完成事件。50 种组合都符合预期。该项为临时验证，长期回归用例见 [test_sessions.py](../tests/test_sessions.py)。尚未测量真实会话覆盖率。

## 交付版本保存与恢复

2026-12-18 开发前复查公开仓库，日期为 GitHub 最近推送的 UTC 日期。已有组件能帮助保存字节，交付时还需明确哪轮回复对应哪个文件。

| 实现 | 许可证与维护日期 | 取舍 |
| --- | --- | --- |
| [bagit-python](https://github.com/LibraryOfCongress/bagit-python) | CC0 · 06-18 | 借鉴相对路径清单和文件摘要校验。小型演示用标准库即可，暂不引入完整 BagIt 目录规范和依赖。 |
| [Session Preserve](https://github.com/davidqyc/session-preserve) | Apache-2.0 · 10-06 | 保留作为阅读包候选。前述覆盖反例说明事后导出无法单独确认归属。 |
| [restic](https://github.com/restic/restic) | BSD-2-Clause · 12-08 | 可在备份阶段按快照保留文件。需单独管理仓库与口令，并记录快照和交付轮次的对应关系。 |
| [Entire CLI](https://github.com/entireio/cli) | MIT · 12-18 | 以 Git 工作流记录会话与变更，接入需要仓库与钩子。课件等交付可独立于 Git，暂不引入。 |

本轮复用本项目的双源解析与版本判定，在交付时登记明确选择的文件。用[三方实测](COMPARISON.md)第 3 个合成会话复测，保存两次后移除原目录，可分别找回白帆和蓝帆。覆盖后才保存时，第一轮仍可查到，但无可恢复副本。运行方式见 [README](../README.md)。

## sessionwiki 接入验证

2026-12-18 再次核对 [sessionwiki 0.35.1](https://github.com/youdie006/sessionwiki/releases/tag/v0.35.1)（MIT，12 月 18 日有推送）和 [Chatdex](https://github.com/cygmris/chatdex)（MIT，11 月 1 日有推送）。结合[同数据对照](COMPARISON.md)，直接调用 sessionwiki 的本地命令行。它覆盖了合成样本中的事件提问和中文短句，能按来源同步，使用 JSON 返回候选会话，无需启动本地服务。问答归并与交付确认沿用项目代码。

接入时实测随意命名的 JSONL 可被索引，但 `native_id` 可能为空。程序先读原生会话 ID，再按客户端命名格式放入临时目录。分别执行限定来源的 `sync`，核对 `list --json --no-sync` 的会话集合，再用 `search --json --no-sync --role user,assistant` 查询。候选只用来定位会话，工具输出里的路径和摘录不作为文件依据。

使用 Apple Silicon 官方二进制，核对压缩包摘要后禁网运行。迁移 5 个合成会话并重建索引，短 ID 全部改变，原生 ID 保持一致。通过原话恢复的两版海报和两份课件逐字节符合预期。对照组覆盖后才保存，初版返回 `missing / not_captured`。另以 23 份合成输入核对默认结果数限制和双源同 ID，22 条匹配全部找回。复现入口见 [README](../README.md)。

额外复现了跨块漏检。同一句两行回答在 Codex 中是一条消息，在 Claude Code 中分为两块。把两行一起交给 sessionwiki 只命中 Codex。改为按最长一行找候选，再对合并后的原文校验两行，两个来源都能找到。直接恢复还会独立核对所有输入的匹配轮数，避免因候选不全而自动选错版本。

## 目录索引与 Alpha 打包

2026-12-18 复查 [sessionwiki](https://github.com/youdie006/sessionwiki) 和 [Chatdex](https://github.com/cygmris/chatdex) 的增量方案，两者均为 MIT，最近推送分别为 12 月 18 日和 11 月 1 日（UTC）。sessionwiki 可保留已经被客户端清理的会话，Chatdex 可提供本地服务。本项目的目录检索需精确反映上次成功同步的指定范围，移出目录后不继续显示，且无需额外服务。逐文件验证仍可选用 sessionwiki。

目录索引直接使用 [SQLite FTS5 的 trigram 分词器](https://sqlite.org/fts5.html#the_trigram_tokenizer) 和[事务](https://www.sqlite.org/lang_transaction.html)。三字及以上用全文结果筛选候选，再按原话确认。较短检索和恢复时的全量唯一性检查使用字面匹配。索引只存归并后的问答与元数据，不复制完整的历史日志。变更按文件解析，同一会话的新内容在一次事务中替换旧内容，重建用新文件整体替换。

在 5 个合成会话上，首次、追加、重复、重建分别解析 5、1、0、5 份文件。两版海报的交付 ID 和查询结果在重建前后一致。与真实 sessionwiki 的 11 组查询对照见[集成测试](../tests/live_sessionwiki.py)。本次未验证真实大库的性能。

打包参考 [repro-zipfile](https://github.com/drivendataorg/repro-zipfile) 的固定元数据做法，使用标准库按显式文件清单写 ZIP，无新增打包依赖。许可证采用 [OSI 的 MIT 模板](https://opensource.org/license/mit)。

## 组件取舍

首项开发前复查了 [Session Preserve 仓库](https://github.com/davidqyc/session-preserve)及其 [0.2.0 发布信息](https://pypi.org/project/session-preserve/0.2.0/)。该版于 2026-09-30 发布，仓库在 2026-10-06 仍有推送。它能按清单校验导出包，接入时还需隔离可读目录。结合上面的覆盖反例，本阶段借鉴其分开记录来源与完整性的做法，用 Python 标准库独立判定轮次与副本的关系。

| 项目与版本 | 决策 | 接入代价 |
|---|---|---|
| [sessionwiki v0.35.1](https://github.com/youdie006/sessionwiki/releases/tag/v0.35.1) · MIT | 第一选择，检索、阅读、子任务识别、显示结果转 JSON | 官方 macOS 发行版已实测。直接使用本地命令行，搜索只认其短 ID 会断链。索引含私人内容，放本地，可重建。 |
| [Session Preserve 0.2.0](https://pypi.org/project/session-preserve/0.2.0/) · Apache-2.0 | 可选的阅读包、成果副本和清单校验 | 需要隔离输入、解析覆盖检查和输出版本管理。相同包重复写入会被阻止。文件清单不能证明源对话完整或附件版本正确。 |
| [codex-trajectory](https://github.com/icesixgod/codex-trajectory/blob/0deeec042a6da3b9e1aacdc8d9016851625db579/plugins/codex-trajectory/scripts/codex_trajectory/sessions.py#L923) · MIT | 复用分段读取和边界检查 | 固定提交 0deeec04，直接测试读取及投影函数，Python 3.11 需 zstandard。元数据不足时另报待核对，不猜接续范围。 |
| [rclone v1.76.1](https://github.com/rclone/rclone/releases/tag/v1.76.1) · MIT | 可选的无人值守备份端 | 采用 [copy](https://rclone.org/commands/rclone_copy/) 单向复制，按批次保留旧版本。接入云端需单独配置目标与凭据，首轮可以先沿用现有 Drive 串流目录，单独确认远端状态。 |
| [hstry v0.5.27](https://github.com/byteowlz/hstry/releases/tag/v0.5.27) · MIT | 暂不增设第二套全文库 | 只测试了官方适配器。双源普通记录、追加和中文 Markdown 可用，只有压缩记录时未发现数据。模拟其分词器的中文子串未命中，精确匹配可命中。完整 CLI 未跑通。 |
| [agent-archive](https://github.com/wangjohn/agent-archive/blob/d9b45ca92cfee14ac191d7ef7be43b7da2575107/internal/agents/codex/related_source.go#L508) · MIT | 参考分段算法 | 源码核对。存储侧重点在 S3 或 R2，当前云盘场景接入成本较高。 |
| [claude-sessions-sync](https://github.com/ashiqfardus/claude-sessions-sync/blob/34aeab697fafefaca99291bcd9d065ee42c8d0b3/internal/work/detect.go#L45) · MIT | 借鉴 Claude 写入路径识别 | 源码核对。受[收集范围与文件限制](https://github.com/ashiqfardus/claude-sessions-sync/blob/34aeab697fafefaca99291bcd9d065ee42c8d0b3/internal/work/collect.go#L15)影响，不能直接覆盖跨工具课件场景。 |
