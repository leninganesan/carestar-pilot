"""Background work. `inline` runs jobs immediately (dev/tests). `sqs` enqueues to Amazon SQS
(with a DLQ configured on the queue) and `worker.py` consumes on ECS Fargate."""
from __future__ import annotations

import json
from collections.abc import Callable

from app.config import get_settings

_handlers: dict[str, Callable[[dict], None]] = {}


def handler(name: str):
    def deco(fn):
        _handlers[name] = fn
        return fn

    return deco


def enqueue(job: str, payload: dict) -> None:
    s = get_settings()
    if s.queue_backend == "sqs":
        import boto3

        boto3.client("sqs", region_name=s.aws_region).send_message(
            QueueUrl=s.sqs_queue_url, MessageBody=json.dumps({"job": job, "payload": payload})
        )
    else:
        _handlers[job](payload)


def dispatch(message_body: str) -> None:
    msg = json.loads(message_body)
    _handlers[msg["job"]](msg["payload"])
