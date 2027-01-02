import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import opencode_review as review

PATCH = "@@ -1,3 +1,3 @@\n a\n-b\n+c\n d\n@@ -10,0 +11,1 @@\n+e"


def thread(body, login="github-actions", resolved=False, replies=()):
    first = {"databaseId": 7, "body": body, "author": {"login": login}}
    return {"isResolved": resolved, "path": "A.kt", "comments": {"nodes": [first, *replies]}}


def finding(line=2, title="Leaks the token", path="A.kt"):
    return {"path": path, "line": line, "severity": "high", "title": title, "body": "Because."}


class ReviewTest(unittest.TestCase):
    def test_annotate_numbers_only_new_file_lines(self):
        text, lines = review.annotate(PATCH)
        self.assertEqual({1, 2, 3, 11}, lines)
        self.assertIn("L2   | +c", text)
        self.assertIn("     | -b", text)

    def test_answer_may_be_wrapped_in_prose_and_a_fence(self):
        text = 'Here {it} is:\n```json\n{"findings": [], "summary": "ok"}\n```'
        self.assertEqual("ok", review.parse_answer(text)["summary"])
        with self.assertRaises(ValueError):
            review.parse_answer("I found nothing.")

    def test_answer_with_any_malformed_finding_is_rejected(self):
        self.assertTrue(review.parse_answer(json.dumps({"findings": [finding()]})))
        no_body = {key: value for key, value in finding().items() if key != "body"}
        for bad in ("text", None, no_body, finding(title=" ")):
            with self.assertRaises(ValueError):
                review.parse_answer(json.dumps({"findings": [finding(), bad]}))

    def test_final_text_is_the_last_message_and_errors_fail(self):
        events = [
            {"type": "text", "part": {"messageID": "1", "text": "thinking"}},
            {"type": "tool_use", "part": {}},
            {"type": "text", "part": {"messageID": "2", "text": "answer"}},
        ]
        self.assertEqual("answer", review.final_text("\n".join(map(json.dumps, events))))
        with self.assertRaises(RuntimeError):
            review.final_text(json.dumps({"type": "error", "error": {"message": "no"}}))

    def test_error_lines_keep_only_safe_fields(self):
        error = {
            "type": "provider.auth",
            "status": 401,
            "message": "Bad key sk-123\n::error::x",
            "response": {"body": "private"},
        }
        events = [{"type": "text", "part": {"text": "private"}}, {"type": "error", "error": error}]
        lines = review.error_lines("not json\n" + "\n".join(map(json.dumps, events)), "sk-123")
        self.assertEqual(1, len(lines))
        self.assertNotIn("\n", lines[0])
        self.assertNotIn("sk-123", lines[0])
        self.assertNotIn("private", lines[0])
        self.assertIn('"status": "401"', lines[0])

    def test_error_lines_redact_other_likely_credentials(self):
        message = "Bearer abc.def and ?api_key=zzz&x=1 and sk-qqq"
        event = {"type": "error", "error": {"message": message}}
        line = review.error_lines(json.dumps(event), None)[0]
        for secret in ("abc.def", "zzz", "qqq"):
            self.assertNotIn(secret, line)
        self.assertIn("&x=1", line)

    def test_only_threads_started_by_the_review_are_tracked(self):
        marked = "x\n\n<!-- opencode-review:0123456789ab -->"
        for login in review.BOTS:
            self.assertEqual(1, len(review.parse_threads([thread(marked, login=login)])))
        self.assertEqual([], review.parse_threads([thread(marked, login="someone")]))
        self.assertEqual([], review.parse_threads([thread("no marker")]))

    def test_findings_on_changed_lines_become_comments(self):
        answer = {"findings": [finding(), finding(line=99, title="Elsewhere"), {"line": 1}]}
        comments, unplaced, replies = review.plan(answer, {"A.kt": {2}}, [], "abc")
        self.assertEqual(
            [("A.kt", 2, "RIGHT")], [(c["path"], c["line"], c["side"]) for c in comments]
        )
        self.assertEqual(1, len(unplaced))
        self.assertEqual([], replies)

    def test_rerun_does_not_repost_even_resolved_findings(self):
        first, _, _ = review.plan({"findings": [finding()]}, {"A.kt": {2}}, [], "abc")
        previous = review.parse_threads([thread(first[0]["body"], resolved=True)])
        answer = {"findings": [finding(line=3, title="leaks the TOKEN!")]}
        comments, unplaced, _ = review.plan(answer, {"A.kt": {3}}, previous, "def")
        self.assertEqual(([], []), (comments, unplaced))
        self.assertEqual("", review.review_body("Nothing new.", comments, unplaced, False))

    def test_one_answer_keeps_the_same_title_on_two_lines(self):
        answer = {"findings": [finding(), finding(), finding(line=3)]}
        comments, _, _ = review.plan(answer, {"A.kt": {2, 3}}, [], "abc")
        self.assertEqual([2, 3], [c["line"] for c in comments])

    def test_findings_in_a_summary_are_not_posted_again(self):
        answer = {"findings": [finding(line=99), finding(line=98, title="Second")]}
        _, unplaced, _ = review.plan(answer, {}, [], "abc")
        body = review.review_body("Two.", [], unplaced, True)
        posted = {"user": {"login": "github-actions[bot]"}, "body": body}
        previous = review.parse_summaries([posted])
        self.assertEqual(2, len(previous))
        self.assertEqual([], review.plan(answer, {}, previous, "def")[1])

    def test_a_missing_summary_does_not_claim_there_are_no_issues(self):
        self.assertNotIn("No issues", review.review_body("", [{}], [], False))
        self.assertIn("No issues found.", review.review_body("", [], [], True))

    def test_a_clean_review_counts_as_reviewed(self):
        body = review.review_body("No issues.", [], [], True)
        bot = {"user": {"login": "github-actions[bot]"}, "body": body}
        self.assertTrue(review.reviewed_before([bot]))
        person = {"user": {"login": "someone"}, "body": body}
        other = {"user": {"login": "github-actions[bot]"}, "body": "Lint results"}
        self.assertFalse(review.reviewed_before([person, other]))

    def test_fixed_findings_get_one_reply_while_unresolved(self):
        marked = "x\n\n<!-- opencode-review:0123456789ab -->"
        answer = {"findings": [], "previous": [{"id": 7, "status": "fixed"}]}
        open_thread = review.parse_threads([thread(marked)])
        self.assertEqual(1, len(review.plan(answer, {}, open_thread, "abcdef012")[2]))
        resolved = review.parse_threads([thread(marked, resolved=True)])
        self.assertEqual([], review.plan(answer, {}, resolved, "abc")[2])
        earlier = {
            "databaseId": 8,
            "body": review.FIXED_MARKER,
            "author": {"login": "github-actions"},
        }
        told = review.parse_threads([thread(marked, replies=[earlier])])
        self.assertEqual([], review.plan(answer, {}, told, "abc")[2])

    def test_a_long_review_body_fits_the_github_limit(self):
        body = review.review_body("x" * 70000, [], [], True)
        self.assertLessEqual(len(body), 65536)
        self.assertTrue(body.startswith(review.HEADING))

    def test_a_long_review_body_keeps_only_whole_findings(self):
        answer = {"findings": [finding(line=n, title=f"Finding {n}") for n in range(3)]}
        _, unplaced, _ = review.plan(answer, {}, [], "abc")
        unplaced[1] = "x" * 70000 + unplaced[1]
        body = review.review_body("", [], unplaced, True)
        self.assertLessEqual(len(body), 65536)
        self.assertEqual(2, len(review.MARKER.findall(body)))
        self.assertIn("Finding 2", body)
        self.assertIn("Findings left out for length: 1.", body)

    def test_a_malformed_previous_value_is_ignored(self):
        for value in ([{"id": [7], "status": "fixed"}], True, 1):
            answer = {"findings": [], "previous": value}
            self.assertEqual(([], [], []), review.plan(answer, {}, [], "a"))


