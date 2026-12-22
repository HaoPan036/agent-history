# 三款历史工具能否找回当时交付的文件？

2026-12-18 · macOS arm64 · 5 个合成会话 · 未接入真实历史或云端

**建议用 sessionwiki 找候选会话，回到原始记录确认轮次和引用。备份优先评估 restic，参考 Chatdex 的覆盖检查。** 暂缓自建全文引擎和通用看板。我们最需要补的是交付时的版本证据，以及换一台机器后能否凭这些证据找到原件。

本次只做工具选型实验。没有把第三方程序接成产品依赖。[输入生成脚本](../benchmarks/fixture.py)与[实测数据](../benchmarks/observations.json)已保留。

三款工具均为 MIT 许可证。2026-12-18 核对 GitHub 时，sessionwiki、Chatdex、AgentHistory 仓库最近推送日期分别为 12 月 18 日、11 月 1 日、11 月 25 日（UTC）。下文结果只对应表中所列版本。

## 为什么 5 个会话都有备份，第一版仍然丢了？

在同一个 Codex 会话里，第一轮交付 `work/海报.txt`，第二轮覆盖同一路径。两次内容分别为“白帆-7351”和“蓝帆-9428”，大小相同。对话只写交付轮次和文件链接，刻意不写文件正文。另有一个通过 `apply_patch` 写入的 `work/说明.txt`，用于区分文字引用和编辑记录。

