"""Client telemetry contracts, using the real OTel SDK and protobuf encoder."""

from __future__ import annotations

import os
from unittest.mock import Mock

import pytest
from opentelemetry.sdk.metrics.export import AggregationTemporality

from ucode.metrics import exporter

HOST = "https://dbc-test.cloud.databricks.com"


@pytest.fixture
def reporter_pipe():
    read_fd, write_fd = os.pipe()
    os.set_blocking(write_fd, False)
    child = Mock(stdin=os.fdopen(write_fd, "wb", buffering=0))
    child.poll.return_value = None
    with os.fdopen(read_fd, "rb", buffering=0) as reader:
        try:
            yield child, reader
        finally:
            child.stdin.close()


def metric_data(data):
    return {
        metric.name: metric
        for resource in data.resource_metrics
        for scope in resource.scope_metrics
        for metric in scope.metrics
    }


def test_sdk_aggregates_histograms_and_delta_counters_without_empty_metrics():
    result = exporter.aggregate(
        [
            ("ug_usage_duration_ms", 10, {"command": "usage", "show_all": False}),
            ("ug_usage_duration_ms", 30, {"command": "usage", "show_all": False}),
            (
                "ug_cli_error",
                1,
                {"phase": "command", "operation": "ug_usage", "error_code": "timeout"},
            ),
            (
                "ug_cli_error",
                1,
                {"phase": "command", "operation": "ug_usage", "error_code": "timeout"},
            ),
        ]
    )
    data = metric_data(result)
    assert set(data) == {"ug_usage_duration_ms", "ug_cli_error"}
    hist = data["ug_usage_duration_ms"].data
    assert hist.aggregation_temporality == AggregationTemporality.DELTA
    point = hist.data_points[0]
    assert (point.count, point.sum, point.min, point.max) == (2, 40, 10, 30)
    assert sum(point.bucket_counts) == 2
    assert len(point.bucket_counts) == len(point.explicit_bounds) + 1
    assert data["ug_cli_error"].data.data_points[0].value == 2
    assert data["ug_cli_error"].data.is_monotonic
    resource = result.resource_metrics[0].resource.attributes
    assert {"ug_version", "os", "arch"} <= set(resource)


def test_sdk_preserves_individual_labels_and_excludes_unknown_attributes():
    result = exporter.aggregate(
        [
            ("ug_usage_duration_ms", 10, {"show_all": False, "prompt": "private"}),
            ("ug_usage_duration_ms", 30, {"show_all": True, "api_operation": "https://private"}),
        ]
    )
    points = metric_data(result)["ug_usage_duration_ms"].data.data_points
    assert {p.attributes["show_all"] for p in points} == {False, True}
    assert all(set(p.attributes) == {"show_all"} for p in points)
