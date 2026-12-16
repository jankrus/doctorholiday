#!/usr/bin/env python3
"""Tests of `apply_policy` in scripts/k8s-admission.sh: the retry while Kyverno's webhook is not reachable.

    python scripts/test_k8s_admission.py        (or: make test-admission-retry)

The function is cut out of the script between its BEGIN and END markers, so the text that runs in the
deploy is the text that is tested. `kubectl` is a stand-in that counts the calls, keeps what it was sent on
stdin and answers from a list; `sleep` is a no-op. Needs bash, otherwise standard library only.
"""

import os
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parent / "k8s-admission.sh"
WEBHOOK_ERROR = (
    'Error from server (InternalError): error when creating "STDIN": Internal error occurred: '
    'failed calling webhook "validate-policy.kyverno.svc": failed to call webhook: Post '
    '"https://kyverno-svc.kyverno.svc:443/policyvalidate?timeout=10s": dial tcp 10.96.139.82:443: '
    "connect: connection refused"
)
MANIFEST = "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: x\n"


def function_text() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    begin = text.index("# BEGIN apply_policy")
    end = text.index("# END apply_policy")
    return text[begin:end]


class ApplyPolicyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def run_apply(self, answers: list[tuple[int, str]]):
        """Runs apply_policy with a kubectl that answers `answers` in turn (the last one repeats)."""
        (self.dir / "answers").write_text(
            "\n".join(f"{code}\t{message}" for code, message in answers) + "\n", encoding="utf-8"
        )
        fake = self.dir / "fake-kubectl"
        fake.write_text(
            textwrap.dedent(
                f"""\
                #!/usr/bin/env bash
                dir="{self.dir.as_posix()}"
                n=$(( $(cat "$dir/calls" 2>/dev/null || echo 0) + 1 ))
                echo "$n" > "$dir/calls"
                cat > "$dir/stdin.$n"
                total=$(wc -l < "$dir/answers")
                line=$(sed -n "$(( n > total ? total : n ))p" "$dir/answers")
                code="${{line%%$'\\t'*}}"
                message="${{line#*$'\\t'}}"
                if [[ "$code" == 0 ]]; then echo "$message"; else echo "$message" >&2; fi
                exit "$code"
                """
            ),
            encoding="utf-8",
            newline="\n",
        )
        script = "set -uo pipefail\nsleep() { :; }\n" + f"kubectl=(bash '{fake.as_posix()}')\n" + function_text()
        script += 'printf "%s" "$MANIFEST" | apply_policy\nexit $?\n'
        result = subprocess.run(
            # The full path: on Windows a bare `bash` can be the one of WSL, which does not see these paths.
            [shutil.which("bash") or "bash", "-c", script],
            capture_output=True,
            text=True,
            env={"MANIFEST": MANIFEST, "PATH": os.environ["PATH"]},
            check=False,
        )
        calls = int((self.dir / "calls").read_text().strip()) if (self.dir / "calls").exists() else 0
        return result, calls

    def test_applies_once_when_the_webhook_answers(self):
        result, calls = self.run_apply([(0, "imagevalidatingpolicy/x created")])

        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, 1)
        self.assertIn("imagevalidatingpolicy/x created", result.stdout)

    def test_retries_while_the_webhook_refuses_and_then_succeeds(self):
        result, calls = self.run_apply([(1, WEBHOOK_ERROR), (1, WEBHOOK_ERROR), (0, "created")])

        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, 3)
        self.assertEqual(result.stderr.count("webhook is not reachable yet"), 2)
        self.assertIn("created", result.stdout)

    def test_sends_the_whole_manifest_on_every_attempt(self):
        _, calls = self.run_apply([(1, WEBHOOK_ERROR), (0, "created")])

        for attempt in range(1, calls + 1):
            self.assertEqual((self.dir / f"stdin.{attempt}").read_text(), MANIFEST)

    def test_stops_at_once_on_any_other_error_and_shows_it(self):
        error = 'Error from server (BadRequest): error validating data: unknown field "spec.foo"'
        result, calls = self.run_apply([(1, error)])

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, 1)
        self.assertIn("unknown field", result.stderr)
        self.assertNotIn("not reachable yet", result.stderr)

    def test_gives_up_after_30_attempts_and_shows_the_last_error(self):
        result, calls = self.run_apply([(1, WEBHOOK_ERROR)])

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls, 30)
        self.assertIn("connection refused", result.stderr)


class ScriptTest(unittest.TestCase):
    def test_both_policies_are_applied_through_the_retry(self):
        text = SCRIPT.read_text(encoding="utf-8")

        self.assertEqual(text.count("| apply_policy"), 2)
        # No policy bypasses it: the only other `apply` of a stream is inside the function.
        body = text.replace(function_text(), "")
        self.assertNotIn('apply --filename -', body)


if __name__ == "__main__":
    unittest.main()
