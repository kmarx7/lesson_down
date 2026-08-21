"""Grouping range requests into logical streams."""

import pytest

from app.analyzer.models import MediaRequest
from app.analyzer.streams import KIND_UNKNOWN, MediaStream, StreamAggregator

HOST = "vod-adaptive-ak.vimeocdn.com"


def chunk(resource="51936d55-****.mp4", start=0, end=330751, size=None,
          content_type="video/mp4", total=48_000_000, host=HOST):
    """One observed range response for a stream."""
    return MediaRequest(
        host=host,
        resource_id=resource,
        extension=".mp4",
        content_type=content_type,
        status=206,
        method="GET",
        source="vimeo",
        content_length=size if size is not None else (end - start + 1),
        range_start=start,
        range_end=end,
        total_size=total,
    )


def sequence(resource, count, chunk_size):
    """`count` consecutive ranges of `chunk_size` bytes each."""
    return [
        chunk(resource=resource, start=i * chunk_size, end=(i + 1) * chunk_size - 1)
        for i in range(count)
    ]


class TestSameUuidGrouping:
    def test_repeated_requests_for_one_resource_collapse(self):
        aggregator = StreamAggregator()
        for request in sequence("51936d55-****.mp4", 12, 330_752):
            aggregator.add(request)

        assert len(aggregator) == 1
        assert aggregator.streams[0].observed_requests == 12

    def test_only_the_first_request_is_flagged_as_new(self):
        aggregator = StreamAggregator()
        flags = [aggregator.add(request)[1] for request in sequence("aaaa-****.mp4", 4, 1000)]
        assert flags == [True, False, False, False]

    def test_the_same_stream_object_is_returned_each_time(self):
        aggregator = StreamAggregator()
        first, _ = aggregator.add(chunk())
        second, _ = aggregator.add(chunk(start=1000, end=1999))
        assert first is second


class TestDifferentUuidGrouping:
    def test_two_resources_become_two_streams(self):
        aggregator = StreamAggregator()
        for request in sequence("51936d55-****.mp4", 12, 330_752):
            aggregator.add(request)
        for request in sequence("638e18fe-****.mp4", 12, 78_540):
            aggregator.add(request)

        assert len(aggregator) == 2
        assert {s.resource_id for s in aggregator.streams} == {
            "51936d55-****.mp4",
            "638e18fe-****.mp4",
        }

    def test_interleaved_requests_still_group_correctly(self):
        """Players fetch video and audio in parallel, not one file at a time."""
        aggregator = StreamAggregator()
        video = sequence("51936d55-****.mp4", 5, 300_000)
        audio = sequence("638e18fe-****.mp4", 5, 70_000)
        for pair in zip(video, audio):
            aggregator.add(pair[0])
            aggregator.add(pair[1])

        assert len(aggregator) == 2
        assert all(stream.observed_requests == 5 for stream in aggregator.streams)

    def test_same_resource_name_on_different_hosts_stays_separate(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk(host="a.example.com"))
        aggregator.add(chunk(host="b.example.com"))
        assert len(aggregator) == 2

    def test_streams_are_ordered_by_observed_bytes(self):
        aggregator = StreamAggregator()
        for request in sequence("small-****.m4a", 3, 10_000):
            aggregator.add(request)
        for request in sequence("large-****.mp4", 3, 900_000):
            aggregator.add(request)

        assert aggregator.streams[0].resource_id == "large-****.mp4"


class TestAverageSize:
    def test_average_of_equal_chunks(self):
        aggregator = StreamAggregator()
        for request in sequence("a-****.mp4", 12, 330_752):
            aggregator.add(request)
        assert aggregator.streams[0].average_chunk_size == 330_752

    def test_average_of_mixed_chunks(self):
        aggregator = StreamAggregator()
        for size in (100, 200, 300):
            aggregator.add(chunk(start=0, end=size - 1, size=size))
        assert aggregator.streams[0].average_chunk_size == 200

    def test_requests_without_a_known_size_do_not_skew_the_average(self):
        """A response with no length must not count as a zero-byte chunk."""
        aggregator = StreamAggregator()
        aggregator.add(chunk(start=0, end=999, size=1000))
        aggregator.add(
            MediaRequest(host=HOST, resource_id="51936d55-****.mp4", extension=".mp4",
                         content_type="video/mp4", status=200, method="GET", source="vimeo")
        )
        stream = aggregator.streams[0]

        assert stream.observed_requests == 2
        assert stream.sized_requests == 1
        assert stream.average_chunk_size == 1000

    def test_average_is_none_when_no_size_was_ever_known(self):
        aggregator = StreamAggregator()
        aggregator.add(
            MediaRequest(host=HOST, resource_id="x", extension=".mp4", content_type="video/mp4",
                         status=200, method="GET", source="vimeo")
        )
        assert aggregator.streams[0].average_chunk_size is None


