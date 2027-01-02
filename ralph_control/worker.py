"""Start one local Ralph control-plane worker role."""

import argparse
import asyncio
import os

from temporalio.client import Client
from temporalio.worker import Worker

from .activities import (
    append_tuff_comment_activity,
    execute_action_activity,
    finalize_activity,
    plan_request_activity,
    poll_action_activity,
    poll_human_question_activity,
    poll_plan_question_activity,
    prepare_action_activity,
    prepare_human_question_activity,
    prepare_plan_question_activity,
    record_artifact_activity,
    record_check_artifact_activity,
    record_council_artifact_activity,
    record_human_answer_artifact_activity,
    run_agent_activity,
    run_check_activity,
    run_council_activity,
)
from .runtime import (
    TASK_QUEUE_AGENT,
    TASK_QUEUE_CONTROL,
    TASK_QUEUE_GATE,
    TEMPORAL_ADDRESS,
    TEMPORAL_NAMESPACE,
)
from .workflows import GateWorkflow, RalphRunWorkflow


async def run(role):
    address = os.environ.get("RALPH_TEMPORAL_ADDRESS", TEMPORAL_ADDRESS)
    namespace = os.environ.get("RALPH_TEMPORAL_NAMESPACE", TEMPORAL_NAMESPACE)
    client = await Client.connect(address, namespace=namespace)
    if role == "control":
        queues = TASK_QUEUE_CONTROL
        workflows = [RalphRunWorkflow, GateWorkflow]
        activities = [
            plan_request_activity,
            prepare_plan_question_activity,
            poll_plan_question_activity,
            prepare_human_question_activity,
            poll_human_question_activity,
            record_human_answer_artifact_activity,
            append_tuff_comment_activity,
            record_artifact_activity,
            record_check_artifact_activity,
            record_council_artifact_activity,
            finalize_activity,
        ]
    elif role == "agent":
        queues = TASK_QUEUE_AGENT
        workflows = []
        activities = [run_agent_activity, run_check_activity, run_council_activity]
    elif role == "gate":
        queues = TASK_QUEUE_GATE
        workflows = []
        activities = [prepare_action_activity, poll_action_activity, execute_action_activity]
    else:
        raise SystemExit("role must be control, agent, or gate")
    worker = Worker(client, task_queue=queues, workflows=workflows, activities=activities)
    await worker.run()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--role", choices=("control", "agent", "gate"), required=True)
    args = parser.parse_args()
    try:
        asyncio.run(run(args.role))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