用 [Chatdex 0.2.0](https://github.com/cygmris/chatdex/releases/tag/v0.2.0) 和 [restic 0.20.0](https://github.com/restic/restic/releases/tag/v0.20.0) 建两个独立本地备份仓库。两边都选中会话和工作目录。

| 备份时机 | 会话恢复 | 实际取回的海报 |
| --- | --- | --- |
| 两次交付后各存一份 | 移走原会话和海报后，Chatdex 显示 4 个仍在、1 个可从备份读回。读回的 6 个内容块与原会话一致 | 用 restic 指定两次快照分别取回白帆、蓝帆，两个文件的 SHA-256 均与对应原件相同 |
| 覆盖后才第一次备份 | Chatdex 显示 5/5 会话有备份，两条交付回复都在 | restic 只找到一个含海报的快照，只能取回蓝帆 |

Chatdex [按路径选取最新可用的会话快照](https://github.com/cygmris/chatdex/blob/1c7af4f9b3e979cb7a76da0a7f156831b45a131a/internal/backup/fetch.go#L34-L95)。会话的覆盖率不能用作交付版本的覆盖率。两份快照都在时，本次由测试人员根据已知保存顺序指定版本。三套工具的受测入口均未自动给出“第一轮 → 第一份海报”的可验证关联。

**给每周维护的建议**。沿用每周一轮的例行任务。对确实需要保留的正式交付，交付时使用独立文件名或明确执行一次保存，留下来源、原生会话和轮次 ID、原始引用、副本位置、内容摘要及保存依据。若只能等到周末，周中已覆盖且无历史副本的版本就记录为未知。事后补算摘要只能验证当前副本。

## 三款工具的同数据对照

以下为追加第二轮后的结果。检索一项只判断是否找到指定原文。sessionwiki 返回命中会话，Chatdex 统计内容块，AgentHistory 统计消息。三者的条数不能直接排名。

| 测试 | [sessionwiki 0.35.1](https://github.com/youdie006/sessionwiki/releases/tag/v0.35.1) | [Chatdex 0.2.0](https://github.com/cygmris/chatdex) | [AgentHistory 0.1.9](https://github.com/LinnkLabs/AgentHistory/tree/79b940b387bef946fac19df0eca311b46a185644) |
| --- | --- | --- | --- |
| 完整提问“为什么换成玻璃杯？” | 命中 | 命中 | 命中 |
| 提问片段“玻璃杯”、回答片段“水位” | 两项均命中 | 两项均命中 | 两项均未命中 |
| “绿色”能否找到用户原话 | 可以，限定用户角色也命中 | 可以，3 个命中块包含原话 | 只命中文件链接，限定用户角色为 0 |
| 只在 Codex 事件中出现的“单轨提问” | 提问、回复都在 | 只剩回复 | 只剩回复 |
| 事件与消息双写同一份最终回复 | 正文显示两次 | 显示一次 | 显示一次 |
| 只有“孤立答复”的会话 | 保留回复，标题提示无提问 | 保留，未见缺题标记 | 保留，未见缺题标记 |
| Claude Code 跨两条记录的最终答复 | 分开显示 | 分开显示 | 分开显示 |
| 两次交付都链接“海报.txt” | 命中同一个会话，可见两轮 | 命中两块，序号 3 和 5 | 命中两条，消息下标 1 和 3 |
| 通过工具写入“说明.txt” | `trace` 可反查编辑会话 | 全文命中两块，限定问答时为 0 | 文件名未命中 |
| 首轮 → 追加 → 隔离后重建的正文条目 | 16 → 18 → 18 | 16 → 18 → 18 | 15 → 17 → 17 |

三者重复索引都未新增重复条目。sessionwiki 的重复回答来自同一次解析。它的 `trace` 能找到工具记录的编辑，单纯回复里的海报链接则返回空。Chatdex 与 AgentHistory 的这版 Codex 解析器均跳过非 `response_item` 的外层记录，见 [Chatdex 源码](https://github.com/cygmris/chatdex/blob/1c7af4f9b3e979cb7a76da0a7f156831b45a131a/internal/parser/codex.go#L125-L150)及 [AgentHistory 源码](https://github.com/LinnkLabs/AgentHistory/blob/79b940b387bef946fac19df0eca311b46a185644/service/src/codex.mjs#L100)。AgentHistory 的[索引分词配置](https://github.com/LinnkLabs/AgentHistory/blob/79b940b387bef946fac19df0eca311b46a185644/service/src/store.mjs#L44-L45)也解释了为什么较长的连续中文能搜到，句中片段却可能漏掉。

**换目录实测**。每组把旧目录连同索引一起隔离，给新目录只放最终态的原始会话与工作文件。三个工具都能离线重建 5 个会话，重建前后的正文和 9 项公共查询结果各自一致，原来漏读的内容仍会漏读。sessionwiki 的 5 个短 ID 全部变化，原生 ID 保持一致。这是在同一台 Mac 上隔离目录重建，未测试另一台设备或原生客户端续聊。

## 哪些部分值得复用

| 任务 | 决定 | 依据与接入成本 |
| --- | --- | --- |
| 中文检索、找编辑过某文件的会话 | 优先复用 sessionwiki CLI | 单个二进制可按需同步、查询 JSON。要隔离扫描范围，用来源和原生 ID 回查原始记录。 |
| 逐条阅读、备份覆盖检查 | 借鉴 Chatdex | 可从搜索结果跳到内容块并从备份回读。其 API 需要本地服务，直接采用要处理漏读及运行方式。 |
| 浏览与定位消息 | 借鉴 AgentHistory 的消息定位 | Node 与原生 SQLite 扩展可运行。当前中文子串和事件提问存在漏读，不优先选作默认检索。未实测网页交互。 |
| 备份存储与取回 | 复用 restic 的本地快照能力 | 单独指定快照可取回两个版本。远端确认、凭据迁移、恢复演练要另测。 |
| 原话、轮次与文件版本关联 | 保留项目解析和判定逻辑 | 原文需回查，版本绑定要由交付动作或可信历史提供。对缺失证据明确标记。 |

在一次临时串联验证里，实际用 sessionwiki 命中的来源与原生 ID 回读合成记录。`parse_session` 得到 5 个会话共 6 轮，“海报.txt”落到 `poster-1` 和 `poster-2`，缺题回复有明确标识。把 restic 实际取出的两版交给 `resolve_version`，没有绑定时两轮均为 `current_only`。另行提供实验已知的绑定后，分别读到白帆和蓝帆。生产环境如何生成和核实绑定仍待实现。

## 如何复核

1. 在仓库根目录运行下方命令，生成相互独立的初始输入、变更和换机输入。程序拒绝覆盖已有目标目录。第 1、2 份会话取自仓库现有双源样例，补足日期和目录。第 3 份测试海报覆盖，第 4 份测试事件独有提问，第 5 份测试缺题。

   ```sh
   target="$(mktemp -d)"
   python3 -IB benchmarks/fixture.py "$target/synthetic"
   python3 -IB -m unittest discover -s tests -v
   ```

2. 工具复测只在隔离环境中执行。每款工具独用一个空用户目录，先放入 `first/` 的全部内容（含隐藏目录），索引并查询。将 `delta/` 合并到该测试目录，再索引两次。隔离旧目录和旧索引，另用空目录只装入 `fresh/`，重新索引。每次对照[实测数据](../benchmarks/observations.json)中的输入摘要、检索词和结果单位。下面列出本轮使用的入口，单元测试本身只验证样本与项目代码。
3. 运行时使用 macOS 沙箱，隔离真实用户目录和旧测试目录，清空继承环境，重设 HOME、XDG、CODEX_HOME、CLAUDE_CONFIG_DIR。禁止外网，只有 Chatdex 开放临时本机回环端口，关闭模型、摘要及自动备份。三者读入的最终态 5 个会话和 2 个文件逐个核对内容摘要一致。
4. sessionwiki 用 `sync` 和带 `--json --no-sync` 的 `list`、`search`、`show`、`trace`。Chatdex 运行 `index` 和临时 `serve`，查询 `/api/search` 及 `/api/session/{id}`。AgentHistory 用 Node 22.20.0、better-sqlite3 12.11.1，运行 `service/bin/agent-manager.mjs` 的 `index`、`search`，通过原版 Store 复核消息。
5. 单独做备份对照。Chatdex 指定会话目录和 `work/`，显式调用 `/api/backup/run`，检查 `/api/backup/coverage` 和 `/api/session/{id}/archived`，用 restic 的 `find`、`dump` 对照具体快照。两次保存的本地仓库通过 `restic check --read-data`。本轮没有比较大库性能、压缩分段、线上同步或模型摘要。
