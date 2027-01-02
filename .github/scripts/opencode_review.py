#!/usr/bin/env python3
"""GitHub side of the OpenCode review. The model never sees the GitHub token.

prepare: writes the diff and the findings already posted into the checkout.
check:   fails unless the model answered, so that the workflow can try another model.
post:    turns the model's JSON answer into line comments on the pull request.
errors:  prints why OpenCode failed, for the job log.
"""

import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
WORK = ".opencode-review"
MARKER = re.compile(r"<!-- opencode-review:([0-9a-f]{12}) -->")
FIXED_MARKER = "<!-- opencode-review:fixed -->"
# GraphQL and REST spell the same bot differently.
BOTS = ("github-actions", "github-actions[bot]")
MAX_COMMENTS = 25
HEADING = "### OpenCode review"
# GitHub rejects a review body over 65,536 characters.
MAX_BODY = 65000
CREDENTIAL = re.compile(r"(?i)\b(bearer\s+|(?:api[_-]?key|token|secret|password)=|sk-)[^\s\"'&]+")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def request(path, payload=None):
    req = urllib.request.Request(
        path if path.startswith("http") else API + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={
            "Authorization": "Bearer " + os.environ["GITHUB_TOKEN"],
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req) as response:
        return json.load(response)


def pull():
    return os.environ["GITHUB_REPOSITORY"], int(os.environ["PR_NUMBER"])


def changed_files():
    repo, number = pull()
    return paged(f"/repos/{repo}/pulls/{number}/files")


def annotate(patch):
    """Returns the patch with new-file line numbers, and the set of those numbers."""
    out, lines, number = [], set(), 0
    for text in patch.split("\n"):
        hunk = HUNK.match(text)
        if hunk:
            number = int(hunk.group(1))
            out.append(text)
        elif text.startswith("-") or text.startswith("\\"):
            out.append(f"     | {text}")
        else:
            out.append(f"L{number:<4}| {text}")
            lines.add(number)
            number += 1
    return "\n".join(out), lines


THREADS = """
query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      reviewThreads(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          isResolved
          path
          comments(first: 30) { nodes { databaseId body author { login } } }
        }
      }
    }
  }
}
"""


def paged(path):
    items, page = [], 1
    while True:
        batch = request(f"{path}?per_page=100&page={page}")
        items += batch
        if len(batch) < 100:
            return items
        page += 1


def parse_summaries(reviews):
    """Findings that had no changed line live in review summaries, which have no thread."""
    found = []
    for item in reviews:
        if (item.get("user") or {}).get("login") not in BOTS:
            continue
        parts = MARKER.split(item.get("body") or "")
        # split() alternates text and fingerprint; each finding ends with its own marker.
        for text, mark in zip(parts[0::2], parts[1::2], strict=False):
            found.append(
                {
                    "id": None,
                    "fingerprint": mark,
                    "finding": text.strip(),
                    "resolved": False,
                    "marked_fixed": True,
                }
            )
    return found


def reviewed_before(reviews):
    """A clean review leaves no finding behind, so look for its heading."""
    return any(is_posted_review(item) for item in reviews)


def is_posted_review(item):
    login = (item.get("user") or {}).get("login")
    return login in BOTS and (item.get("body") or "").startswith(HEADING)


def previous_findings():
    repo, number = pull()
    summaries = parse_summaries(paged(f"/repos/{repo}/pulls/{number}/reviews"))
    owner, name = repo.split("/")
    found, cursor = [], None
    while True:
        reply = request(
            "/graphql",
            {
                "query": THREADS,
                "variables": {"owner": owner, "name": name, "number": number, "cursor": cursor},
            },
        )
        if reply.get("errors"):
            raise RuntimeError(f"Could not read review threads: {reply['errors']}")
        page = reply["data"]["repository"]["pullRequest"]["reviewThreads"]
        found += parse_threads(page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return found + summaries
        cursor = page["pageInfo"]["endCursor"]


def parse_threads(nodes):
    """Keeps the threads this review started. Other people's threads are left alone."""
    found = []
    for thread in nodes:
        comments = thread["comments"]["nodes"]
        if not comments:
            continue
        first, replies = comments[0], comments[1:]
        marker = MARKER.search(first["body"])
        if not marker or not is_bot(first):
            continue
        found.append(
            {
                "id": first["databaseId"],
                "fingerprint": marker.group(1),
                "path": thread["path"],
                "resolved": thread["isResolved"],
                "finding": MARKER.sub("", first["body"]).strip(),
                "replies": [c["body"] for c in replies if not is_bot(c)],
                "marked_fixed": any(is_bot(c) and FIXED_MARKER in c["body"] for c in replies),
            }
        )
    return found


def is_bot(comment):
    return (comment.get("author") or {}).get("login") in BOTS


def fingerprint(path, title):
    words = " ".join(re.findall(r"[a-z0-9]+", title.lower()))
    return hashlib.sha256(f"{path}\n{words}".encode()).hexdigest()[:12]


def is_finding(item):
    return isinstance(item, dict) and all(
        isinstance(item.get(key), str) and item[key].strip() for key in ("path", "title", "body")
    )


def parse_answer(text):
    """The model is asked for bare JSON, but may wrap it in prose or a code fence."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            value, _ = decoder.raw_decode(text, match.start())
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("findings"), list):
            # plan() skips what it cannot post, so reject it here and let the fallback model run.
            if not all(map(is_finding, value["findings"])):
                raise ValueError("The model returned a malformed finding")
            return value
    raise ValueError("The model did not return the expected JSON object")


def final_text(events):
    """The last message's text from `opencode run --format json` output."""
    messages = {}
    for line in events.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "error":
            raise RuntimeError(f"OpenCode reported an error: {event.get('error')}")
        if event.get("type") == "text":
            part = event["part"]
            messages.setdefault(part.get("messageID"), []).append(part.get("text", ""))
    if not messages:
        raise ValueError("OpenCode returned no text")
    return "".join(list(messages.values())[-1])


def error_lines(events, secret):
    """Only the type, status and message of each error. The rest of the events stays private."""
    found = []
    for line in events.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "error":
            continue
        error = event.get("error")
        if not isinstance(error, dict):
            error = {"message": error}
        fields = {key: str(error[key]) for key in ("type", "status", "message") if key in error}
        if secret:
            fields = {key: value.replace(secret, "***") for key, value in fields.items()}
        fields = {key: CREDENTIAL.sub(r"\1***", value) for key, value in fields.items()}
        # JSON keeps each error on one line, so its text cannot start a workflow command.
        found.append(json.dumps({key: value[:500] for key, value in fields.items()}))
    return found


def print_errors(events_path):
    with open(events_path) as source:
        found = error_lines(source.read(), os.environ.get("OPENCODE_API_KEY"))
    for line in found or ["no error event in the output"]:
        print(f"OpenCode error: {line}")


def read_answer(events_path):
    with open(events_path) as source:
        return parse_answer(final_text(source.read()))


def plan(answer, lines_by_path, previous, head):
    """Decides what to post: new line comments, findings without a line, and "fixed" replies."""
    seen = {item["fingerprint"] for item in previous}
    comments, unplaced, in_answer = [], [], set()
    for finding in answer["findings"]:
        try:
            path = str(finding["path"]).removeprefix("./")
            title = str(finding["title"]).strip()
            body = str(finding["body"]).strip()
        except (KeyError, TypeError):
            continue
        mark = fingerprint(path, title)
        # Across runs the line is ignored, because pushes move it. Within one answer, the same
        # title on two lines is two findings.
        place = (mark, str(finding.get("line")))
        if not title or mark in seen or place in in_answer:
            continue
        in_answer.add(place)
        severity = str(finding.get("severity", "")).strip().lower()
        label = f"**{severity.capitalize()}:** " if severity in ("high", "medium", "low") else ""
        text = f"{label}{title}\n\n{body}"
        line = finding.get("line")
        if (
            type(line) is int
            and line in lines_by_path.get(path, ())
            and len(comments) < MAX_COMMENTS
        ):
            comments.append(
                {
                    "path": path,
                    "line": line,
                    "side": "RIGHT",
                    "body": f"{text}\n\n<!-- opencode-review:{mark} -->",
                }
            )
        else:
            where = f"`{path}`" + (f" line {line}" if type(line) is int else "")
            unplaced.append(f"{where}: {text}\n\n<!-- opencode-review:{mark} -->")

    earlier = answer.get("previous")
    fixed_ids = {
        item.get("id")
        for item in (earlier if isinstance(earlier, list) else [])
        if isinstance(item, dict) and type(item.get("id")) is int and item.get("status") == "fixed"
    }
    replies = [
        (
            item["id"],
            f"This looks fixed as of {head[:7]}. Resolve the thread if you agree."
            f"\n\n{FIXED_MARKER}",
        )
        for item in previous
        if item["id"] is not None
        and item["id"] in fixed_ids
        and not item["resolved"]
        and not item["marked_fixed"]
    ]
    return comments, unplaced, replies


def review_body(summary, comments, unplaced, first_run):
    """Empty when a re-run has nothing new, so that it posts nothing."""
    if not (comments or unplaced or first_run):
        return ""
    fallback = "" if comments or unplaced else "No issues found."
    parts = [HEADING]
    if text := summary.strip() or fallback:
        parts.append(text)
    body = "\n\n".join(parts)[:MAX_BODY]
    if unplaced:
        body += "\n\nNot tied to a changed line:"
        left_out = 0
        # Only whole findings, so that every marker in the body is intact.
        for item in unplaced:
            if len(body) + len(item) + 2 > MAX_BODY:
                left_out += 1
            else:
                body += "\n\n" + item
        if left_out:
            body += f"\n\nFindings left out for length: {left_out}."
    return body


def prepare():
    os.makedirs(WORK, exist_ok=True)
    chunks = []
    for item in changed_files():
        header = f"=== {item['filename']} ({item['status']})"
        patch = item.get("patch")
        chunks.append(header + "\n" + (annotate(patch)[0] if patch else "(no text diff)"))
    with open(f"{WORK}/diff.txt", "w") as out:
        out.write("\n\n".join(chunks) + "\n")
    with open(f"{WORK}/previous.json", "w") as out:
        json.dump(previous_findings(), out, indent=1)


def post(events_path):
    repo, number = pull()
    head = os.environ["HEAD_SHA"]
    answer = read_answer(events_path)
    lines = {f["filename"]: annotate(f["patch"])[1] for f in changed_files() if f.get("patch")}
    previous = previous_findings()
    comments, unplaced, replies = plan(answer, lines, previous, head)

    first_run = not reviewed_before(paged(f"/repos/{repo}/pulls/{number}/reviews"))
    body = review_body(str(answer.get("summary") or ""), comments, unplaced, first_run)
    if body:
        review = {"commit_id": head, "event": "COMMENT", "body": body, "comments": comments}
        try:
            request(f"/repos/{repo}/pulls/{number}/reviews", review)
        except urllib.error.HTTPError as error:
            if error.code != 422 or not comments:
                raise
            # GitHub rejects the whole review for one bad line, so keep the findings as text.
            print(f"Line comments were rejected: {error.read().decode()}", file=sys.stderr)
            text = [f"`{c['path']}` line {c['line']}: {c['body']}" for c in comments]
            review = {
                "commit_id": head,
                "event": "COMMENT",
                "body": review_body(str(answer.get("summary") or ""), [], text + unplaced, True),
            }
            request(f"/repos/{repo}/pulls/{number}/reviews", review)
    for comment_id, text in replies:
        request(f"/repos/{repo}/pulls/{number}/comments/{comment_id}/replies", {"body": text})
    print(
        f"{len(comments)} line comments, {len(unplaced)} without a line, "
        f"{len(replies)} marked fixed"
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["prepare"]:
        prepare()
    elif len(sys.argv) == 3 and sys.argv[1] == "check":
        read_answer(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "post":
        post(sys.argv[2])
    elif len(sys.argv) == 3 and sys.argv[1] == "errors":
        print_errors(sys.argv[2])
    else:
        sys.exit(
            "usage: opencode_review.py prepare | check <events.jsonl> | "
            "post <events.jsonl> | errors <events.jsonl>"
        )
