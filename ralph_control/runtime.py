"""Fixed local proof identifiers shared by workflow, workers, and CLI."""

TEMPORAL_ADDRESS = "127.0.0.1:7234"
TEMPORAL_NAMESPACE = "ralph-local"
TASK_QUEUE_CONTROL = "ralph-control"
TASK_QUEUE_AGENT = "ralph-agent"
TASK_QUEUE_GATE = "ralph-policy-gate"
AGENT_HEARTBEAT_SECONDS = 10
GATE_POLL_SECONDS = 1
