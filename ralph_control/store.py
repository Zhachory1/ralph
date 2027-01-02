"""PostgreSQL projections and receipts for the Ralph control plane."""

from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .contracts import action_digest, action_question_marker, artifact_id_for, validate_action


MIGRATIONS = Path(__file__).with_name("migrations")


class StoreError(RuntimeError):
    pass


class Conflict(StoreError):
    pass


def _row(cursor):
    row = cursor.fetchone()
    if row is None:
        return None
    return dict(row)


class Store:
    def __init__(self, dsn):
        self.dsn = dsn

    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn, autocommit=False) as connection:
            with connection.cursor(row_factory=psycopg.rows.dict_row) as cursor:
                yield connection, cursor

    def migrate(self):
        with self.connection() as (connection, cursor):
            for path in sorted(MIGRATIONS.glob("*.sql")):
                cursor.execute(path.read_text(encoding="utf-8"))
            connection.commit()

    def health(self):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT 1 AS ok")
            return cursor.fetchone()["ok"] == 1

    def claim_request(self, request):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO requests
                    (receipt_key, workflow_id, source, source_key, requester, objective,
                     category, work_item_ref, plan_draft, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'received')
                ON CONFLICT (receipt_key) DO NOTHING
                RETURNING *
                """,
                (
                    request["receipt_key"],
                    request["workflow_id"],
                    request["source"],
                    request["source_key"],
                    request["requester"],
                    request["objective"],
                    request.get("category"),
                    request["work_item_ref"],
                    Jsonb(request["plan_draft"]) if request.get("plan_draft") is not None else None,
                ),
            )
            created = cursor.fetchone() is not None
            if not created:
                cursor.execute(
                    "SELECT * FROM requests WHERE receipt_key = %s OR workflow_id = %s",
                    (request["receipt_key"], request["workflow_id"]),
                )
                row = _row(cursor)
                if row is None:
                    raise Conflict("request receipt and workflow ID map to different rows")
                if row["workflow_id"] != request["workflow_id"]:
                    raise Conflict("workflow ID is already owned by another request")
                connection.commit()
                return False, row
            cursor.execute("SELECT * FROM requests WHERE receipt_key = %s", (request["receipt_key"],))
            row = _row(cursor)
            connection.commit()
            return True, row

    def get_request(self, workflow_id):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT * FROM requests WHERE workflow_id = %s", (workflow_id,))
            return _row(cursor)

    def set_request_status(self, workflow_id, status):
        with self.connection() as (connection, cursor):
            cursor.execute(
                "UPDATE requests SET status = %s, updated_at = now() WHERE workflow_id = %s RETURNING status",
                (status, workflow_id),
            )
            row = _row(cursor)
            if row is None:
                raise StoreError("request not found")
            connection.commit()
            return row["status"]

    def record_plan(self, run_id, plan, digest, origin, acceptance_required):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO plans
                    (run_id, plan_version, plan, plan_digest, origin, acceptance_required)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, plan_version) DO NOTHING
                RETURNING *
                """,
                (run_id, plan["plan_version"], Jsonb(plan), digest, origin, acceptance_required),
            )
            if cursor.fetchone() is None:
                cursor.execute(
                    "SELECT * FROM plans WHERE run_id = %s AND plan_version = %s",
                    (run_id, plan["plan_version"]),
                )
                existing = _row(cursor)
                if existing is None or existing["plan_digest"] != digest or existing["plan"] != plan:
                    raise Conflict("a different plan is already pinned at this version")
                connection.commit()
                return existing
            cursor.execute(
                "SELECT * FROM plans WHERE run_id = %s AND plan_version = %s",
                (run_id, plan["plan_version"]),
            )
            row = _row(cursor)
            connection.commit()
            return row

    def get_plan(self, run_id):
        with self.connection() as (_, cursor):
            cursor.execute(
                "SELECT * FROM plans WHERE run_id = %s ORDER BY plan_version DESC LIMIT 1",
                (run_id,),
            )
            return _row(cursor)

    def record_plan_question(self, question_id, question_marker, task_id, run_id, purpose, question, action_id=None):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO tuff_questions
                    (question_id, question_marker, task_id, run_id, purpose, action_id, question)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (question_id) DO NOTHING
                RETURNING question_id
                """,
                (question_id, question_marker, task_id, run_id, purpose, action_id, Jsonb(question)),
            )
            if cursor.fetchone() is None:
                cursor.execute("SELECT * FROM tuff_questions WHERE question_id = %s", (question_id,))
                existing = _row(cursor)
                if existing is None or existing["question_marker"] != question_marker:
                    raise Conflict("question ID is already bound to another marker")
            connection.commit()

    def find_question(self, question_marker):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT * FROM tuff_questions WHERE question_marker = %s", (question_marker,))
            return _row(cursor)

    def get_question(self, question_id):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT * FROM tuff_questions WHERE question_id = %s", (question_id,))
            return _row(cursor)

    def claim_event(self, operation_key, run_id, task_id, body):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO tuff_events (operation_key, run_id, task_id, body)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (operation_key) DO NOTHING
                RETURNING *
                """,
                (operation_key, run_id, task_id, body),
            )
            if cursor.fetchone() is None:
                cursor.execute("SELECT * FROM tuff_events WHERE operation_key = %s", (operation_key,))
                existing = _row(cursor)
                if existing is None or existing["run_id"] != run_id or existing["task_id"] != task_id:
                    raise Conflict("event key is already bound to another work item")
                connection.commit()
                return existing
            cursor.execute("SELECT * FROM tuff_events WHERE operation_key = %s", (operation_key,))
            row = _row(cursor)
            connection.commit()
            return row

    def claim_event_created(self, operation_key, run_id, task_id, body):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO tuff_events (operation_key, run_id, task_id, body)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (operation_key) DO NOTHING
                RETURNING *
                """,
                (operation_key, run_id, task_id, body),
            )
            row = _row(cursor)
            created = row is not None
            if not created:
                cursor.execute("SELECT * FROM tuff_events WHERE operation_key = %s", (operation_key,))
                row = _row(cursor)
                if (row is None or row["run_id"] != run_id or row["task_id"] != task_id
                        or row["body"] != body):
                    raise Conflict("event key is already bound to another event")
                connection.commit()
                return False, row
            cursor.execute("SELECT * FROM tuff_events WHERE operation_key = %s", (operation_key,))
            row = _row(cursor)
            connection.commit()
            return True, row

    def mark_event_sent(self, operation_key, comment_id):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE tuff_events SET state = 'sent', comment_id = COALESCE(comment_id, %s), updated_at = now()
                WHERE operation_key = %s RETURNING *
                """,
                (comment_id, operation_key),
            )
            row = _row(cursor)
            if row is None or row["comment_id"] != comment_id:
                raise Conflict("event comment ID mismatch")
            connection.commit()
            return row

    def accept_plan(self, run_id, plan_version, plan_digest_value, question_id, accepted_by):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE plans
                SET accepted_at = COALESCE(accepted_at, now()), accepted_by = COALESCE(accepted_by, %s),
                    acceptance_question_id = COALESCE(acceptance_question_id, %s)
                WHERE run_id = %s AND plan_version = %s AND plan_digest = %s
                RETURNING *
                """,
                (accepted_by, question_id, run_id, plan_version, plan_digest_value),
            )
            row = _row(cursor)
            if row is None:
                raise Conflict("plan changed before acceptance could be recorded")
            if row["acceptance_question_id"] != question_id:
                raise Conflict("plan is already accepted by another question")
            connection.commit()
            return row

    def record_artifact(self, run_id, step_id, kind, digest, uri, metadata=None):
        artifact_id = artifact_id_for(run_id, step_id, digest)
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO artifacts (artifact_id, run_id, step_id, kind, digest, uri, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, step_id, digest) DO NOTHING
                RETURNING *
                """,
                (artifact_id, run_id, step_id, kind, digest, uri, Jsonb(metadata or {})),
            )
            cursor.fetchone()
            cursor.execute(
                "SELECT * FROM artifacts WHERE run_id = %s AND step_id = %s AND digest = %s",
                (run_id, step_id, digest),
            )
            row = _row(cursor)
            connection.commit()
            return row

    def get_artifact_by_digest(self, run_id, digest):
        with self.connection() as (_, cursor):
            cursor.execute(
                "SELECT * FROM artifacts WHERE run_id = %s AND digest = %s ORDER BY created_at LIMIT 1",
                (run_id, digest),
            )
            return _row(cursor)

    def create_action(self, descriptor, destination, destination_digest_value):
        validate_action(descriptor)
        if (not isinstance(destination, dict) or not isinstance(destination_digest_value, str)
                or len(destination_digest_value) != 64):
            raise StoreError("action destination binding is required")
        digest = action_digest(descriptor)
        marker = action_question_marker(descriptor["action_id"], digest, destination_digest_value)
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO actions
                    (action_id, run_id, step_id, descriptor, descriptor_digest, state, question_marker,
                     destination, destination_digest)
                VALUES (%s, %s, %s, %s, %s, 'prepared', %s, %s, %s)
                ON CONFLICT (action_id) DO NOTHING
                RETURNING *
                """,
                (
                    descriptor["action_id"],
                    descriptor["run_id"],
                    descriptor["step_id"],
                    Jsonb(descriptor),
                    digest,
                    marker,
                    Jsonb(destination),
                    destination_digest_value,
                ),
            )
            cursor.fetchone()
            cursor.execute("SELECT * FROM actions WHERE action_id = %s", (descriptor["action_id"],))
            row = _row(cursor)
            if (row is None or row["descriptor_digest"] != digest or row["descriptor"] != descriptor
                    or row["destination_digest"] != destination_digest_value or row["destination"] != destination):
                connection.rollback()
                raise Conflict("action ID is already bound to another descriptor or destination")
            connection.commit()
            return row

    def get_action(self, action_id):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT * FROM actions WHERE action_id = %s", (action_id,))
            return _row(cursor)

    def set_action_question(self, action_id, question_id):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions
                SET question_id = COALESCE(question_id, %s),
                    state = CASE WHEN state IN ('prepared', 'asking') THEN 'asking' ELSE state END,
                    updated_at = now()
                WHERE action_id = %s AND (question_id IS NULL OR question_id = %s)
                RETURNING *
                """,
                (question_id, action_id, question_id),
            )
            row = _row(cursor)
            if row is None:
                existing = None
                cursor.execute("SELECT * FROM actions WHERE action_id = %s", (action_id,))
                existing = _row(cursor)
                if existing is None:
                    raise StoreError("action not found")
                raise Conflict("action already belongs to another question")
            connection.commit()
            return row

    def set_action_decision(self, action_id, state, decision=None, error=None):
        if state not in ("approved", "denied", "blocked"):
            raise StoreError("invalid decision state")
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions
                SET state = %s, decision = COALESCE(%s, decision), last_error = %s, updated_at = now()
                WHERE action_id = %s AND state = 'asking'
                RETURNING *
                """,
                (state, Jsonb(decision) if decision is not None else None, error, action_id),
            )
            row = _row(cursor)
            if row is None:
                connection.commit()
                return self.get_action(action_id)
            connection.commit()
            return row

    def mark_blocked(self, action_id, error, decision=None):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions
                SET state = 'blocked', decision = COALESCE(%s, decision), last_error = %s, updated_at = now()
                WHERE action_id = %s AND state <> 'succeeded'
                RETURNING *
                """,
                (Jsonb(decision) if decision is not None else None, error, action_id),
            )
            row = _row(cursor)
            if row is None:
                connection.commit()
                return self.get_action(action_id)
            connection.commit()
            return row

    def block_if_pre_publish(self, action_id, error, decision=None):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions
                SET state = 'blocked', decision = COALESCE(%s, decision),
                    last_error = %s, updated_at = now()
                WHERE action_id = %s AND state <> 'succeeded'
                  AND (state IN ('prepared', 'asking', 'approved')
                       OR (state = 'executing' AND execution_phase = 'claimed'))
                RETURNING *
                """,
                (Jsonb(decision) if decision is not None else None, error, action_id),
            )
            row = _row(cursor)
            connection.commit()
            return row

    def claim_execution(self, action_id, token):
        if not isinstance(token, str) or not token:
            raise StoreError("execution token is required")
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions
                SET state = 'executing', execution_token = %s, execution_phase = 'claimed',
                    attempts = attempts + 1, updated_at = now()
                WHERE action_id = %s
                  AND (state = 'approved' OR (state = 'executing' AND execution_phase = 'claimed'))
                RETURNING *
                """,
                (token, action_id),
            )
            row = _row(cursor)
            connection.commit()
            return row

    def mark_publishing(self, action_id, token):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions SET execution_phase = 'publishing', updated_at = now()
                WHERE action_id = %s AND state = 'executing' AND execution_token = %s
                  AND execution_phase = 'claimed'
                RETURNING *
                """,
                (action_id, token),
            )
            row = _row(cursor)
            connection.commit()
            return row

    def finish_action(self, action_id, state, token, result=None, error=None):
        if state not in ("outcome_unknown", "failed"):
            raise StoreError("invalid execution state")
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions SET state = %s, result = COALESCE(%s, result),
                    last_error = %s, updated_at = now()
                WHERE action_id = %s AND execution_token = %s AND state <> 'succeeded'
                RETURNING *
                """,
                (state, Jsonb(result) if result is not None else None, error, action_id, token),
            )
            row = _row(cursor)
            if row is None:
                connection.commit()
                return self.get_action(action_id)
            connection.commit()
            return row

    def finish_succeeded(self, action_id, result):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                UPDATE actions SET state = 'succeeded', result = %s,
                    last_error = NULL, updated_at = now()
                WHERE action_id = %s AND state <> 'succeeded'
                RETURNING *
                """,
                (Jsonb(result), action_id),
            )
            cursor.fetchone()
            cursor.execute("SELECT * FROM actions WHERE action_id = %s", (action_id,))
            row = _row(cursor)
            connection.commit()
            return row

    def record_receipt(self, receipt_key, action_id, remote_state, details=None):
        with self.connection() as (connection, cursor):
            cursor.execute(
                """
                INSERT INTO execution_receipts (receipt_key, action_id, remote_state, details)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (action_id) DO NOTHING
                RETURNING *
                """,
                (receipt_key, action_id, remote_state, Jsonb(details or {})),
            )
            cursor.fetchone()
            cursor.execute("SELECT * FROM execution_receipts WHERE action_id = %s", (action_id,))
            row = _row(cursor)
            if row is None or row["receipt_key"] != receipt_key:
                raise Conflict("receipt key mismatch")
            connection.commit()
            return row

    def get_receipt(self, action_id):
        with self.connection() as (_, cursor):
            cursor.execute("SELECT * FROM execution_receipts WHERE action_id = %s", (action_id,))
            return _row(cursor)
