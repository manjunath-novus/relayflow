"""Bounded-cardinality CloudWatch EMF records written to stdout."""

import json
import logging
import sys
import time
from typing import Literal

Unit = Literal["Count", "Milliseconds"]
Metric = tuple[int | float, Unit]
Field = str | int | float | None
log = logging.getLogger("relayflow.metrics")
_environment = "development"


def configure(environment: str) -> None:
    """Install one raw JSON handler per service process."""
    global _environment
    _environment = environment
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def emit(service: str, event: str, metrics: dict[str, Metric], **fields: Field) -> None:
    """Only pass internally controlled fields; never request bodies or credentials."""
    payload = {
        **fields,
        "Service": service,
        "Environment": _environment,
        "event": event,
        **{name: value for name, (value, _) in metrics.items()},
        "_aws": {
            "Timestamp": int(time.time() * 1000),
            "CloudWatchMetrics": [
                {
                    "Namespace": "RelayFlow",
                    "Dimensions": [["Service", "Environment"]],
                    "Metrics": [
                        {"Name": name, "Unit": unit}
                        for name, (_, unit) in metrics.items()
                    ],
                }
            ],
        },
    }
    log.info(json.dumps(payload, separators=(",", ":"), allow_nan=False))
