"""SQS consumer for background document/AI processing (runs as a separate ECS Fargate service).
Long-polls, dispatches to registered handlers, deletes on success; failures are retried by
SQS visibility timeout and land in the DLQ after maxReceiveCount."""
from __future__ import annotations

import logging

import app.services.documents  # noqa: F401  (registers handlers)
from app.adapters import queue
from app.config import get_settings

log = logging.getLogger("carestar.worker")


def main() -> None:
    import boto3

    s = get_settings()
    sqs = boto3.client("sqs", region_name=s.aws_region)
    while True:
        resp = sqs.receive_message(QueueUrl=s.sqs_queue_url, MaxNumberOfMessages=5, WaitTimeSeconds=20)
        for m in resp.get("Messages", []):
            try:
                queue.dispatch(m["Body"])
                sqs.delete_message(QueueUrl=s.sqs_queue_url, ReceiptHandle=m["ReceiptHandle"])
            except Exception:  # noqa: BLE001
                log.exception("job failed; will retry via visibility timeout")


if __name__ == "__main__":
    main()
