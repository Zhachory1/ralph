"""Long-running agent activities heartbeat instead of timing out silently."""

import asyncio
import unittest

from ralph_control.activities import _await_with_heartbeats


class HeartbeatTests(unittest.TestCase):
    def test_slow_assignment_emits_periodic_heartbeats(self):
        beats = []

        async def slow():
            await asyncio.sleep(0.06)
            return {"commit": "abc"}

        async def run():
            return await _await_with_heartbeats(
                asyncio.create_task(slow()), {"step_id": "implement"},
                beats.append, interval=0.01,
            )

        result = asyncio.run(run())
        self.assertEqual(result, {"commit": "abc"})
        self.assertGreaterEqual(len(beats), 2)


if __name__ == "__main__":
    unittest.main()
