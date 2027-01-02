"""Narrow Tuff MCP adapter for questions, answers, comments, and task context."""

import json
import ssl
import urllib.error
import urllib.request


class TuffError(RuntimeError):
    pass


class TuffClient:
    def __init__(self, base_url, token, cafile=None, timeout=15):
        if not base_url or not token:
            raise TuffError("Tuff base URL and token are required")
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.ssl_context = ssl.create_default_context(cafile=cafile) if cafile else ssl.create_default_context()

    def request_json(self, method, path, payload=None, token=None):
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
            headers={
                "Authorization": "Bearer " + (token or self.token),
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Origin": self.base_url,
                "X-API-Version": "1",
            },
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=self.ssl_context) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            raise TuffError(f"Tuff HTTP {error.code}") from None
        except urllib.error.URLError:
            raise TuffError("Tuff is unavailable") from None
        return self._decode(body) if body else {}

    def post_json(self, path, payload, token=None):
        return self.request_json("POST", path, payload, token=token)

    def put_json(self, path, payload, token=None):
        return self.request_json("PUT", path, payload, token=token)

    @staticmethod
    def _decode(body):
        content_type_marker = "data: "
        if body.lstrip().startswith(content_type_marker):
            for line in body.splitlines():
                if line.startswith(content_type_marker):
                    return json.loads(line[len(content_type_marker):])
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            raise TuffError("Tuff returned a non-JSON response") from None

    def call_tool(self, name, arguments):
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }
        response = self.post_json("/mcp", payload)
        if "error" in response:
            raise TuffError(f"Tuff MCP error for {name}")
        result = response.get("result", {})
        content = result.get("content") or []
        if result.get("isError") or not content or content[0].get("type") != "text":
            raise TuffError(f"Tuff MCP failed for {name}")
        text = content[0]["text"]
        if text.startswith("<user_content "):
            lines = text.splitlines()
            if len(lines) < 3 or lines[-1] != "</user_content>":
                raise TuffError("Tuff returned malformed MCP data")
            text = "\n".join(lines[1:-1])
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            raise TuffError("Tuff MCP returned non-JSON data") from None


