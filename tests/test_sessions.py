import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent_history.recovery import resolve_version
from agent_history.sessions import MixedSessionError, parse_session


def jsonl(*records):
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records)


def event(kind, **fields):
    return {"type": "event_msg", "payload": {"type": kind, **fields}}


def message(role, text, **fields):
    kind = "input_text" if role == "user" else "output_text"
    return {"type": "response_item", "payload": {
        "type": "message", "role": role, "content": [{"type": kind, "text": text}], **fields,
    }}


def completed_reply(text):
    return event("item_completed", item={
        "type": "AgentMessage", "content": [{"type": "Text", "text": text}],
    })


def claude(role, uuid, content, **fields):
    return {"type": role, "sessionId": "s", "uuid": uuid,
            "message": {"role": role, "content": content, **fields}}


META = {"type": "session_meta", "payload": {"id": "s"}}


class SessionTests(unittest.TestCase):
    def test_synthetic_transcripts(self):
        for source in ("codex", "claude_code"):
            with self.subTest(source=source):
                example = ROOT / "examples" / f"{source}.jsonl.example"
                golden = ROOT / "examples" / f"{source}.expected.json"
                expected = json.loads(golden.read_text(encoding="utf-8"))
                original = example.read_bytes()
                for _ in range(2):
                    with example.open(encoding="utf-8") as lines:
                        self.assertEqual(parse_session(source, lines), expected)
                self.assertEqual(example.read_bytes(), original)

    def test_codex_repeated_words_survive_distinct_turns(self):
        raw = jsonl(
            META,
            {"type": "turn_context", "payload": {"turn_id": "first"}},
            event("user_message", message=" 继续 "),
            message("user", " 继续 "),
            message("assistant", "好。"),
            event("agent_message", message="好。"),
            {"type": "turn_context", "payload": {"turn_id": "second"}},
            message("user", " 继续 "),
            event("user_message", message=" 继续 "),
            event("agent_message", message="好。"),
            message("assistant", "好。"),
        )
        turns = parse_session("codex", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["question"], t["answer"]) for t in turns],
            [("first", " 继续 ", "好。"), ("second", " 继续 ", "好。")],
        )

    def test_missing_question_does_not_inherit_or_consume_a_tool_result(self):
        for source, raw, answer_id in (
            ("codex", jsonl(
                META, event("task_started", turn_id="one"),
                event("user_message", message="先问一件事"),
                event("task_complete", turn_id="one", last_agent_message="先答"),
                event("task_complete", turn_id="two", last_agent_message="缺题回复"),
            ), "two"),
            ("claude_code", jsonl(
                claude("user", "tool", [{"type": "tool_result", "content": "不能充当问题"}]),
                claude("assistant", "answer", "缺题回复"),
            ), "answer"),
        ):
            with self.subTest(source=source):
                turn = parse_session(source, raw)["turns"][-1]
                self.assertEqual(turn, {
                    "id": answer_id, "question": None, "answer": "缺题回复",
                    "issues": ["missing_question"], "references": [],
                })

    def test_codex_accepts_either_representation_and_ignores_injected_context(self):
        for question, answer in (
            (message("user", "原话"), event("agent_message", message="原答")),
            (event("user_message", message="原话"), message("assistant", "原答")),
        ):
            with self.subTest(question=question["type"]):
                raw = jsonl(
                    META, event("turn_started", turn_id="t"),
                    question,
                    message("user", "<environment_context>元数据</environment_context>"),
                    message("assistant", "进度", phase="commentary"),
                    answer, event("turn_complete", turn_id="t"),
                )
                self.assertEqual(parse_session("codex", raw)["turns"], [{
                    "id": "t", "question": "原话", "answer": "原答",
                    "references": [], "issues": [],
                }])

    def test_codex_isolated_event_cannot_replace_a_mirrored_reply_or_its_link(self):
        answer = "[原版](work/a.txt)"
        pair = [message("assistant", answer), completed_reply(answer)]
        for order in (pair, pair[::-1]):
            with self.subTest(first=order[0]["type"]):
                raw = jsonl(
                    META, event("task_started", turn_id="t"), message("user", "交付物呢？"),
                    *order, completed_reply("单独出现在事件中的另一段更长的文字，不是原版。"),
                    event("task_complete", turn_id="t"),
                )
                turn, = parse_session("codex", raw)["turns"]
                self.assertEqual(turn["answer"], answer)
                self.assertEqual(turn["references"], [{"role": "assistant", "ref": "work/a.txt"}])

    def test_codex_mirror_does_not_freeze_later_responses_or_completion(self):
        pair = [completed_reply("初稿"), message("assistant", "初稿")]
        for records, expected in (
            ([completed_reply("初稿"), completed_reply("交付")], "交付"),
            ([*pair, completed_reply("交付"), message("assistant", "交付"), completed_reply("迟到")], "交付"),
            ([*pair, message("assistant", "修订")], "修订"),
            ([*pair, event("task_complete", turn_id="t", last_agent_message="终稿")], "终稿"),
            ([*pair, event("turn_aborted", turn_id="t")], None),
            ([*pair, {"type": "response_item", "payload": {"type": "function_call"}},
              completed_reply("工具后的回答")], "工具后的回答"),
        ):
            with self.subTest(expected=expected):
                raw = jsonl(META, event("task_started", turn_id="t"), message("user", "问"), *records)
                turn, = parse_session("codex", raw)["turns"]
                self.assertEqual(turn["answer"], expected)

    def test_codex_final_answer_outranks_unphased_echo_and_partial_text(self):
        raw = jsonl(
            META,
            event("user_message", turn_id="first", message="提问"),
            message("assistant", "交付", phase="final_answer"),
            event("agent_message", message="滞后的进度"),
            event("user_message", turn_id="second", message="新问题"),
            event("agent_message", message="草稿"),
            message("assistant", "草稿", phase="commentary"),
            message("assistant", "一半", phase="partial_answer"),
            event("turn_aborted", turn_id="second"),
        )
        turns = parse_session("codex", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["answer"], t["issues"]) for t in turns],
            [("first", "交付", []), ("second", None, ["missing_answer"])],
        )

    def test_claude_main_conversation_preserves_two_identical_turns(self):
        raw = jsonl(
            claude("user", "u1", [{"type": "text", "text": "继续"}]),
            {**claude("user", "meta", "提示"), "isMeta": True},
            {**claude("user", "summary", "摘要"), "isCompactSummary": True},
            claude("assistant", "a1", "好的"),
            {**claude("assistant", "child", "子任务"), "isSidechain": True},
            {**claude("assistant", "agent", "团队消息"), "teamName": "team"},
            claude("user", "u2", "继续"),
            claude("assistant", "a2", "好的"),
        )
        turns = parse_session("claude_code", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["question"], t["answer"]) for t in turns],
            [("u1", "继续", "好的"), ("u2", "继续", "好的")],
        )

    def test_claude_interrupt_maps_a_resumed_reply_through_the_parent_chain(self):
        for marker in ("[Request interrupted by user]", "[Request interrupted by user for tool use]"):
            with self.subTest(marker=marker):
                raw = jsonl(
                    claude("user", "u", "交付物呢？"),
                    {**claude("assistant", "a", [{"type": "tool_use"}]), "parentUuid": "u"},
                    {**claude("user", "tool", [{"type": "tool_result"}]), "parentUuid": "a"},
                    {**claude("user", "i", [{"type": "text", "text": marker}]), "parentUuid": "tool"},
                    claude("user", "other", "另一个问题"),
                    {"type": "progress", "uuid": "p", "parentUuid": "i"},
                    {**claude("user", "meta", "提醒"), "parentUuid": "p", "isMeta": True},
                    {**claude("assistant", "a2", "已交付", id="m"), "parentUuid": "meta"},
                    {**claude("assistant", "a3", "[课件](work/a.txt)", id="m",
                              stop_reason="end_turn"), "parentUuid": "a2"},
                    {**claude("assistant", "a4", "另一个回答", id="n",
                              stop_reason="end_turn"), "parentUuid": "other"},
                )
                turns = parse_session("claude_code", raw)["turns"]
                self.assertEqual([(t["id"], t["question"], t["answer"]) for t in turns], [
                    ("u", "交付物呢？", "已交付\n[课件](work/a.txt)"),
                    ("other", "另一个问题", "另一个回答"),
                ])
                self.assertEqual(turns[0]["references"], [{"role": "assistant", "ref": "work/a.txt"}])

    def test_claude_task_notification_is_not_a_question_but_quoted_text_is(self):
        notification = "<task-notification>\n<task-id>1</task-id>\n</task-notification>"
        question = notification + "\n这条通知是什么意思？"
        raw = jsonl(
            claude("user", "q", "查一下任务状态"),
            {**claude("user", "n", notification), "parentUuid": "q"},
            {**claude("assistant", "a", "已完成", stop_reason="end_turn"), "parentUuid": "n"},
            claude("user", "q2", question),
        )
        turns = parse_session("claude_code", raw)["turns"]
        self.assertEqual([(t["question"], t["answer"]) for t in turns],
                         [("查一下任务状态", "已完成"), (question, None)])

    def test_claude_interrupted_tool_steps_are_not_deliveries(self):
        for last in (
            claude("assistant", "call", [{"type": "tool_use", "name": "Read"}]),
            claude("user", "result", [{"type": "tool_result", "content": "工具输出"}]),
            claude("assistant", "partial", "未写完", stop_reason="max_tokens"),
            claude("user", "notice", "[Request interrupted by user]"),
        ):
            with self.subTest(uuid=last["uuid"]):
                raw = jsonl(
                    claude("user", "u", "请给我课件。"),
                    claude("assistant", "progress", "[检查中](tmp/草稿.txt)", id="m"),
                    last,
                )
                self.assertEqual(parse_session("claude_code", raw)["turns"], [{
                    "id": "u", "question": "请给我课件。", "answer": None,
                    "references": [], "issues": ["missing_answer"],
                }])

    def test_claude_broken_parent_is_not_guessed_from_an_unrelated_question(self):
        question = "[Request interrupted by user] 这是什么意思？"
        raw = jsonl(
            claude("user", "u", question),
            {**claude("assistant", "a1", "父消息丢失", stop_reason="end_turn"),
             "parentUuid": "missing"},
            {**claude("assistant", "a2", "表示请求中断", stop_reason="end_turn"),
             "parentUuid": "u"},
        )
        orphan, question_turn = parse_session("claude_code", raw)["turns"]
        self.assertEqual(question_turn["question"], question)
        self.assertEqual(question_turn["answer"], "表示请求中断")
        self.assertEqual((orphan["id"], orphan["issues"]), ("a1", ["missing_question"]))

    def test_invalid_input_reports_location_without_echoing_raw_data(self):
        for source, raw, reason in (
            ("other", "", "unsupported source"),
            ("codex", jsonl(message("user", "原文")), "missing session ID"),
            ("codex", jsonl(META) + '\n\n{"content":"原文"', "line 3"),
            ("codex", jsonl(META, []), "line 2"),
            ("codex", jsonl(META, {"type": "response_item", "payload": None}), "line 2"),
            ("codex", jsonl(META, event("task_started", turn_id=["原文"])), "line 2"),
            ("claude_code", jsonl(claude("user", 123, "原文")), "line 1"),
            ("codex", jsonl(META, {"type": "session_meta", "payload": {"id": "s2"}}),
             "mixed session IDs"),
            ("claude_code", jsonl(claude("user", "u", "原文"),
                                  {**claude("assistant", "a", "回复"), "sessionId": "s2"}),
             "mixed session IDs"),
            ("claude_code", jsonl({"type": "user", "sessionId": "s"}), "line 1"),
            ("claude_code", jsonl(claude("user", "u", "原文"),
                                  {"type": "assistant", "sessionId": "s",
                                   "message": {"role": "user", "content": "原文"}}), "line 2"),
        ):
            with self.subTest(source=source, reason=reason):
                with self.assertRaisesRegex(ValueError, reason) as error:
                    parse_session(source, raw)
                self.assertNotIn("原文", str(error.exception))
                self.assertEqual(isinstance(error.exception, MixedSessionError),
                                 reason == "mixed session IDs")

    def test_codex_completed_items_and_a_late_native_id(self):
        raw = jsonl(
            META, message("user", "一问"),
            event("item_completed", turn_id="t", item={
                "type": "UserMessage", "content": [{"type": "text", "text": "一问"}],
            }),
            event("item_completed", turn_id="t", item={
                "type": "AgentMessage", "phase": "final_answer",
                "content": [{"type": "Text", "text": "一答"}],
            }),
            event("task_complete", turn_id="t"),
            event("item_completed", turn_id="t2", item={
                "type": "UserMessage", "content": [{"type": "text", "text": "二问"}],
            }),
            event("task_complete", turn_id="t2", last_agent_message="二答"),
        )
        turns = parse_session("codex", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["question"], t["answer"]) for t in turns],
            [("t", "一问", "一答"), ("t2", "二问", "二答")],
        )

    def test_codex_missing_boundaries_do_not_erase_unanswered_questions(self):
        raw = jsonl(
            META, message("user", "同一句话"), event("user_message", message="同一句话"),
            event("user_message", message="同一句话"), message("user", "同一句话"),
            event("agent_message", message="只回答了第二次"),
        )
        turns = parse_session("codex", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["question"], t["answer"]) for t in turns],
            [("line:2", "同一句话", None), ("line:4", "同一句话", "只回答了第二次")],
        )

    def test_claude_completed_answer_is_not_overwritten_by_orphan_reply(self):
        raw = jsonl(
            claude("user", "q1", "提问"),
            claude("assistant", "a1", "原答", id="m1", stop_reason="end_turn"),
            claude("user", "tool", [{"type": "tool_result", "content": "回传"}]),
            claude("assistant", "a2", "没有提问的回答", id="m2", stop_reason="end_turn"),
        )
        turns = parse_session("claude_code", raw)["turns"]
        self.assertEqual(
            [(t["id"], t["answer"], t["issues"]) for t in turns],
            [("q1", "原答", []), ("a2", "没有提问的回答", ["missing_question"])],
        )

    def test_codex_context_blocks_and_completion_fallback(self):
        rules = "# AGENTS.md instructions\n<INSTRUCTIONS>规则</INSTRUCTIONS>"
        env = "<environment_context>环境</environment_context>"
        for context in (
            message("user", rules + "\n" + env),
            {"type": "response_item", "payload": {"type": "message", "role": "user",
                "content": [{"type": "input_text", "text": s} for s in (rules, env)]}},
        ):
            raw = jsonl(
                META, event("task_started", turn_id="t"), context,
                event("agent_message", message="在处理"),
                event("task_complete", turn_id="t", last_agent_message="答复"),
                message("user", env + "\n这个字段是什么意思？"),
                message("assistant", "解释"),
            )
            first, second = parse_session("codex", raw)["turns"]
            self.assertEqual(first["issues"], ["missing_question"])
            self.assertEqual(first["answer"], "答复")
            self.assertEqual(second["question"], env + "\n这个字段是什么意思？")

    def test_references_are_inert_even_when_a_file_exists(self):
        text = "[课件](work/课件.txt) [外部](../课件.txt) [网站](HTTPS://example.org)"
        for source, raw in (
            ("codex", jsonl(META, event("user_message", message="课件呢？"),
                            message("assistant", text))),
            ("claude_code", jsonl(claude("user", "u", "课件呢？"),
                                  claude("assistant", "a", text))),
        ):
            with self.subTest(source=source):
                turn, = parse_session(source, raw)["turns"]
                self.assertEqual(turn["answer"], text)
                self.assertNotIn("bound_copy", turn)
                self.assertEqual(turn["references"], [
                    {"role": "assistant", "ref": "work/课件.txt"},
                    {"role": "assistant", "ref": "../课件.txt"},
                ])
                files = {"work/课件.txt": "后来覆盖的版本"}
                results = [
                    resolve_version({"id": turn["id"], "ref": r["ref"]}, files)
                    for r in turn["references"]
                ]
                self.assertEqual(
                    [(r["status"], r["saved_path"]) for r in results],
                    [("current_only", None), ("excluded", None)],
                )

    def test_stdin_command_prints_one_session_or_only_a_diagnostic(self):
        command = [sys.executable, "-B", "-m", "agent_history.sessions", "codex"]
        raw = (ROOT / "examples/codex.jsonl.example").read_bytes()
        expected = json.loads((ROOT / "examples/codex.expected.json").read_bytes())
        result = subprocess.run(command, cwd=ROOT, input=raw, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), expected)
        self.assertEqual(result.stderr, b"")

        bad = subprocess.run(command, cwd=ROOT, input=raw + b'\n{"private":', capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, b"")
        self.assertIn(b"invalid JSON", bad.stderr)
        self.assertNotIn(b"private", bad.stderr)

    def test_codex_incomplete_boundaries_preserve_previous_turn(self):
        for records, expected in (
            ([
                event("task_started"), message("user", "一"),
                event("task_started"), message("assistant", "二"),
            ], [("line:2", "一", None), ("line:4", None, "二")]),
            ([
                event("task_started"), {"type": "turn_context", "payload": {"turn_id": "t"}},
                message("user", "一"), message("assistant", "答"),
                event("task_complete", turn_id="t", last_agent_message="答"),
                event("task_complete", turn_id="t", last_agent_message="答"),
            ], [("t", "一", "答")]),
            ([
                message("user", "一"), message("assistant", "答"),
                event("user_message", turn_id="two", message="二"),
                message("assistant", "答二"),
            ], [("line:2", "一", "答"), ("two", "二", "答二")]),
            ([
                event("user_message", message="一"), message("user", "二"),
                message("assistant", "答二"),
            ], [("line:2", "一", None), ("line:3", "二", "答二")]),
        ):
            with self.subTest(expected=expected):
                turns = parse_session("codex", jsonl(META, *records))["turns"]
                self.assertEqual([(t["id"], t["question"], t["answer"]) for t in turns],
                                 expected)

    def test_codex_unfinished_tool_call_cannot_supply_the_final_answer(self):
        raw = jsonl(
            META, message("user", "提问"), message("assistant", "正在处理"),
            {"type": "response_item", "payload": {"type": "function_call", "name": "read"}},
        )
        turn, = parse_session("codex", raw)["turns"]
        self.assertIsNone(turn["answer"])
        self.assertEqual(turn["issues"], ["missing_answer"])
