"""A pinned receipt can be resumed without creating a second workflow."""

import asyncio
import unittest

from temporalio.exceptions import WorkflowAlreadyStartedError

from ralph_control.proof import _start_or_existing


class ExistingClient:
    async def start_workflow(self, *args, **kwargs):
        raise WorkflowAlreadyStartedError(kwargs["id"], args[0])


class NewClient:
    async def start_workflow(self, *args, **kwargs):
        class Handle:
            id = kwargs["id"]
        return Handle()


class IntakeTests(unittest.TestCase):
    def test_existing_workflow_id_is_reconciled_instead_of_erroring(self):
        result = asyncio.run(_start_or_existing(ExistingClient(), {"workflow_id": "w"}, "w"))
        self.assertEqual(result, "w")

    def test_new_workflow_returns_its_id(self):
        result = asyncio.run(_start_or_existing(NewClient(), {"workflow_id": "w"}, "w"))
        self.assertEqual(result, "w")


if __name__ == "__main__":
    unittest.main()
