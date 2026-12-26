"""Replay synthetic Stop events through the installed command in a fresh HOME."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Demo:
    def __init__(self, base: Path):
        self.home = base.resolve() / "Home"
        self.work = base.resolve() / "Demo Project"
        self.home.mkdir(mode=0o700)
        self.work.mkdir(mode=0o700)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"}
        self.clients = {"codex": self.home / ".codex", "claude_code": self.home / ".claude"}
        self.logs = {
            "codex": self.clients["codex"] / "sessions/demo.jsonl",
            "claude_code": self.clients["claude_code"] / "projects/demo.jsonl",
        }
        self.log_id = "00000000-0000-4000-8000-000000000037"

    def run(self, *args, stdin="", ok=True):
        result = subprocess.run(
            args, input=stdin, env=self.env, cwd=self.work, capture_output=True, text=True, timeout=15
        )
        if (result.returncode == 0) != ok:
            raise RuntimeError(result.stderr or result.stdout)
        return result.stdout if ok else result.stderr

    def enable(self, source, files="."):
        self.run(
            sys.executable,
            "-IB",
            ROOT / "tools/install_skill.py",
            "enable",
            "--workspace",
            self.work,
            "--client",
            source,
            "--files",
            files,
        )
        self.logs[source].parent.mkdir(exist_ok=True)

    def config(self, source):
        return self.clients[source] / ("hooks.json" if source == "codex" else "settings.json")

    def call(self, *args, client="codex", ok=True):
        tool = self.clients[client] / "skills/agent-history/scripts/history.py"
        result = self.run(sys.executable, "-IB", tool, *args, ok=ok)
        return json.loads(result) if ok else result

    def emit(self, source, event):
        hook = json.loads(self.config(source).read_text())["hooks"][event["hook_event_name"]][-1][
            "hooks"
        ][0]
        return json.loads(self.run("/bin/sh", "-c", hook["command"], stdin=json.dumps(event)))

    def turn(self, source, number, question, answer):
        tid = f"turn-{number}"
        data = dict(session_id=self.log_id, cwd=str(self.work), transcript_path=str(self.logs[source]))
        data["turn_id" if source == "codex" else "prompt_id"] = tid
        result = self.emit(source, dict(data, hook_event_name="UserPromptSubmit", prompt=question))
        if result:
            raise RuntimeError("无法登记本轮提问")
        return dict(data, hook_event_name="Stop", last_assistant_message=answer, stop_hook_active=False)


def demo():
    with TemporaryDirectory() as base:
        project = Demo(Path(base))
        project.enable("codex")
        project.enable("claude_code")
        file = project.work / "分享会.txt"
        for i, day in enumerate(("周五", "周六"), 1):
            event = project.turn("codex", i, f"安排在{day}", f"[{day}版](分享会.txt)")
            file.write_text(day)
            if project.emit("codex", event):
                raise RuntimeError("Stop 未能确认本轮文件")
        (hit,) = project.call("find", "--files", "周五", client="claude_code")["results"]
        key = hit["files"][0]["delivery_id"]
        output = project.call("restore", key, "初稿.txt", client="claude_code")
        if Path(output["file"]).read_text() != "周五" or file.read_text() != "周六":
            raise RuntimeError("文件核对未通过")
        print("模拟 Stop 已自动保存两轮。从另一客户端的技能查回周五初稿，周六版未变。")


if __name__ == "__main__":
    demo()
