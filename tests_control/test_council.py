"""Council fan-out output validation and read-only role checks."""

import asyncio
import unittest

from ralph_control.activities import _cleanup_failure
from ralph_control.agent_runner import WorkerError, parse_council_output
from ralph_control.plans import synthesize_plan, validate_plan
from ralph_control.workflows import (
    CouncilFailure, _drain_council_handles, _is_cleanup_unverified,
)


class CouncilTests(unittest.TestCase):
    def test_council_output_must_match_the_assigned_role(self):
        output = "role=reviewer\nfinding=No blocking findings.\n"
        result = parse_council_output(output, "reviewer", "Review the plan")
        self.assertEqual(result["role"], "reviewer")
        self.assertEqual(result["blocking"], False)
        with self.assertRaisesRegex(WorkerError, "invalid council output"):
            parse_council_output(output, "sre", "Review the plan")
        with self.assertRaisesRegex(WorkerError, "invalid council output"):
            parse_council_output("role=reviewer\n", "reviewer", "Review the plan")

    def test_failed_reviewer_cancels_and_drains_sibling_before_failure(self):
        events = []

        async def failing():
            await asyncio.sleep(0.01)
            raise RuntimeError("reviewer failed")

        async def slow():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                events.append("cancelled")
                await asyncio.sleep(0.02)
                events.append("drained")
                raise

        async def run():
            tasks = [asyncio.create_task(failing()), asyncio.create_task(slow())]
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles(tasks, wait_fn=asyncio.wait)
            return caught.exception

        error = asyncio.run(run())
        self.assertFalse(error.cleanup_unverified)
        self.assertEqual(events, ["cancelled", "drained"])

    def test_unverified_cleanup_is_reported_distinctly(self):
        async def failing():
            await asyncio.sleep(0.01)
            raise RuntimeError("reviewer failed")

        async def bad_cleanup():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                raise RuntimeError("container cleanup unverified: daemon unavailable")

        async def run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([
                    asyncio.create_task(failing()), asyncio.create_task(bad_cleanup()),
                ], wait_fn=asyncio.wait)
            return caught.exception

        self.assertTrue(asyncio.run(run()).cleanup_unverified)

    def test_timeout_without_cleanup_ack_is_pending_reconciliation(self):
        async def slow():
            await asyncio.sleep(10)

        async def run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([asyncio.create_task(slow())], wait_fn=asyncio.wait)
            return caught.exception

        # A normal task does not time out here; exercise timeout classification
        # directly and through a timeout-like failed reviewer task.
        async def timeout_failure():
            await asyncio.sleep(0.01)
            raise TimeoutError("activity timed out")

        async def failing_run():
            with self.assertRaises(CouncilFailure) as caught:
                await _drain_council_handles([asyncio.create_task(timeout_failure())], wait_fn=asyncio.wait)
            return caught.exception

        self.assertTrue(asyncio.run(failing_run()).cleanup_unverified)

    def test_cleanup_failure_is_non_retryable_typed_and_nested(self):
        failure = _cleanup_failure(WorkerError("container cleanup could not be verified"))
        self.assertEqual(failure.type, "CleanupUnverified")
        self.assertTrue(failure.non_retryable)
        inner = RuntimeError("worker container could not be stopped")
        outer = RuntimeError("activity failed")
        outer.__cause__ = inner
        self.assertTrue(_is_cleanup_unverified(outer))

    def test_valid_read_only_council_plan_passes(self):
        plan = synthesize_plan({
            "source": "tuff", "source_key": "task-council",
            "objective": "Design a small feature",
        })
        plan["steps"].insert(0, {
            "id": "review",
            "type": "council_review",
            "review_roles": ["reviewer", "sre"],
            "objective": "Review the design for risk and operability",
        })
        order = validate_plan(plan)
        self.assertEqual(set(order), {"review", "implement", "publish"})
        self.assertLess(order.index("implement"), order.index("publish"))
        from ralph_control.plans import ROLE_REGISTRY, template_plan
        self.assertTrue(ROLE_REGISTRY["researcher"]["read_only"])
        self.assertEqual(template_plan("investigation-spike", {"objective": "Investigate"})["steps"][0]["role"], "researcher")


if __name__ == "__main__":
    unittest.main()