class TuffAdapter:
    """Only explicit choices count; standing approvals are never created."""

    QUESTION_CHOICES = (
        ("Approve", "Deny"),
        ("Approve current plan", "Deny"),
    )
    STANDING_CHOICE_MARKERS = ("always", "standing", "forever", "approve all", "all future")

    def __init__(self, client, task_id, author_id):
        if not task_id or not isinstance(author_id, str) or not author_id:
            raise TuffError("a Tuff task and expected agent author are required")
        self.client = client
        self.task_id = task_id
        self.author_id = author_id

    @staticmethod
    def _has_line(comment, marker):
        body = comment.get("body") if isinstance(comment, dict) else None
        return isinstance(body, str) and marker in [line.strip() for line in body.splitlines()]

    def ask(self, question, marker, choices=("Approve", "Deny")):
        if not isinstance(marker, str) or not marker or "`" in marker:
            raise TuffError("question marker is required")
        if tuple(choices) not in self.QUESTION_CHOICES:
            raise TuffError("question choices must be explicit Approve and Deny")
        text = question + "\n\nAction reference: `" + marker + "`"
        made = self.client.call_tool("ask", {
            "task": self.task_id,
            "question": text,
            "choices": [{"label": label} for label in choices],
        })
        question_id = made.get("id")
        if not isinstance(question_id, str) or not question_id:
            raise TuffError("Tuff did not return a question id")
        return question_id

    def _comments(self):
        task = self.client.call_tool("read_task", {"task": self.task_id})
        comments = task.get("comments") if isinstance(task, dict) else None
        return comments if isinstance(comments, list) else []

    def find_comment(self, marker):
        """Find one exact event comment by this agent; fail closed on conflict."""
        line = "Event reference: `" + marker + "`"
        candidates = [comment for comment in self._comments() if self._has_line(comment, line)]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise TuffError("ambiguous event marker")
        comment = candidates[0]
        if (comment.get("author_id") != self.author_id or comment.get("copied")
                or comment.get("choices") or not isinstance(comment.get("id"), str)):
            raise TuffError("event marker is not this agent's plain comment")
        return comment["id"]

    def find_question(self, marker, choices, expected_question):
        """Recover only the exact card this agent would send for one marker."""
        labels = list(choices) if isinstance(choices, (list, tuple)) else None
        if tuple(labels or ()) not in self.QUESTION_CHOICES:
            raise TuffError("unexpected question choices")
        if not isinstance(expected_question, str) or not expected_question.strip():
            raise TuffError("expected question text is required")
        line = "Action reference: `" + marker + "`"
        expected_body = (expected_question.rstrip() + "\n\n" + line).strip()
        candidates = [comment for comment in self._comments() if self._has_line(comment, line)]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise TuffError("ambiguous question marker")
        comment = candidates[0]
        actual = comment.get("choices")
        actual_labels = [choice.get("label") for choice in actual] if isinstance(actual, list) else None
        body = comment.get("body") if isinstance(comment.get("body"), str) else ""
        if (comment.get("author_id") != self.author_id or comment.get("copied")
                or actual_labels != labels or not isinstance(comment.get("id"), str)
                or body.replace("\r\n", "\n").strip() != expected_body):
            raise TuffError("question marker is not the expected agent question")
        return comment["id"]

    @classmethod
    def _choice_labels(cls, marker, choices):
        if not isinstance(marker, str) or not marker or "`" in marker:
            raise TuffError("question marker is required")
        if not isinstance(choices, (list, tuple)) or not 2 <= len(choices) <= 8:
            raise TuffError("question must have 2 to 8 explicit choices")
        labels = []
        for choice in choices:
            if (not isinstance(choice, str) or not choice.strip() or choice != choice.strip()
                    or len(choice) > 120 or "\n" in choice or "\r" in choice or "`" in choice):
                raise TuffError("invalid question choice")
            if any(marker_word in choice.lower() for marker_word in cls.STANDING_CHOICE_MARKERS):
                raise TuffError("standing choices are not allowed")
            labels.append(choice)
        if len(set(labels)) != len(labels):
            raise TuffError("question choices must be unique")
        return tuple(labels)

    def ask_choice(self, question, marker, choices):
        labels = self._choice_labels(marker, choices)
        if not isinstance(question, str) or not question.strip() or len(question) > 2000:
            raise TuffError("question text is required")
        text = question.rstrip() + "\n\nQuestion reference: `" + marker + "`"
        made = self.client.call_tool("ask", {
            "task": self.task_id,
            "question": text,
            "choices": [{"label": label} for label in labels],
        })
        question_id = made.get("id")
        if not isinstance(question_id, str) or not question_id:
            raise TuffError("Tuff did not return a question id")
        return question_id

    def find_choice_question(self, marker, choices, expected_question):
        labels = self._choice_labels(marker, choices)
        if not isinstance(expected_question, str) or not expected_question.strip():
            raise TuffError("expected question text is required")
        line = "Question reference: `" + marker + "`"
        expected_body = (expected_question.rstrip() + "\n\n" + line).strip()
        candidates = [comment for comment in self._comments() if self._has_line(comment, line)]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise TuffError("ambiguous question marker")
        comment = candidates[0]
        actual = comment.get("choices")
        actual_labels = [choice.get("label") for choice in actual] if isinstance(actual, list) else None
        body = comment.get("body") if isinstance(comment.get("body"), str) else ""
        if (comment.get("author_id") != self.author_id or comment.get("copied")
                or actual_labels != list(labels) or not isinstance(comment.get("id"), str)
                or body.replace("\r\n", "\n").strip() != expected_body):
            raise TuffError("question marker is not the expected agent question")
        return comment["id"]

    def get_answer(self, question_id):
        return self.client.call_tool("get_answer", {"question_id": question_id, "wait_seconds": 0})

    def comment(self, body):
        made = self.client.call_tool("comment", {
            "object_type": "task",
            "object_id": self.task_id,
            "body": body,
        })
        return made.get("id")
