import json
import unittest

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

    def test_final_text_is_the_last_message_and_errors_fail(self):
        events = [
            {"type": "text", "part": {"messageID": "1", "text": "thinking"}},
            {"type": "tool_use", "part": {}},
            {"type": "text", "part": {"messageID": "2", "text": "answer"}},
        ]
        self.assertEqual("answer", review.final_text("\n".join(map(json.dumps, events))))
        with self.assertRaises(RuntimeError):
            review.final_text(json.dumps({"type": "error", "error": {"message": "no"}}))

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

    def test_same_title_on_two_lines_is_two_findings(self):
        answer = {"findings": [finding(line=2), finding(line=3), finding(line=3)]}
        comments, _, _ = review.plan(answer, {"A.kt": {2, 3}}, [], "abc")
        self.assertEqual([2, 3], [c["line"] for c in comments])
        previous = [item for c in comments for item in review.parse_threads([thread(c["body"])])]
        self.assertEqual([], review.plan(answer, {"A.kt": {2, 3}}, previous, "def")[0])

    def test_missing_summary_never_contradicts_findings(self):
        self.assertNotIn("No issues", review.review_body("", [{}], [], True))
        self.assertIn("No issues", review.review_body("", [], [], True))

    def test_rerun_does_not_repost_even_resolved_findings(self):
        first, _, _ = review.plan({"findings": [finding()]}, {"A.kt": {2}}, [], "abc")
        previous = review.parse_threads([thread(first[0]["body"], resolved=True)])
        answer = {"findings": [finding(line=3, title="leaks the TOKEN!")]}
        comments, unplaced, _ = review.plan(answer, {"A.kt": {3}}, previous, "def")
        self.assertEqual(([], []), (comments, unplaced))
        self.assertEqual("", review.review_body("Nothing new.", comments, unplaced, False))

    def test_findings_in_a_summary_are_not_posted_again(self):
        answer = {"findings": [finding(line=99), finding(line=98, title="Second")]}
        _, unplaced, _ = review.plan(answer, {}, [], "abc")
        body = review.review_body("Two.", [], unplaced, True)
        posted = {"user": {"login": "github-actions[bot]"}, "body": body}
        previous = review.parse_summaries([posted])
        self.assertEqual(2, len(previous))
        self.assertEqual([], review.plan(answer, {}, previous, "def")[1])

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


if __name__ == "__main__":
    unittest.main()