class TestRangeAggregation:
    def test_min_and_max_span_every_request(self):
        aggregator = StreamAggregator()
        for request in sequence("a-****.mp4", 4, 1000):
            aggregator.add(request)
        stream = aggregator.streams[0]

        assert stream.range_min == 0
        assert stream.range_max == 3999
        assert stream.observed_span == 4000

    def test_out_of_order_requests_still_produce_the_right_span(self):
        """Seeking makes the player request ranges out of order."""
        aggregator = StreamAggregator()
        aggregator.add(chunk(start=9000, end=9999))
        aggregator.add(chunk(start=0, end=999))
        aggregator.add(chunk(start=5000, end=5999))
        stream = aggregator.streams[0]

        assert (stream.range_min, stream.range_max) == (0, 9999)

    def test_total_observed_bytes_counts_actual_data_not_the_span(self):
        """Seeking leaves gaps; observed bytes must not include them."""
        aggregator = StreamAggregator()
        aggregator.add(chunk(start=0, end=999))
        aggregator.add(chunk(start=9000, end=9999))
        stream = aggregator.streams[0]

        assert stream.total_observed_bytes == 2000
        assert stream.observed_span == 10000

    def test_declared_total_size_is_captured(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk(total=48_000_000))
        assert aggregator.streams[0].declared_total_size == 48_000_000

    def test_span_is_none_without_range_information(self):
        aggregator = StreamAggregator()
        aggregator.add(
            MediaRequest(host=HOST, resource_id="x", extension=".mp4", content_type="video/mp4",
                         status=200, method="GET", source="vimeo", content_length=10)
        )
        assert aggregator.streams[0].observed_span is None


class TestKindIsNotGuessed:
    def test_kind_is_unknown_even_for_video_mp4(self):
        """video/mp4 describes the container, not whether it holds a video track."""
        aggregator = StreamAggregator()
        aggregator.add(chunk(content_type="video/mp4"))
        assert aggregator.streams[0].kind == KIND_UNKNOWN

    def test_kind_is_unknown_for_every_content_type(self):
        for content_type in ("video/mp4", "audio/mp4", "application/dash+xml", ""):
            aggregator = StreamAggregator()
            aggregator.add(chunk(content_type=content_type))
            assert aggregator.streams[0].kind == "unknown"

    def test_kind_cannot_be_overwritten(self):
        stream = MediaStream(host=HOST, resource_id="x", extension=".mp4", source="vimeo")
        with pytest.raises(AttributeError):
            stream.kind = "video"


class TestContentTypes:
    def test_distinct_types_are_collected(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk(content_type="video/mp4"))
        aggregator.add(chunk(content_type="application/octet-stream"))
        assert set(aggregator.streams[0].content_types) == {
            "video/mp4",
            "application/octet-stream",
        }

    def test_most_frequent_type_comes_first(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk(content_type="application/octet-stream"))
        for _ in range(3):
            aggregator.add(chunk(content_type="video/mp4"))
        assert aggregator.streams[0].content_types[0] == "video/mp4"

    def test_blank_content_types_are_not_collected(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk(content_type=""))
        assert aggregator.streams[0].content_types == ()


class TestReport:
    def test_empty_report_states_zero_and_explains(self):
        report = StreamAggregator().report()
        assert "Detected Streams: 0" in report
        assert "재생" in report

    def test_report_matches_the_expected_shape(self):
        aggregator = StreamAggregator()
        for request in sequence("51936d55-****.mp4", 12, 330_752):
            aggregator.add(request)
        for request in sequence("638e18fe-****.mp4", 12, 78_540):
            aggregator.add(request)
        report = aggregator.report()

        assert "Detected Streams: 2" in report
        assert "Stream #1" in report and "Stream #2" in report
        assert "Type: UNKNOWN" in report
        assert "Requests: 12" in report
        assert "Average chunk: 323.0 KB" in report
        assert "Content-Type: video/mp4" in report

    def test_report_leaks_nothing(self):
        aggregator = StreamAggregator()
        aggregator.add(chunk())
        report = aggregator.report()

        assert "https://" not in report
        assert "pathsig" not in report
