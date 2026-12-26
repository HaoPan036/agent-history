# 直接问 AI 找回以前的工作

这是 Alpha.4 的 Skill 预览版。启用一次后，在同一个项目里照常工作。Codex 和 Claude Code 可以共用一个本机记录库。只需启用你实际使用的客户端。

> 帮我找回分享会改期前的那份 PPT。现在这版也留着。

Agent History 会让助手在已有问答里找线索。比如周五的初稿是橙色，后来改成了周六的蓝色版。证据足够、你也明确要文件时，助手会把初稿取到项目的 `Recovered/`，原文件留在原处。版本不清时先问你。只想知道当时为什么改期，也可以直接问，助手不需要恢复文件。

## 先在临时目录试用

在解压后的仓库根目录，使用 Python 3.11+ 和 POSIX 系统。以下演示使用独立的临时 HOME，模拟两个客户端事件，不访问个人会话，不改真实配置。

```sh
python3 -IB examples/skill_demo.py
```

## 一次性启用

先选定一个项目根目录和允许存副本的交付子目录。交付目录必须已存在。例如把项目放在 `~/Slides`，只收录 `Output/` 中的交付文件。下面每行分别为一个客户端注册自动保存。也可以让助手按以下说明代办。只安装技能文件本身无法自动保存。

```sh
python3 -IB tools/install_skill.py enable --client codex --workspace "$HOME/Slides" --files Output
python3 -IB tools/install_skill.py enable --client claude_code --workspace "$HOME/Slides" --files Output
```

- 选择 `--files .` 会允许保存项目内符合条件的交付文件。提问和最终答复按项目收录，即便没有交付链接也会留下问答。请勿在含有不想记录的资料的项目启用。仅在钩子工作目录与登记项目根目录相同时生效。每个客户端分别启用，换项目单独指定。
- 安装器使用当前 Python 的路径，在客户端用户目录下安装 `skills/agent-history/`，并合并 `UserPromptSubmit` 和 `Stop` 两个命令钩子。默认文件是 `~/.codex/hooks.json` 和 `~/.claude/settings.json`，也遵循 `CODEX_HOME` 与 `CLAUDE_CONFIG_DIR`。配置须为标准 JSON。重复启用同一范围不会重复添加。已有同名技能内容不同会停止。
- 在客户端复核这两个钩子并开新会话。Codex 可用 `/hooks`，也可在支持本地钩子的桌面端设置中检查。已有组织策略可能限制执行。参考 [Codex 的本地钩子](https://learn.chatgpt.com/docs/hooks) 和 [Claude Code 的钩子](https://code.claude.com/docs/en/hooks)。
- 先让助手在授权目录新建一份无敏感内容的文件，给出 Markdown 文件链接。开新会话让它找回这一版，用副本和原件核对。可以点名 `$agent-history`（Codex）或 `/agent-history`（Claude Code）。若无法读写本机库，先核对客户端权限与钩子状态。

## 保存时机与范围

客户端提交提问时暂存本轮文字，结束时通过来源、会话和轮次编号匹配最终回答。Codex 使用 `turn_id`，Claude Code 使用 `prompt_id`。客户端必须提供这两个事件及相应字段。无需等会话日志写完，不读历史会话目录。未完成的提问不会出现在检索结果里，可能暂存在本机，直到同一会话的下一轮覆盖。

只有最终答复中带简单 Markdown 链接、在本轮修改过的文件可自动留副本。支持工作区相对路径、项目内绝对路径和 URL 编码的空格。单个文件上限 64 MiB。支持 PPTX、PDF、DOCX、XLSX、CSV、Markdown、TXT、PNG 和 JPEG。跳过隐藏路径、account、Recovered、符号链接和硬链接。未链接的编辑、未被客户端送达的事件、过大的文件和启用前被覆盖的版本可能没有副本。保存的是结束事件发生时读到的内容，同时有其他程序写同一个文件时无法判定写入者。

问答和交付库保存在 `~/.agent-history/` 各项目的独立目录内，均为明文。脚本不调用模型、不上传文件。你向 AI 询问时，匹配的问答片段、文件名和恢复结果会进入当前助手的上下文。仅在愿意把这些结果交给该助手的环境使用。恢复文件命名要避开现有文件，提交项目代码前留意 `Recovered/`。检索按原文片段匹配，助手可以尝试不同关键词。首次安装不导入过去的聊天记录。历史副本仍可用[目录检索](GUIDE.md#同步与搜索)。

## 暂停

在程序仓库根目录运行对应行，暂停这个项目后续收录。用户级钩子仍注册，其他已启用项目继续工作，已保存的内容可查。

```sh
python3 -IB tools/install_skill.py disable --client codex --workspace "$HOME/Slides"
python3 -IB tools/install_skill.py disable --client claude_code --workspace "$HOME/Slides"
```

如需完全移除，在客户端设置中移除指向 `agent-history/scripts/history.py` 的两个命令项，并卸下同名 Skill。保留其他钩子。项目移动或换电脑后需要重新登记，原记录按旧项目绝对路径区分。如果需要另存一份，请单独保管整个 `~/.agent-history/`。旧版的会话索引不会自动包含这个记录库。