class CommandTest(unittest.TestCase):
    """prepare and post against a fake GitHub API."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        previous_directory = os.getcwd()
        os.chdir(directory.name)
        self.addCleanup(os.chdir, previous_directory)
        self.posted = []
        self.reject_line_comments = False
        environment = {"GITHUB_REPOSITORY": "o/r", "PR_NUMBER": "1", "HEAD_SHA": "abcdef012"}
        for patcher in (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(review, "request", self.request),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self, path, payload=None):
        if path == "/graphql":
            page = {"pageInfo": {"hasNextPage": False}, "nodes": []}
            return {"data": {"repository": {"pullRequest": {"reviewThreads": page}}}}
        if payload is None:
            if "/files?" in path:
                return [{"filename": "A.kt", "status": "modified", "patch": PATCH}]
            return []
        if self.reject_line_comments and payload.get("comments"):
            raise urllib.error.HTTPError(path, 422, "Unprocessable", {}, io.BytesIO(b"bad line"))
        self.posted.append(payload)
        return {}

    def events(self):
        answer = json.dumps({"summary": "One.", "findings": [finding()]})
        event = {"type": "text", "part": {"messageID": "1", "text": answer}}
        Path("events.jsonl").write_text(json.dumps(event))
        return "events.jsonl"

    def test_prepare_writes_the_diff_and_previous_findings(self):
        review.prepare()
        self.assertIn("L2   | +c", Path(review.WORK, "diff.txt").read_text())
        self.assertEqual([], json.loads(Path(review.WORK, "previous.json").read_text()))

    def test_post_sends_line_comments(self):
        review.post(self.events())
        self.assertEqual([2], [c["line"] for c in self.posted[0]["comments"]])

    def test_post_keeps_findings_as_text_when_lines_are_rejected(self):
        self.reject_line_comments = True
        with mock.patch("sys.stderr", io.StringIO()):
            review.post(self.events())
        self.assertNotIn("comments", self.posted[0])
        self.assertIn("Leaks the token", self.posted[0]["body"])

    def test_errors_command_prints_each_error_or_says_there_is_none(self):
        script = review.__file__
        events = Path("events.jsonl")
        for text, expected in (
            ('{"type": "error", "error": {"status": 429}}', '{"status": "429"}'),
            ("", "no error event in the output"),
        ):
            events.write_text(text)
            result = subprocess.run(
                [sys.executable, script, "errors", str(events)],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(f"OpenCode error: {expected}\n", result.stdout)

    def test_check_fails_without_a_usable_answer(self):
        script = review.__file__
        command = [sys.executable, script, "check"]
        subprocess.run([*command, self.events()], check=True)
        Path("empty.jsonl").write_text("")
        result = subprocess.run([*command, "empty.jsonl"], capture_output=True)
        self.assertNotEqual(0, result.returncode)


if __name__ == "__main__":
    unittest.main()
