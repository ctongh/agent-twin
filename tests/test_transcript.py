import unittest

from helpers import ev  # noqa: F401  (sets sys.path)
from agent_twin_lib import clean_user_text, parse_transcript_lines, redact_secrets, truncate_turns


class ParseTranscriptTest(unittest.TestCase):
    def test_tool_results_do_not_split_a_reply(self):
        # Regression: the original parser treated tool_result events as new user
        # turns, fragmenting one reply into several turns with an empty `user`.
        lines = [
            ev("user", "幫我看一下這個 bug"),
            ev("assistant", [{"type": "text", "text": "我先讀檔案。"},
                             {"type": "tool_use", "id": "t1", "name": "Read", "input": {}}]),
            ev("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "file body"}]),
            ev("assistant", [{"type": "thinking", "thinking": "hmm"},
                             {"type": "text", "text": "找到了，是 off-by-one。"}]),
            ev("user", "謝謝"),
            ev("assistant", [{"type": "text", "text": "不客氣"}]),
        ]
        turns = parse_transcript_lines(lines)
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0]["user"], "幫我看一下這個 bug")
        self.assertEqual(turns[0]["model"], "我先讀檔案。\n\n找到了，是 off-by-one。")
        self.assertEqual([t["order"] for t in turns], [0, 1])
        self.assertNotIn("hmm", turns[0]["model"])

    def test_skips_sidechain_meta_and_garbage(self):
        lines = [
            "not json",
            "",
            '{"type": "summary", "summary": "x"}',
            ev("user", "subagent prompt", isSidechain=True),
            ev("assistant", [{"type": "text", "text": "subagent reply"}], isSidechain=True),
            ev("user", "Caveat: injected", isMeta=True),
            ev("user", "real question"),
            ev("assistant", [{"type": "text", "text": "real answer"}]),
        ]
        turns = parse_transcript_lines(lines)
        self.assertEqual(turns, [{"order": 0, "user": "real question", "model": "real answer"}])

    def test_harness_wrappers_are_stripped(self):
        raw = ("<command-name>/save_session</command-name>"
               "<command-message>save_session</command-message><command-args></command-args>")
        self.assertEqual(clean_user_text(raw), "/save_session")
        self.assertEqual(clean_user_text("<local-command-stdout>ok</local-command-stdout>"), "")
        self.assertEqual(clean_user_text("hi<system-reminder>secret ctx</system-reminder>"), "hi")
        self.assertEqual(clean_user_text("[Request interrupted by user for tool use]"), "")

    def test_assistant_before_first_prompt_is_dropped(self):
        turns = parse_transcript_lines([ev("assistant", [{"type": "text", "text": "orphan"}])])
        self.assertEqual(turns, [])


class RedactTest(unittest.TestCase):
    def test_common_credentials(self):
        samples = {
            "sk-ant-api03-" + "a1" * 20: "ANTHROPIC_KEY",
            "ghp_" + "A" * 36: "GITHUB_TOKEN",
            "AKIAABCDEFGHIJKLMNOP": "AWS_ACCESS_KEY",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U": "JWT",
        }
        for secret, label in samples.items():
            out, n = redact_secrets("token is %s ok" % secret)
            self.assertEqual(n, 1, secret)
            self.assertIn("[REDACTED:%s]" % label, out)
            self.assertNotIn(secret, out)

    def test_assignment_keeps_the_key_name(self):
        out, n = redact_secrets('db password="hunter2hunter2" here')
        self.assertEqual(n, 1)
        self.assertIn('password="[REDACTED:SECRET_ASSIGNMENT]', out)

    def test_ordinary_prose_is_untouched(self):
        for text in ("I use sk-learn-tutorial-for-beginners daily",
                     "password = getPassword()",
                     "the password: is required",
                     "AccountKey 是 Azure 的設定"):
            out, n = redact_secrets(text)
            self.assertEqual((out, n), (text, 0), text)


class TruncateTest(unittest.TestCase):
    def test_user_text_is_lossless(self):
        turns = [{"order": i, "user": "u" * 100, "model": "m" * 5000} for i in range(10)]
        out, meta = truncate_turns(turns, budget=30_000)
        self.assertTrue(meta["truncation_applied"])
        self.assertEqual(meta["truncation_threshold"], 2000)
        self.assertTrue(all(t["user"] == "u" * 100 for t in out))
        self.assertTrue(all(t["model"].endswith("...[truncated]") for t in out))
        self.assertLessEqual(meta["total_chars"], 30_000)

    def test_second_threshold(self):
        turns = [{"order": i, "user": "u", "model": "m" * 5000} for i in range(10)]
        _, meta = truncate_turns(turns, budget=15_000)
        self.assertEqual(meta["truncation_threshold"], 1000)

    def test_small_input_untouched(self):
        turns = [{"order": 0, "user": "a", "model": "b"}]
        out, meta = truncate_turns(turns)
        self.assertIs(out, turns)
        self.assertFalse(meta["truncation_applied"])


if __name__ == "__main__":
    unittest.main()
