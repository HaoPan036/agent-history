"""Chinese CLI for an explicitly chosen, local history index."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import __version__, catalog
from .capture import Candidate, capture, discover
from .search import Match

FILE_LABELS = {
    "saved": "已校验",
    "no_archive": "未指定交付库",
    "not_captured": "交付时未保存",
    "copy_missing": "副本缺失",
    "checksum_mismatch": "副本校验失败",
    "copy_unreadable": "副本不可读",
    "transcript_mismatch": "问答与交付记录不一致",
    "unstable_turn_id": "缺少原生轮次标识",
    "ambiguous_turn_id": "轮次标识重复",
    "invalid_ref": "文件路径超出范围",
}


def _safe(value: str) -> str:
    # Transcript fields, paths and parser diagnostics may contain terminal controls.
    return "".join(char if char.isprintable() else " " for char in value)


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, f"错误　{_safe(message)}\n")


def _parser() -> Parser:
    parser = Parser(prog="python3 -m agent_history", description="在指定的本地目录中检索历史问答")
    parser.add_argument("--version", action="version", version=__version__, help="显示版本号")
    commands = parser.add_subparsers(required=True, metavar="命令")
    save = commands.add_parser(
        "保存", aliases=["save"], help="从工作区会话的最后一轮保存交付文件",
        description="自动定位会话、最后一轮问答和交付文件。只有一个候选时直接保存。",
        epilog="默认查工作区下的 会话副本/codex、会话副本/claude、.codex/sessions、.claude/projects。"
               "请在下一轮对话或覆盖文件前保存。")
    save.set_defaults(action="save")
    save.add_argument("archive", type=Path, metavar="交付库", help="存放副本和问答的私有目录")
    save.add_argument("--root", type=Path, default=Path.cwd(), help="文件所在工作区，默认当前目录")
    for flag, tool in (("--codex", "Codex"), ("--claude-code", "Claude Code")):
        save.add_argument(flag, type=Path, action="append", default=[],
                          help=f"{tool} 会话副本目录或单个 .jsonl，指定后只查列出的来源")
    save.add_argument("--file", help="按助手回复里的相对路径精确筛选")
    mode = save.add_mutually_exclusive_group()
    mode.add_argument("--pick", help="使用候选列表里的选择码")
    mode.add_argument("--dry-run", action="store_true", help="只列候选，不读取交付文件内容或写库")
    save.add_argument("--json", action="store_true", help="输出 JSON，有歧义时返回候选，不交互")
    for label, alias, help_text in (
        ("同步", "sync", "扫描指定目录，仅解析变化的记录"),
        ("重建", "rebuild", "重新读取所有指定目录，生成完整索引"),
        ("搜索", "search", "用原话查找问答和交付文件"),
    ):
        cmd = commands.add_parser(label, aliases=[alias], help=help_text, description=help_text)
        cmd.set_defaults(action=alias)
        cmd.add_argument("index", type=Path, metavar="索引目录", help="本地私有索引的存放目录")
        cmd.add_argument("--json", action="store_true", help="将结果输出为 JSON")
        if alias == "search":
            cmd.add_argument("query", metavar="原话", help="提问或最终答复中的连续文字")
            cmd.add_argument("--archive", type=Path, metavar="交付库", help="校验交付副本")
            cmd.add_argument("--restore", type=Path, metavar="新文件", help="恢复唯一匹配的交付文件")
        else:
            cmd.epilog = "首次指定全部来源目录，选项可重复。以后省略来源时沿用上次配置。"
            for name, source in (("--codex", "Codex"), ("--claude-code", "Claude Code")):
                cmd.add_argument(name, action="append", type=Path, default=[], metavar="目录",
                                 help=f"{source} 会话目录")
    return parser


def _show(hits: list[Match]) -> None:
    if not hits:
        print("未找到匹配的问答。")
        return
    print(f"找到 {len(hits)} 轮问答")
    for number, hit in enumerate(hits, 1):
        tool = "Codex" if hit["source"] == "codex" else "Claude Code"
        print(f"\n{number}. {tool}　会话 {_safe(hit['session_id'])}　轮次 {_safe(hit['turn_id'])}")
        print("问　" + _safe(hit["question"] or "（缺少提问）"))
        print("答　" + _safe(hit["answer"] or "（缺少答复）"))
        for file in hit["files"]:
            label = FILE_LABELS.get(file["reason"] or file["status"], "无法确认")
            print(f"文件　{_safe(file['ref'])}　{label}")
            if file["delivery_id"]:
                print("交付 ID　" + _safe(file["delivery_id"]))


def _sources(args: argparse.Namespace) -> list[catalog.Root]:
    roots: list[catalog.Root] = [("codex", path) for path in args.codex]
    roots.extend(("claude_code", path) for path in args.claude_code)
    return roots


def _choose(items: list[Candidate], args: argparse.Namespace) -> Candidate | None:
    if args.pick is not None:
        matches = [item for item in items if item.pick == args.pick and not item.problem]
        if len(matches) != 1:
            raise ValueError("选择码无效或会话、文件已变化，请重新查看候选")
        return matches[0]
    if len(items) == 1 and not args.dry_run:
        return items[0]
    interactive = not args.json and not args.dry_run and sys.stdin.isatty()
    if args.json:
        print(json.dumps({"candidates": [item.preview() for item in items]}, ensure_ascii=False))
    else:
        stream = sys.stdout if args.dry_run else sys.stderr
        for number, item in enumerate(items, 1):
            label = "Codex" if item.source == "codex" else "Claude Code"
            action = item.problem or ("" if interactive else f"--pick {item.pick}")
            print(_safe(f"{number}. {label}　{item.ref}　{action}"), file=stream)
            print(_safe(f"   {item.question}　会话 {item.session_id}　轮次 {item.turn_id}"), file=stream)
    if args.dry_run:
        return None
    if not any(not item.problem for item in items):
        raise ValueError("没有可保存的文件，请检查文件路径和工作区")
    if not interactive:
        if not args.json:
            print("没有保存。请在原命令后加 --pick 选择码。", file=sys.stderr)
        raise SystemExit(2)
    print("选择要保存的编号（回车取消）　", end="", file=sys.stderr, flush=True)
    try:
        answer = input().strip()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if not answer or answer.lower() == "q":
        raise ValueError("已取消，没有保存")
    if not answer.isdecimal() or not 1 <= int(answer) <= len(items):
        raise ValueError("编号无效，没有保存")
    return items[int(answer) - 1]


def _save(args: argparse.Namespace) -> None:
    items = discover(args.root, args.archive, _sources(args), args.file)
    item = _choose(items, args)
    if item is None:
        return
    result = capture(item, args.root, args.archive)
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        label = "Codex" if item.source == "codex" else "Claude Code"
        print(_safe(f"已保存　{item.ref}　{label}　会话 {item.session_id}　轮次 {item.turn_id}"))
        print(_safe(f"交付库　{args.archive}"))
        print("交付 ID　" + result["delivery_id"])


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    try:
        if args.action == "save":
            _save(args)
        elif args.action == "search":
            if args.restore and not args.archive:
                parser.error("恢复文件时请用 --archive 指定交付库。")
            hits = catalog.search(args.index, args.query, args.archive, restore=args.restore)
            if hits.skipped:
                print(f"注意　索引跳过 {hits.skipped} 份文件，结果可能不全。请查看同步清单。", file=sys.stderr)
            if args.json:
                print(json.dumps(hits, ensure_ascii=False))
            else:
                _show(hits)
                if args.restore:
                    print("已恢复到　" + _safe(str(args.restore)))
        else:
            report = catalog.sync(args.index, _sources(args), rebuild=args.action == "rebuild")
            if args.json:
                print(json.dumps(report))
            else:
                action = "重建" if args.action == "rebuild" else "同步"
                print(f"{action}完成　{report['sessions']} 个会话，{report['turns']} 轮问答")
                print(f"扫描 {report['files']} 份文件，解析 {report['parsed']}，"
                      f"未变 {report['unchanged']}，重复 {report['duplicates']}，"
                      f"移出索引 {report['removed']}")
                print(f"入库 {report['indexed']} 份（含重复），跳过 {report['skipped']} 份")
                for entry in report["skipped_files"]:
                    print(f"待核对　{entry['source']}　多个会话 ID　{_safe(entry['path'])}")
    except FileExistsError:
        parser.error("目标已存在，请选择新路径。")
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
