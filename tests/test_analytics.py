"""Tests for plato-room-analytics — metrics, trends, funnels, cohorts, anomalies and export."""
import json

import pytest

from plato_room_analytics import Metric, RoomAnalytics, Trend
from plato_room_analytics.analytics import (
    AnalyticsExporter,
    CohortAnalyzer,
    Funnel,
    ThresholdAnomalyDetector,
    TimeSeriesAggregator,
)


@pytest.fixture
def analytics():
    return RoomAnalytics()


def test_record_and_summary(analytics):
    analytics.record("tiles", 10)
    analytics.record("tiles", 20)
    summary = analytics.summary("tiles")
    assert summary["count"] == 2
    assert summary["min"] == 10
    assert summary["max"] == 20
    assert summary["avg"] == 15


def test_summary_of_unknown_metric(analytics):
    assert analytics.summary("nope") == {
        "name": "nope", "count": 0, "min": 0, "max": 0, "avg": 0, "trend": "stable"
    }


def test_summary_works_for_short_history():
    # Regression: trend() used to hand the raw Metric objects to sum(), which
    # raised TypeError for any metric with between 3 and 9 data points.
    a = RoomAnalytics()
    for i in range(4):
        a.record("tiles", i)
    assert a.summary("tiles")["count"] == 4
    assert a.summary("tiles")["trend"] == "stable"


def test_window_size_bounds_history():
    a = RoomAnalytics(window_size=3)
    for i in range(10):
        a.record("tiles", i)
    assert a.summary("tiles")["count"] == 3


def test_trend_of_short_history_is_stable(analytics):
    analytics.record("tiles", 1)
    analytics.record("tiles", 2)
    assert analytics.trend("tiles") is Trend.STABLE


def test_trend_rising(analytics):
    for i in range(10):
        analytics.record("tiles", i)
    assert analytics.trend("tiles") is Trend.RISING


def test_trend_falling(analytics):
    for i in reversed(range(10)):
        analytics.record("tiles", i)
    assert analytics.trend("tiles") is Trend.FALLING


def test_track_agent_counts_actions(analytics):
    analytics.track_agent("a1", action="create", tiles_created=2)
    analytics.track_agent("a1", action="read", tiles_accessed=5)
    assert analytics.top_agents()[0]["actions"] == 2


def test_top_agents_respects_limit(analytics):
    for i in range(5):
        analytics.track_agent(f"a{i}")
    assert len(analytics.top_agents(n=2)) == 2


def test_stats(analytics):
    analytics.record("tiles", 1)
    analytics.track_agent("a1")
    stats = analytics.stats
    assert stats["metrics_tracked"] == 1
    assert stats["total_datapoints"] == 1
    assert stats["agents_tracked"] == 1


def test_time_series_aggregate_hourly():
    metrics = [Metric(name="tiles", value=1, timestamp=3600.0),
               Metric(name="tiles", value=3, timestamp=3600.0),
               Metric(name="tiles", value=5, timestamp=7200.0)]
    agg = TimeSeriesAggregator(metrics).aggregate("hourly")
    assert agg[3600.0]["count"] == 2
    assert agg[3600.0]["sum"] == 4
    assert agg[3600.0]["avg"] == 2
    assert agg[7200.0]["count"] == 1


def test_time_series_to_list_has_iso_timestamps():
    metrics = [Metric(name="tiles", value=1, timestamp=3600.0)]
    rows = TimeSeriesAggregator(metrics).to_list("hourly")
    assert "timestamp" in rows[0]
    assert rows[0]["count"] == 1


def test_funnel_records_earlier_stages():
    funnel = Funnel(["view", "click", "buy"])
    funnel.record("a1", "click")
    analysis = funnel.analysis()
    assert analysis[0]["count"] == 1
    assert analysis[1]["count"] == 1
    assert analysis[2]["count"] == 0


def test_funnel_conversion_and_dropoff():
    funnel = Funnel(["view", "click"])
    funnel.record("a1", "view")
    funnel.record("a2", "view")
    funnel.record("a1", "click")
    analysis = funnel.analysis()
    assert analysis[0]["conversion_rate"] == 1.0
    assert analysis[1]["conversion_rate"] == 0.5
    assert analysis[1]["dropoff_rate"] == 0.5


def test_funnel_rejects_unknown_stage():
    funnel = Funnel(["view"])
    with pytest.raises(ValueError, match="Unknown stage"):
        funnel.record("a1", "nope")


def test_cohort_retention():
    cohort = CohortAnalyzer()
    join_ts = 1700000000.0
    cohort.register("a1", join_ts)
    cohort.record_activity("a1", join_ts)
    cohort.record_activity("a1", join_ts + 86400)
    retention = cohort.retention()
    assert len(retention) == 1
    (cohort_key, days), = retention.items()
    assert days[0] == 1
    assert days[1] == 1


def test_cohort_analysis_rows():
    cohort = CohortAnalyzer()
    join_ts = 1700000000.0
    cohort.register("a1", join_ts)
    cohort.record_activity("a1", join_ts)
    rows = cohort.analysis()
    assert rows[0]["active"] == 1
    assert rows[0]["retention_rate"] == 1.0


def test_anomaly_detector_flags_outlier():
    metrics = [Metric(name="tiles", value=10, timestamp=1.0) for _ in range(6)]
    metrics.append(Metric(name="tiles", value=1000, timestamp=2.0))
    anomalies = ThresholdAnomalyDetector().detect(metrics)
    assert len(anomalies) == 1
    assert anomalies[0].severity in ("warning", "critical")
    assert anomalies[0].value == 1000


def test_anomaly_detector_ignores_stable_series():
    metrics = [Metric(name="tiles", value=10, timestamp=float(i)) for i in range(6)]
    assert ThresholdAnomalyDetector().detect(metrics) == []


def test_anomaly_detector_handles_empty():
    assert ThresholdAnomalyDetector().detect([]) == []


def test_exporter_to_json():
    assert json.loads(AnalyticsExporter.to_json({"a": 1})) == {"a": 1}


def test_exporter_to_csv():
    csv_text = AnalyticsExporter.to_csv([{"a": 1, "b": 2}])
    assert csv_text.splitlines()[0] == "a,b"
    assert csv_text.splitlines()[1] == "1,2"


def test_exporter_to_csv_empty():
    assert AnalyticsExporter.to_csv([]) == ""


def test_export_metrics_json(analytics):
    analytics.record("tiles", 1)
    out = AnalyticsExporter.export_metrics(
        [Metric(name="tiles", value=1)], "json")
    assert json.loads(out)[0]["name"] == "tiles"


def test_export_summary(analytics):
    analytics.record("tiles", 1)
    rows = json.loads(AnalyticsExporter.export_summary(analytics, "json"))
    assert rows[0]["name"] == "tiles"
