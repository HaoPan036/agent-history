"""Compare incremental index size and search results with a clean rebuild."""

import json
import random
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_history.catalog import search, sync


class GrowthTests(unittest.TestCase):
    def test_twenty_appends_keep_one_copy_of_each_turn_and_bound_disk_use(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            index, logs = root / "index", root / "logs"
            logs.mkdir()
            log = logs / "sample.jsonl"
            log.write_text('{"type":"session_meta","payload":{"id":"sample"}}\n', encoding="utf-8")
            rng = random.Random(1)
            for number in range(40):
                # Distinct trigrams exercise the text index even with a small input.
                answer = "".join(chr(rng.randrange(0x4E00, 0x9FFF)) for _ in range(180))
                with log.open("a", encoding="utf-8") as stream:
                    for kind, text in (("user_message", f"练习题{number}"), ("agent_message", answer)):
                        payload = {"type": kind, "turn_id": str(number), "message": text}
                        print(json.dumps({"type": "event_msg", "payload": payload}), file=stream)
                if number == 19:
                    sync(index, [("codex", logs)])
                elif number > 19:
                    sync(index, [])

            before = search(index, "练习题")
            self.assertEqual([hit["turn_id"] for hit in before], [str(i) for i in range(40)])
            self.assertEqual(search(index, "练习题39"), [before[-1]])
            self.assertEqual(search(index, "练习题10"), [before[10]])
            size = sum(path.stat().st_size for path in index.iterdir())
            sync(index, [], rebuild=True)
            self.assertEqual(search(index, "练习题"), before)
            rebuilt = sum(path.stat().st_size for path in index.iterdir())
            self.assertLessEqual(size, 1.6 * rebuilt)
