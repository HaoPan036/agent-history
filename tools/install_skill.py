"""Register two user hooks once, enable only explicitly named project roots."""

import argparse
import fcntl
import json
import os
import shlex
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent_history._storage import directory, excluded, publish, read_file
from agent_history.skill import SOURCES, vault

SKILL = Path("skills/agent-history")
MODULES = (
    "__init__",
    "_storage",
    "recovery",
    "sessions",
    "delivery",
    "search",
    "catalog",
    "capture",
    "skill",
)


def bundle() -> dict[Path, bytes]:
    files = {}
    with directory(ROOT) as root:
        for name in ("SKILL.md", "agents/openai.yaml", "scripts/history.py"):
            files[Path(name)] = read_file(root, str(SKILL / name), independent=True)
        for module in MODULES:
            name = f"agent_history/{module}.py"
            files[Path("scripts") / name] = read_file(root, name, independent=True)
    return files


def _install(client: Path, config: str, source: str) -> None:
    files = bundle()
    entry = client / SKILL / "scripts/history.py"
    command = shlex.join([sys.executable, "-IB", str(entry), "hook", source])
    with directory(client, create=True) as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            original = read_file(fd, config, independent=True)
        except FileNotFoundError:
            original = None
        document = json.loads(original) if original is not None else {}
        changed = False
        for name in ("UserPromptSubmit", "Stop"):
            groups = document.setdefault("hooks", {}).setdefault(name, [])
            if not isinstance(groups, list):
                raise ValueError("Invalid hook configuration")
            found = False
            for group in groups:
                for hook in group["hooks"]:
                    if hook.get("command") == command:
                        found = True
                    elif str(entry) in hook.get("command", ""):
                        raise ValueError("已有其他 Agent History 钩子，请先核对")
            if not found:
                groups.append({"hooks": [{"type": "command", "command": command, "timeout": 30}]})
                changed = True
        # Never adopt an unknown skill or silently update a hook's executable.
        with directory(Path("skills"), parent=fd, create=True) as skills:
            with directory(Path("agent-history"), parent=skills, create=True) as dest:
                if os.listdir(dest):
                    if any(read_file(dest, str(k), independent=True) != v for k, v in files.items()):
                        raise ValueError("同名 Skill 内容不同，未覆盖")
                else:
                    with ExitStack() as stack:
                        parents = {Path("."): dest}
                        for path, data in files.items():
                            if path.parent not in parents:
                                parents[path.parent] = stack.enter_context(
                                    directory(path.parent, parent=dest, create=True)
                                )
                            publish(parents[path.parent], path.name, data)
        if changed:
            if original is not None and read_file(fd, config, independent=True) != original:
                raise ValueError("配置已变化，未覆盖")
            publish(
                fd,
                config,
                (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode(),
                replace=original is not None,
            )


def configure(source: str, root: Path, files: Path | None) -> None:
    root = root.absolute()
    with directory(root):
        root = root.resolve(strict=True)
    store = vault(root)
    if root == Path.home().resolve() or store.is_relative_to(root) or root.is_relative_to(store.parent):
        raise ValueError("请选择独立的项目目录")
    if source == "codex":
        client = Path(os.getenv("CODEX_HOME", Path.home() / ".codex"))
        config = "hooks.json"
    else:
        client = Path(os.getenv("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
        config = "settings.json"
    if files is not None:
        if (
            not client.is_absolute()
            or ".." in client.parts
            or excluded(client)
            or client.is_relative_to(root)
            or root.is_relative_to(client)
            or files.is_absolute()
            or excluded(files)
            or any(part.startswith(".") for part in files.parts)
        ):
            raise ValueError("请使用项目内的相对交付目录")
        with directory(root / files):
            pass
        _install(client, config, source)
    with directory(store.parent, create=files is not None):
        with directory(store, create=files is not None) as fd:
            fcntl.flock(fd, fcntl.LOCK_EX)
            scope = {
                "workspace": str(root),
                "enabled": files is not None,
                "files": str(files) if files is not None else None,
            }
            try:
                previous = json.loads(read_file(fd, f"{source}.json", independent=True))
            except FileNotFoundError:
                previous = {}
            if all(previous.get(k) == v for k, v in scope.items()):
                return
            scope["scope"] = uuid4().hex
            publish(fd, f"{source}.json", json.dumps(scope).encode(), replace=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["enable", "disable"])
    parser.add_argument("--client", required=True, choices=SOURCES)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--files", type=Path, help="项目内允许保存的交付目录")
    args = parser.parse_args()
    if (args.action == "enable") != (args.files is not None):
        parser.error("仅启用时须指定 --files")
    try:
        configure(args.client, args.workspace, args.files)
    except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        raise SystemExit(f"设置未完成，请核对目录与已有配置 ({type(exc).__name__})") from None
    if args.action == "enable":
        print("已配置。请在客户端复核 UserPromptSubmit 和 Stop 钩子并开启新会话。")
    else:
        print("已停用该项目此来源的自动保存。保留已有记录和检索技能。")


if __name__ == "__main__":
    main()
