"""The browser demo stays in sync with the Python sources it mirrors."""
import json
import shutil
import subprocess
import sys
import unittest

from helpers import REPO

sys.path.insert(0, str(REPO / "scripts"))
import build_demo  # noqa: E402
from agent_twin_lib import redact_secrets  # noqa: E402

SAMPLE = ("password=hunter2abc token sk-ant-abcdefghijklmnopqrstuvwxyz and "
          "AccountKey=abcdefghijklmnopqrstuvwx== plus api_key: $ENV_VAR stays")


class DemoTest(unittest.TestCase):
    def test_data_js_is_current(self):
        self.assertEqual((REPO / "demo" / "data.js").read_text(encoding="utf-8"), build_demo.build(),
                         "demo/data.js is stale: run python3 scripts/build_demo.py")

    def test_demo_data_is_fictional_and_complete(self):
        text = (REPO / "demo" / "data.js").read_text(encoding="utf-8")
        self.assertIn("fictional", text)
        for needle in ("behavior_brief.md", "quickTwinPrompt", "secretPatterns", "pairs"):
            self.assertIn(needle, text)

    def test_page_has_no_remote_resources(self):
        html = (REPO / "demo" / "index.html").read_text(encoding="utf-8")
        self.assertNotRegex(html, r"(src|href)=\"https?://")
        self.assertIn("default-src 'none'", html)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_js_redaction_matches_python(self):
        script = r"""
        global.window = {}; require(process.argv[1]); const D = window.TWIN_DEMO;
        let t = process.argv[2];
        D.secretPatterns.forEach(p => { const re = new RegExp(p.source, p.flags), tok = "[REDACTED:" + p.label + "]";
          t = t.replace(re, function () { const a = [...arguments]; if (p.group === 0) return tok;
            const before = a.slice(1, p.group).join(""); return before + tok + a[0].slice(before.length + a[p.group].length); }); });
        console.log(t);"""
        out = subprocess.run(["node", "-e", script, str(REPO / "demo" / "data.js"), SAMPLE],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stdout.strip(), redact_secrets(SAMPLE)[0])


if __name__ == "__main__":
    unittest.main()
