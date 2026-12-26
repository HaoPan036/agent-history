# Agent History 使用手册

想在交付时自动保存，以后直接问 AI 找回？从 [Skill 预览版](SKILL.md)开始。下面介绍手动搜索、保存和迁移。

[返回首页](../README.md) · [同步与搜索](#同步与搜索) · [保存文件](#保存文件) · [换电脑](#换电脑) · [排错](#排错与升级) · [开发与测试](#开发与测试)

## 运行环境

所有命令都在项目根目录运行，示例之间需要共用变量时，请在同一个终端里操作。需要 Python 3.11+、支持 POSIX 文件操作的系统，以及支持 [FTS5 trigram](https://sqlite.org/fts5.html#the_trigram_tokenizer) 的 SQLite。已在 Apple Silicon Mac 上验证。

目录搜索和文件恢复只用 Python 标准库。你可以离线使用，不用安装 sessionwiki 或启动服务。程序不会在后台监听、定时同步或上传数据。

## 同步与搜索

第一次用自己的记录时，按[首页示例](../README.md#搜索自己的记录)指定来源目录。一个目录只放一种来源，一个 `.jsonl` 文件只放一个完整会话。程序会读子目录，跳过符号链接和其他后缀的文件。同一来源有多个目录，可以重复指定对应的参数。

下面用虚构数据试一遍。脚本会生成 5 个会话，保存初版海报，追加一轮修改并保存第二版，再重建索引，分别恢复两版并核对内容。

```sh
demo="$(mktemp -d)/目录演示"
python3 -IB examples/catalog_demo.py "$demo"
```

用同一批记录另建一个索引，试试重复同步、中文搜索和重建。

```sh
idx="$demo/另一个索引"
python3 -B -m agent_history 同步 "$idx" \
  --codex "$demo/first/.codex/sessions" \
  --claude-code "$demo/first/.claude/projects"
python3 -B -m agent_history 同步 "$idx"
python3 -B -m agent_history 搜索 "$idx" '绿色'
python3 -B -m agent_history 搜索 "$idx" '玻璃杯' --json
python3 -B -m agent_history 重建 "$idx"
```

> “当时为什么把纸杯换成玻璃杯？把那一版课件找出来。”

搜“玻璃杯”会找到“方便看清水位。”这句回答。看不到想找的结果时，先确认最后一次同步成功，再试一句短些的原话。搜索按连续文字匹配，英文区分大小写。

| 命令 | 什么时候用 |
| --- | --- |
| 同步 / `sync` | 省略目录就沿用上次设置。重新指定时要列全，遗漏的目录和移走的文件会从索引中消失，原件和副本不受影响。 |
| 搜索 / `search` | 只查上次同步成功的提问和最终答复。加 `--archive` 才校验文件副本。 |
| 重建 / `rebuild` | 换机、索引损坏或确认会话缩短后仍完整时使用。重读成功后才替换旧索引。旧库打不开时要列全来源目录。 |

三个命令都支持 `--json`。查看帮助用 `python3 -B -m agent_history --help`，或在子命令后加 `--help`。

把索引放在所有来源目录之外。它以明文保存路径、问答、文件链接和检索数据。只沿用自己创建的索引配置。请保留原始会话，换机或索引损坏时还要用它重建。

## 排错与升级

### 同步时有文件被跳过

如果一份文件里出现多个会话 ID，程序会跳过整份文件，移除它的旧结果，继续处理其他会话。文件没变时不会重读，仍会列在“待核对”清单里。请保留原件，核对分支来源后再处理副本。

有遗漏时，即使搜索结果为空也会提示。为了避免选错版本，这时不能用 `--restore` 按原话自动恢复。你仍然可以核对交付库，[按交付 ID 恢复](#恢复文件)。

暂不支持压缩包、跨段继承或回到原客户端继续聊天。

### 同步失败

同一来源、会话 ID 和内容都相同的副本只显示一次。如果同一 ID 对应不同内容、JSON 写到一半、原有问答缺失或来源目录打不开，整批更新会取消。旧索引仍可查。请先检查报错的文件，等它写完或修复后再同步。确认会话缩短后仍完整，才用“重建”接受这次变更。

### 从旧版升级

Alpha.3 可以直接沿用 Alpha.2 的索引和交付库。从 Alpha.1 升级时，旧索引无法直接搜索或同步。原始会话和交付库要保留。另建索引或列出全部来源重建。以下命令沿用[同步与搜索](#同步与搜索)的示例目录，请换成自己的路径。

```sh
python3 -B -m agent_history 重建 "$idx" \
  --codex "$demo/first/.codex/sessions" \
  --claude-code "$demo/first/.claude/projects"
```

### 同步统计和索引占用

| 同步结果里的字段 | 怎么读 |
| --- | --- |
| `files` | 扫描总数，等于收录数加跳过数。 |
| `indexed` | 收录数，含相同副本。 |
| `skipped` | 跳过数。 |
| `parsed` | 本次尝试解析的文件数，含解析后才跳过的文件。 |
| `skipped_files` | 来源、路径和跳过原因。`mixed_session_ids` 表示文件里有多个会话 ID。分享前请去掉路径。 |

搜索加上 `--json` 后返回数组，遗漏警告写入标准错误。Python 调用方可读 `catalog.search(...).skipped`。

同步比较文件标识、大小、修改时间和状态变更时间。只重读有变化的文件。旧问答不变时只为新轮次补写全文索引。改写旧问答或删除会话要整理索引，可能较慢，尚未测过真实大库。

一两个字逐条查，长句先用全文索引筛选再核对原文。直接恢复前会核对全部已收录问答的唯一性。

## 保存文件

### 自动定位交付文件

运行 `python3 -B -m agent_history 保存 交付库 --root 工作区` 即可保存，英文别名为 `save`。交付库和索引相互独立，首次保存前无需同步。交付库的父目录应已存在，选择自己保管的私有位置。文件、问答和原始相对路径会以明文保留。

`--root` 指交付文件所在的工作区，默认用当前目录。假如助手回复的链接是 `work/海报.txt`，工作区就是包含 `work` 的目录。只对你信任的会话副本和允许读取的工作区使用自动保存。

| 会话放在哪里 | 如何指定 |
| --- | --- |
| 工作区内的副本 | 默认在工作区下递归查找 `会话副本/codex` 和 `会话副本/claude`。 |
| 合成演示里的客户端目录 | 也识别工作区下的 `.codex/sessions`、`.claude/projects`。不会回到用户主目录找客户端记录。工作区本身是主目录时，只自动查“会话副本”。 |
| 其他位置 | 在命令后加 `--codex 路径` 或 `--claude-code 路径`。路径可以是目录或单个 `.jsonl`。可重复或混用，此时只查指定的来源。 |

先跑本手册的[目录演示](#同步与搜索)。在同一个终端里，试试列出两个来源的候选，再按相对路径选中海报。预览只读取会话和文件元数据，不读取交付文件内容，不建库。

```sh
python3 -B -m agent_history 保存 "$demo/另存库" --root "$demo/first" --dry-run
python3 -B -m agent_history 保存 "$demo/另存库" --root "$demo/first" --file 'work/海报.txt'
```

- 只有一个候选且文件可用时直接保存。重复调用会返回相同的交付 ID。同一轮的内容已经变了，程序会拒绝用新文件替换旧版。
- 多个会话或文件符合时，终端列出来源、相对路径、提问片段、会话和轮次。输入编号选择，按回车或输入 `q` 取消。无效的路径会标明原因。选项不会因为另一份文件丢了就自动胜出。
- `--file` 精确匹配助手给出的相对路径。同一文件名可能出现多次。不要只凭修改时间决定会话。
- 脚本可用 `--dry-run --json` 查看 `candidates`，然后把 `--dry-run` 换成 `--pick 选择码`。非交互或使用 `--json` 时，遇到多项会列出候选，以退出码 2 结束，不写入。不可用项的 `pick` 为 `null`。选择码关联来源、会话内容、轮次、路径、文件状态和交付库，发生变化要重新选择。

### 没找到可以保存的文件

只检查每份会话最后一轮，要求提问、答复、稳定的原始轮次编号和结束标记。Codex 接受最终答复或完成事件，Claude Code 接受结束回复。会话工作目录有明确记录时应与 `--root` 一致。新一轮没有交付时不会倒退到旧答复。遇到混合编号、损坏记录、同一来源会话编号相同但内容不同，先核对副本，可单独指定完整文件。

自动保存只处理助手最终回复中简单 Markdown 链接指向的独立普通文件，排除用户输入、进度、代码示例、隐藏路径、绝对路径、越界路径、会话文件和符号链接。目录内完整会话副本应保持最新，程序无法证明副本之外是否还有后续对话，也无法逆推出首次保存前的文件内容。

需要精确指定会话、轮次和路径时，下面的 `agent_history.delivery save` 仍可使用。

### 试着找回第一版课件

演示会先保存第一版课件，再用第二版覆盖原文件。搜“玻璃杯”，按交付 ID 把初版恢复到新文件，最后应该读到“第一版”。

```sh
base="$(mktemp -d)"
mkdir "$base/work"
printf '第一版\n' > "$base/work/课件.txt"
python3 -B -m agent_history.delivery save "$base/library" \
  --source codex --turn turn-1 --root "$base" --ref 'work/课件.txt' \
  < examples/codex.jsonl.example
printf '第二版\n' > "$base/work/课件.txt"
python3 -B -m agent_history.delivery search "$base/library" '玻璃杯' > "$base/hits.json"
key="$(python3 -IB -c 'import json, sys; hit, = json.load(sys.stdin); print(hit["delivery_id"])' < "$base/hits.json")"
python3 -B -m agent_history.delivery restore "$base/library" "$key" "$base/找回的课件.txt"
cat "$base/找回的课件.txt"
```

### 换成自己的文件

命令 `python3 -B -m agent_history.delivery save` 的第一个参数是交付库目录。请先确认文件还是当时那一版，再按上面的例子替换参数。

| 参数 | 填什么 |
| --- | --- |
| `--source` | 来源，填 `codex` 或 `claude_code`。 |
| `--turn` | 最后一轮问答的原始编号。可以先[读取会话](#从单个文件里提取问答)，查看 `turns` 的最后一项。 |
| `--root` | 允许读取文件的根目录。上例的课件放在这个目录下的 `work` 文件夹里。 |
| `--ref` | 助手答复链接中写的确切相对路径，如 `work/课件.txt`。 |
| 标准输入 | 用 `<` 传入截至本次交付的完整单段会话。事后截取旧记录，程序无法判断文件是否已被覆盖。 |

用 [Claude Code 样例](../examples/claude_code.jsonl.example) 时，先把对应文件放在根目录下，使用 `--source claude_code --turn q1 --ref 'work/绿色 课件.txt'`。程序只读取选中的普通文件，不扫描客户端目录，也不接受越界路径或符号链接。

## 恢复文件

要按原话取回[已保存的版本](../README.md#保存一版文件)，将两个参数加到搜索命令末尾。用 `--archive` 指定交付库，用 `--restore` 指定一个还不存在的新文件。程序会先确认同步没有跳过文件、原话只匹配一轮、答复只引用一个文件，并校验那一版的副本。

如果同一份文件改过几版，搜文件名往往会找到多轮。核对问题、答复和轮次后，选中对应的交付 ID。在运行过[海报演示](#同步与搜索)的终端里，先列出两版。

```sh
python3 -B -m agent_history.delivery search "$demo/library" '海报.txt'
```

找出 `turn_id` 为 `poster-1` 的那条记录，复制它的 `delivery_id`，替换下面引号里的提示文字。只有状态为 `saved` 的副本可以恢复。目标文件已存在时，程序会拒绝覆盖。

```sh
key='填入选中的交付 ID'
python3 -B -m agent_history.delivery restore "$demo/library" "$key" "$demo/选中的海报.txt"
```

### 核对副本

`search` 列出问答或路径中包含搜索词的所有记录。`restore` 按交付 ID 再次校验，只写入新文件。

| 看到的结果 | 含义 |
| --- | --- |
| `saved` | 副本通过校验，可以看到它的相对路径。 |
| `missing / not_captured` | 同一会话里更早的回复也提到这个路径，但当时没有保存那一版。 |
| `copy_missing` | 清单里有记录，副本找不到了。 |
| `checksum_mismatch` | 副本的内容和保存时不一致。 |

`library/manifest.json` 明文记录问答、保存时间、依据和副本路径。来源、会话 ID、轮次和原链接共同决定 `delivery_id`。相同内容共用一份以 SHA-256 摘要命名的 `.blob` 文件。同一次交付可重复保存，内容变化会被拒绝。

如果 `library/` 里只剩副本，请从备份找回清单。程序不会在非空目录里重建清单。摘要能发现损坏，不能证明历史来源。当前一次读入整个文件，适合先用小文件试。

## 换电脑

等文件都保存完，暂停写入，复制整个 `library/` 目录。这样就能在新电脑上查看保存过的文件和对应问答。还想搜其他聊天内容，就把原始会话也带上，到新电脑上重建索引。

下面用虚构记录模拟一次迁移。

```sh
demo="$(mktemp -d)/演示"
python3 -IB examples/delivery_demo.py "$demo"
```

脚本先后保存两版同名的 `work/课件.txt`，只复制交付库。移除临时工作区、旧库和查询缓存后，在新进程里查找、恢复并逐字节核对。

| 搜索词 | 当时的回答 | 恢复出的文件 |
| --- | --- | --- |
| 玻璃杯 | 第一轮，“方便看清水位。” | `课件-v1.txt`，用透明玻璃杯标出水位线 |
| 绿色 | 第二轮，“已改为绿色。” | `课件-v2.txt`，绿色封面 |

## 使用 sessionwiki

想单独核对几份会话时，可以用这个可选工具。日常搜索整个目录用首页的命令即可。

从 [sessionwiki 0.35.1](https://github.com/youdie006/sessionwiki/releases/tag/v0.35.1) 下载对应平台的压缩包和 `.sha256` 文件，核对摘要后解压。

Apple Silicon 版 `sessionwiki-v0.35.1-aarch64-apple-darwin.tar.gz` 实测 SHA-256 为 `a0cb34ad184eb472adc798f89bc458b7ba9c2c2fe5c93ccf435c343c44efe1fa`。将 `sw` 设为可信的程序路径，它会读取所选会话的副本。

演示用 5 个虚构会话模拟同名覆盖。移除临时工作区和旧索引后，在新目录重建索引，恢复 4 份文件并逐字节核对。最后单独取回初版海报。

```sh
sw="$PWD/local/tools/sessionwiki-0.35.1/sessionwiki"
demo="$(mktemp -d)/检索演示"
python3 -IB examples/search_demo.py "$sw" "$demo"
python3 -B -m agent_history.search '制作海报初版。' \
  --sessionwiki "$sw" --archive "$demo/library" \
  --codex "$demo/records/poster.jsonl" --codex "$demo/records/glass.jsonl" \
  --claude-code "$demo/records/claude.jsonl" --restore "$demo/找回的海报.txt"
cat "$demo/找回的海报.txt"
```

| 搜索原话 | 应该找到的问答 | 文件内容 |
| --- | --- | --- |
| 制作海报初版。 | Codex，`poster-1` | 白帆-7351 |
| 修改海报，覆盖原文件。 | Codex，`poster-2` | 蓝帆-9428 |
| 为什么换成玻璃杯？ | Codex 的回答“方便看清水位。”只显示一次 | 玻璃杯课件 |
| 封面改成绿色 | Claude Code，`q1`，两段回答合在一起 | 绿色封面课件 |

去掉 `--restore` 只输出 JSON。直接恢复时原话只能匹配一轮，答复只能引用一个文件，副本还须通过校验。搜“海报.txt”会找到两轮。先核对原话、来源和轮次，再用选中的 `delivery_id` 调用 `delivery restore`。

来源参数可重复，每次传一份普通单段 JSONL，原始会话 ID 须为标准小写 UUID。同一来源的同一个会话只传一次。

程序只读取指定文件，同一份内容用于解析和建索引。副本和索引放在独立的临时用户目录，命令结束即清理，下次重建。临时目录、原始会话和交付库都可能含敏感原文，请放在私有目录里。

sessionwiki 找出候选会话，程序按来源和原始 ID 逐字核对提问和最终答复。多行原话先搜最长一行再查全文，排除进度消息、工具输出和搜索摘要。恢复前会遍查指定原文，确认只匹配一轮。

没有匹配时返回 `[]`，文件缺失或搜索失败会报错。换机后要这样查，请带上原始会话和整个交付库。只有交付库时用 `delivery search`。

## 开发与测试

### 从单个文件里提取问答

JSONL 每行是一条 JSON 记录。命令从标准输入读取会话，向终端打印结果，不扫描目录、打开链接或建索引。

```sh
python3 -B -m agent_history.sessions codex < examples/codex.jsonl.example
python3 -B -m agent_history.sessions claude_code < examples/claude_code.jsonl.example
```

| 示例文件 | 预期结果 |
| --- | --- |
| [Codex](../examples/codex.jsonl.example) | [一轮问答](../examples/codex.expected.json)。提问记了两次，答复记了三次，结果只有一句“方便看清水位”和一份课件引用。 |
| [Claude Code](../examples/claude_code.jsonl.example) | [一轮问答](../examples/claude_code.expected.json)。分列用户初稿和助手第二版，忽略工具返回的中间文件。 |

用 `from agent_history.sessions import parse_session` 导入，调用 `parse_session("codex", lines)` 或 `parse_session("claude_code", lines)`。`lines` 可传全文或逐行迭代器，输入相同则结果相同。

用 `source`、`session_id` 和 `turns[].id` 定位。Codex 优先用 `turn_id`。Claude Code 用提问的 `uuid`，缺题时用回复的 `uuid`。无编号时用 `line:行号`，只对本次输入有效。会话 ID 缺失或冲突、JSON 行损坏时会报错，不返回部分结果。

`question` 和 `answer` 保存原文，多段文字按顺序用换行连接。缺少的一侧为 `null`，`issues` 会注明 `missing_question` 或 `missing_answer`。

- Codex 优先取明确的最终答复。缺少结束正文时，末尾的孤立事件不会覆盖消息和事件里都出现过的答复。
- Claude Code 沿 `parentUuid` 找提问，合并同一回复的文本块。父消息找不到时保留缺题回复，无父字段时按文件顺序配对。独立中断提示和任务通知不算提问。几轮交错时，按各轮最后可见问答排序。

缺少结束标记时，程序只能推断哪段是最终答复。保存文件前请核对原件。

`references` 收录问答中的 Markdown 内联链接目标，用 `role` 区分发言人。路径有空格或括号时写成 `[课件](<work/绿色 课件.txt>)`。HTTP(S) 链接和页内锚点只留在正文。越界路径只作文本记录，解析器不生成 `bound_copy`。

解析器不重建分支。`.jsonl.example` 是虚构样例，预期输出另存。Git 默认忽略真实 JSONL 文件。

### 判断同名文件的版本

下面假设原路径已被第二版覆盖，第一版另存了一份。

```sh
python3 -B - <<'PY'
from agent_history.recovery import resolve_version

files = {"work/课件.txt": "第二版", "archive/v1/课件.txt": "第一版"}
turn = {"id": "t1", "ref": "work/课件.txt", "bound_copy": "archive/v1/课件.txt"}
result = resolve_version(turn, files)
print(result)
if result["saved_path"] is not None:
    print(files[result["saved_path"]])
PY
```

结果为 `saved`，读出“第一版”。去掉 `bound_copy` 则为 `current_only`。只有 `saved` 返回历史路径，其他状态的 `saved_path` 都是 `None`。

`resolve_version(turn, files)` 只查传入的虚拟文件树。键是相对路径，值是示例文本，空文本也算文件存在。`bound_copy` 须由调用方确认是该轮的固定副本。文件名、内容或导出成功都不能证明归属。

按表中顺序返回第一个符合的状态。

| 状态 | 条件 |
| --- | --- |
| `excluded` | `ref`、`bound_copy` 或任一 `candidates` 路径不合规。程序直接排除这一轮，不查文件树。 |
| `saved` | 这一轮保存的副本还在，路径与原链接不同。 |
| `current_only` | 原路径还有文件，找不到可用的独立副本。 |
| `ambiguous` | 至少有两个不同的候选路径存在。 |
| `missing` | 原路径和独立副本都不可用，最多只剩一条候选线索。 |

路径精确匹配，用 `/` 分隔。排除空路径段、`.`、`..`、反斜杠、冒号和空字符（NUL）。函数不访问真实目录，交付库通过[文件操作模块](../agent_history/_storage.py)读取文件。

### 运行测试

```sh
python3 -IB -m unittest discover -s tests -v
```

普通测试覆盖两种会话的问答、版本判定、交付关联、外部命令报错和恢复冲突，不调用第三方工具。

按 [sessionwiki 搜索](#使用-sessionwiki)设置好 `sw` 后，可另跑 sessionwiki 集成测试，只处理临时生成的示例数据。

```sh
AGENT_HISTORY_SESSIONWIKI="$sw" python3 -IB -m unittest discover -s tests -p live_sessionwiki.py -v
```

### 打包源码

项目采用 [MIT 许可证](../LICENSE)。可选的 [sessionwiki](https://github.com/youdie006/sessionwiki) 也采用 MIT 许可证，由上游单独发行，源码包里不含该程序。

在项目根目录运行，指定一个尚不存在的输出目录。脚本按[白名单](../tools/package_alpha.py)生成 ZIP 和 SHA-256 校验文件，不会上传或发布。

```sh
out="$(mktemp -d)/alpha"
python3 -IB tools/package_alpha.py "$out"
(cd "$out" && shasum -a 256 -c agent-history-0.1.0-alpha.4.zip.sha256)
```

包内只收录项目代码、测试、版本记录、许可证、公开文档和虚构样例。请把真实会话、个人配置、凭据、索引和备份留在包外。

### 源码和示例

| 想了解什么 | 去哪里看 |
| --- | --- |
| 项目要解决的问题 | [产品与实施方案](PLAN.md) |
| 三款工具能否找回被覆盖的文件 | [Chatdex、sessionwiki、AgentHistory 对照](COMPARISON.md) · [实测数据](../benchmarks/observations.json) |
| 为什么选这些开源组件 | [选型依据与 14 个前期场景](EVALUATION.md) |
| 自动保存交付文件 | [定位候选](../agent_history/capture.py) · [选择与取消](../tests/test_capture.py) · [命令行测试](../tests/test_save_cli.py) |
| 搜索会话目录 | [演示](../examples/catalog_demo.py) · [索引](../agent_history/catalog.py) · [测试](../tests/test_catalog.py) |
| 用 sessionwiki 查指定文件 | [检索演示](../examples/search_demo.py) · [检索入口](../agent_history/search.py) · [集成验证](../tests/live_sessionwiki.py) |
| 在新电脑上找回两版课件 | [演示脚本](../examples/delivery_demo.py) · [交付库](../agent_history/delivery.py) · [测试](../tests/test_delivery.py) |
| 从两种会话里提取问答 | [解析器](../agent_history/sessions.py) · [测试](../tests/test_sessions.py) |
| 判断文件版本 | [示例和预期输出](../examples/recovery-cases.json) · [实现](../agent_history/recovery.py) · [测试](../tests/test_recovery.py) |
