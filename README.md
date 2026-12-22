# Agent History

**在本机搜索 Codex 和 Claude Code 的对话，找回你在那一轮保存的文件。**

[快速开始](#快速开始) · [设计哲学](#设计哲学) · [保存一版文件](#保存一版文件) · [搜索自己的记录](#搜索自己的记录) · [使用手册](docs/GUIDE.md)

> “还是用第一版吧。”

昨天，你让 AI 把海报上的白帆改成蓝帆。今天，你翻回最早的对话，点开初稿。

**昨天的帆，也变蓝了。**

两条消息指向同一个文件。要是两次交稿都留了副本，搜文件名就能看到两版。下面用文本代替海报。

| 你当时说 | 回复里的链接 | 这一轮保存的内容 |
| --- | --- | --- |
| 制作海报初版。 | `work/海报.txt` | `白帆-7351` |
| 修改海报，覆盖原文件。 | `work/海报.txt` | `蓝帆-9428` |

有本地 `.jsonl` 会话记录，就可以[搜原话](#搜索自己的记录)。要取回白帆，得在改稿前[用一条命令保存初版](#保存一版文件)。**同步对话不会自动备份文件。**

## 快速开始

在源码根目录（能看到 `examples/` 的地方）打开终端。需要 Python 3.11+、macOS 等支持 POSIX 的系统和[支持 FTS5 trigram 的 SQLite](docs/GUIDE.md#运行环境)。无需安装第三方包。

复制下面这段命令，用第一轮的原话找回白帆。演示只在临时目录里读写虚构数据，脚本替你保存了两版。下面再试一次[自己保存](#保存一版文件)。

```sh
demo="$(mktemp -d)/海报演示"
python3 -IB examples/catalog_demo.py "$demo"
python3 -B -m agent_history 搜索 "$demo/index" '制作海报初版' \
  --archive "$demo/library" --restore "$demo/找回的初版.txt"
cat "$demo/找回的初版.txt" "$demo/first/work/海报.txt"
```

看终端最后两行。第一行是找回的初稿，第二行是原位置上的现稿。

```text
白帆-7351
蓝帆-9428
```

**找回第一版，不该以丢掉第二版为代价。** 恢复只写入新文件。目标已存在时，程序会停下来。

按原话直接恢复（`--restore`）有几个条件。同步时没有跳过会话，原话只匹配一轮问答，答复中只引用一个文件，副本通过校验。

<details>
<summary>只记得文件名，怎么选中自己要的那一版？</summary>

在同一个终端里搜文件名，能看到两轮问答。

```sh
python3 -B -m agent_history 搜索 "$demo/index" '海报.txt' --archive "$demo/library"
```

下面省略了会话、轮次和交付编号。

```text
找到 2 轮问答

问　制作海报初版。
答　交付第1版。[海报](work/海报.txt)
文件　work/海报.txt　已校验

问　修改海报，覆盖原文件。
答　交付第2版。[海报](work/海报.txt)
文件　work/海报.txt　已校验
```

匹配多轮时，程序不会替你挑最新的那份。核对问答后，可以[按交付 ID 恢复](docs/GUIDE.md#恢复文件)。

</details>

## 设计哲学

**初稿和定稿可以一模一样。中间那一版，值得留下。**

半年后，有人指着白帆问你，“试过蓝色吗？”

假如你当时写过一句“蓝帆和海水混在一起了”，翻到这句话，就知道上次为什么选了白帆。可这一次，海报的背景换成了晚霞。

这时候，你想再看看那张被否掉的蓝帆。

所以 Agent History 把文件副本和当时那轮问答放在一起。**原话让你想起当初的理由，原稿让你有机会改变主意。**

## 保存一版文件

**收到想保留的文件，就在下一轮对话或改稿前运行一次 `保存`。** 程序会找出会话、最后一轮问答和答复里的文件。只有一项时直接保存，有多项时输入编号选择。

在[快速开始](#快速开始)的同一个终端里试试。这次从第二版开始，只保存蓝帆。

```sh
python3 -B -m agent_history 保存 "$demo/新交付库" --root "$demo/delta"
```

你会看到“已保存”和 `work/海报.txt`。这里的 `--root` 是交稿时的工作目录。“交付库”是用来存放文件副本和那轮问答的目录。

用刚建的库搜一次文件名，看看白帆还在不在。

```sh
python3 -B -m agent_history 搜索 "$demo/index" '海报.txt' --archive "$demo/新交付库"
```

| 同一份会话 | 快速开始时两版都存 | 新库只存第二版 |
| --- | --- | --- |
| 第一轮 · 白帆 | 已校验 | 交付时未保存 |
| 第二轮 · 蓝帆 | 已校验 | 已校验 |

两轮问答都搜得到。新库只能恢复蓝帆，先前的两份副本仍在 `$demo/library`。

**换成自己的项目**，保存和搜索可以用[同一份会话副本](#搜索自己的记录)，保存前无需建索引。假设 Claude Code 刚交了稿，把完整的 `.jsonl` 复制到 `~/会话副本/claude`，把“海报项目”换成实际工作目录，在 Agent History 源码根目录运行。

```sh
python3 -B -m agent_history 保存 "$HOME/交付库" --root "$HOME/海报项目" \
  --claude-code "$HOME/会话副本/claude"
```

用 Codex 时，把第二行换成 `--codex "$HOME/会话副本/codex"`。也可以[同时指定两个来源或单个会话文件](docs/GUIDE.md#自动定位交付文件)。不确定会选中哪一版，先加 `--dry-run` 预览。

首次保存前，请确认文件还是当时那一版。仅凭旧聊天记录无法判断它后来有没有被覆盖。

## 搜索自己的记录

选几份已结束的会话，按来源把 `.jsonl` 文件复制到新建的目录。原件留在原处。副本和索引含有明文问答和文件路径，请放在私有目录。

| 工具 | 默认去哪里找 | 副本放到哪里 |
| --- | --- | --- |
| [Codex](https://github.com/openai/codex/blob/main/codex-rs/rollout/src/list.rs) | `~/.codex/sessions/` 下按日期存放的 `rollout-*.jsonl` | `~/会话副本/codex` |
| [Claude Code](https://code.claude.com/docs/en/how-claude-code-works) | `~/.claude/projects/` 下对应项目的目录 | `~/会话副本/claude` |

在[源码根目录](#快速开始)运行。只用一种工具时，删去另一项参数和路径。把“玻璃杯”换成你记得的一小段原话，建议用连续的三个字或更多。

```sh
records="$HOME/会话副本"
python3 -B -m agent_history 同步 "$records/index" \
  --codex "$records/codex" --claude-code "$records/claude"
python3 -B -m agent_history 搜索 "$records/index" '玻璃杯'
```

想一起看刚保存的文件，在搜索命令末尾加 `--archive "$HOME/交付库"`。看到“已校验”，就能[按交付 ID 恢复](docs/GUIDE.md#恢复文件)。

搜索和恢复都能离线完成，无需账号。复制新记录后，运行 `python3 -B -m agent_history 同步 "$HOME/会话副本/index"`，只重读有变化的文件。

如果出现[“待核对”](docs/GUIDE.md#同步时有文件被跳过)，说明有会话没收进来，其余问答仍可搜索。

## 更多

| 你想做什么 | 从这里开始 |
| --- | --- |
| 换电脑 | [带上原始会话和完整的交付库](docs/GUIDE.md#换电脑)，索引可以重建 |
| 核对旧版本 | [检查副本](docs/GUIDE.md#核对副本) · [按交付 ID 恢复](docs/GUIDE.md#恢复文件) |
| 升级或排查同步失败 | [升级](docs/GUIDE.md#从旧版升级) · [排错](docs/GUIDE.md#同步失败) |
| 参与开发 | [项目计划](docs/PLAN.md) · [工具对比](docs/COMPARISON.md) · [开发与测试](docs/GUIDE.md#开发与测试) |

[0.1.0-alpha.3](CHANGELOG.md) · [MIT 许可证](LICENSE) · 已在 Apple Silicon Mac 上验证
