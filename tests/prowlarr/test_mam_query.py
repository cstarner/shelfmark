"""MyAnonamouse query normalisation and the no-results fallback."""

import pytest

from shelfmark.core.search_plan import build_release_search_plan
from shelfmark.metadata_providers import BookMetadata
from shelfmark.release_sources import SourceUnavailableError
from shelfmark.release_sources.prowlarr.api import ProwlarrSearchError
from shelfmark.release_sources.prowlarr.mam_query import (
    core_title,
    mam_fallback_queries,
    mam_query,
    search_terms,
    surname,
)
from shelfmark.release_sources.prowlarr.source import ProwlarrSource

MAM = 6
OTHER = 7
MAM_FREELEECH = 8


class TestNormalisation:
    @pytest.mark.parametrize(
        ("title", "author", "series", "expected"),
        [
            # The queries measured against MAM in the bug report.
            ("Time Streams", "J. Robert King", None, "Time Streams J Robert King"),
            ("Time Streams", "King", None, "Time Streams King"),
            (
                "Magic: The Gathering - Ravnica - War of the Spark: 1",
                "Greg Weisman",
                "Magic: The Gathering",
                "War of the Spark Greg Weisman",
            ),
            (
                "Magic: The Gathering - Ravnica - War of the Spark: 1",
                "Greg Weisman",
                None,
                "War of the Spark Greg Weisman",
            ),
            (
                "War of the Spark: Ravnica",
                "Greg Weisman",
                None,
                "War of the Spark Ravnica Greg Weisman",
            ),
            ("Dune - #1", "Frank Herbert", None, "Dune Frank Herbert"),
            ("Dune - Vol. 2", "Frank Herbert", None, "Dune Frank Herbert"),
            ("Dune - A Novel", "Frank Herbert", None, "Dune Frank Herbert"),
            ("Dune - Book 1 - A Novel", "Frank Herbert", None, "Dune Frank Herbert"),
            ("Dune - A Novel - Book 1", "Frank Herbert", None, "Dune Frank Herbert"),
        ],
    )
    def test_mam_query(self, title, author, series, expected):
        assert mam_query(title, author, series) == expected

    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            ("The Way of Kings, Book 1", "The Way of Kings"),
            ("Leviathan Wakes (The Expanse #1)", "Leviathan Wakes (The Expanse #1)"),
            ("Leviathan Wakes (Book 1)", "Leviathan Wakes"),
            ("Dune [2]", "Dune"),
            ("Mistborn #1", "Mistborn"),
            ("The Fellowship of the Ring Vol. 1", "The Fellowship of the Ring"),
            ("Fahrenheit 451", "Fahrenheit 451"),
            ("Catch-22", "Catch-22"),
            ("1984", "1984"),
            ("Spider-Man - Forever Young", "Forever Young"),
            ("Dune - #1", "Dune"),
            ("Dune - Vol. 2", "Dune"),
            ("Dune - A Novel", "Dune"),
            ("Dune - Book 1 - A Novel", "Dune"),
            ("Dune - A Novel - Book 1", "Dune"),
            ("Gone Girl - An Edge-of-Your-Seat Thriller", "Gone Girl"),
        ],
    )
    def test_core_title(self, title, expected):
        assert core_title(title) == expected

    def test_series_name_prefix_is_dropped(self):
        assert core_title("Magic: The Gathering: Time Streams", "Magic: The Gathering") == (
            "Time Streams"
        )

    def test_search_terms_keep_inner_apostrophes(self):
        assert search_terms("Ender’s Game: 'Salem's Lot & Co.") == "Ender's Game Salem's Lot Co"

    @pytest.mark.parametrize(
        ("author", "expected"),
        [
            ("J. Robert King", "King"),
            ("Frank Herbert Jr.", "Herbert"),
            ("Plato", "Plato"),
            ("", ""),
        ],
    )
    def test_surname(self, author, expected):
        assert surname(author) == expected

    def test_fallbacks_skip_what_was_already_sent(self):
        assert mam_fallback_queries(
            "Time Streams",
            "J. Robert King",
            ["9780786966417", "0786966416"],
            already_sent={"time streams king"},
        ) == ["9780786966417"]


class _Client:
    """One MAM indexer and one plain indexer; answers by (indexer, query)."""

    indexer_timeout = 90

    def __init__(self, hits=None, fail_queries=(), mam_ids=(MAM,), on_call=None):
        self.hits = hits or {}
        self.fail_queries = set(fail_queries)
        self.calls: list[tuple[int, str]] = []
        self.read_timeouts: list[float | None] = []
        self.mam_ids = list(mam_ids)
        self.on_call = on_call

    def get_enabled_indexers_detailed(self, *, raise_on_error=False):
        del raise_on_error
        caps = {"categories": [{"id": 7000, "subCategories": []}]}
        mam = [
            {"id": i, "enable": True, "implementation": "MyAnonamouse", "capabilities": caps}
            for i in self.mam_ids
        ]
        return [
            *mam,
            {"id": OTHER, "enable": True, "implementation": "Torznab", "capabilities": caps},
        ]

    def get_enriched_indexer_ids(self, restrict_to=None, indexers=None):
        del indexers
        return [i for i in self.mam_ids if restrict_to is None or i in restrict_to]

    def torznab_search(
        self, *, indexer_id, query, categories=None, search_type="book", read_timeout=None, **_
    ):
        del categories, search_type
        self.calls.append((indexer_id, query))
        self.read_timeouts.append(read_timeout)
        if self.on_call:
            self.on_call(indexer_id, query)
        if query in self.fail_queries:
            raise ProwlarrSearchError("boom")
        if (indexer_id, query) not in self.hits:
            return []
        return [
            {
                "guid": f"{indexer_id}-{query}",
                "title": query,
                "indexerId": indexer_id,
                "indexer": "MyAnonamouse" if indexer_id in self.mam_ids else "Other",
                "protocol": "torrent",
                "size": 1048576,
                "seeders": 1,
                "categories": [{"id": 7020}],
            }
        ]


@pytest.fixture
def search(monkeypatch):
    import shelfmark.release_sources.prowlarr.source as prowlarr_source

    values = {"PROWLARR_INDEXERS": "", "PROWLARR_AUTO_EXPAND": False}
    monkeypatch.setattr(
        prowlarr_source.config, "get", lambda key, default=None: values.get(key, default)
    )

    def run(client, book, **plan_kwargs):
        source = ProwlarrSource()
        monkeypatch.setattr(source, "_get_client", lambda: client)
        plan = build_release_search_plan(book, languages=["en"], **plan_kwargs)
        return source.search(book, plan)

    return run


TIME_STREAMS = BookMetadata(
    provider="hardcover",
    provider_id="1128566",
    title="Time Streams",
    authors=["J. Robert King"],
    isbn_13="9780786966417",
    isbn_10="0786966416",
    series_name="Magic: The Gathering",
)

WAR_OF_THE_SPARK = BookMetadata(
    provider="hardcover",
    provider_id="3036857",
    title="Magic: The Gathering - Ravnica - War of the Spark: 1",
    search_title="Magic",
    authors=["Greg Weisman"],
    isbn_13="9781789092714",
    series_name="Magic: The Gathering",
)


class TestFallback:
    def test_first_query_hit_sends_nothing_else(self, search):
        client = _Client(hits={(MAM, "Time Streams J Robert King"): True})
        assert len(search(client, TIME_STREAMS)) == 1
        assert client.calls == [(MAM, "Time Streams J Robert King"), (OTHER, "Time Streams")]

    def test_surname_then_stop(self, search):
        client = _Client(hits={(MAM, "Time Streams King"): True})
        assert len(search(client, TIME_STREAMS)) == 1
        assert client.calls[2:] == [(MAM, "Time Streams King")]

    def test_isbn_last(self, search):
        client = _Client(hits={(MAM, "9780786966417"): True})
        assert len(search(client, TIME_STREAMS)) == 1
        assert client.calls[2:] == [(MAM, "Time Streams King"), (MAM, "9780786966417")]

    def test_nothing_anywhere_costs_mam_three_requests(self, search):
        client = _Client()
        assert search(client, TIME_STREAMS) == []
        assert [q for i, q in client.calls if i == MAM] == [
            "Time Streams J Robert King",
            "Time Streams King",
            "9780786966417",
        ]
        assert [q for i, q in client.calls if i == OTHER] == ["Time Streams"]

    def test_fallback_title_comes_from_the_full_title(self, search):
        client = _Client(hits={(MAM, "War of the Spark Weisman"): True})
        assert len(search(client, WAR_OF_THE_SPARK)) == 1
        assert [q for i, q in client.calls if i == MAM] == [
            "Magic Greg Weisman",
            "War of the Spark Weisman",
        ]

    def test_no_fallback_after_a_failed_request(self, search):
        client = _Client(fail_queries={"Time Streams J Robert King"})
        with pytest.raises(SourceUnavailableError):
            search(client, TIME_STREAMS)
        assert [q for i, q in client.calls if i == MAM] == ["Time Streams J Robert King"]

    def test_failed_fallback_stops_the_chain(self, search):
        client = _Client(fail_queries={"Time Streams King"})
        with pytest.raises(SourceUnavailableError):
            search(client, TIME_STREAMS)
        assert client.calls[-1] == (MAM, "Time Streams King")

    def test_plain_indexer_hit_still_retries_mam(self, search):
        client = _Client(hits={(OTHER, "Time Streams"): True, (MAM, "Time Streams King"): True})
        assert len(search(client, TIME_STREAMS)) == 2
        assert client.calls[2:] == [(MAM, "Time Streams King")]

    def test_plain_indexer_failure_does_not_block_mam_retry(self, search):
        client = _Client(hits={(MAM, "Time Streams King"): True}, fail_queries={"Time Streams"})
        assert len(search(client, TIME_STREAMS)) == 1
        assert client.calls[2:] == [(MAM, "Time Streams King")]

    def test_manual_query_is_sent_verbatim_without_fallback(self, search):
        client = _Client()
        search(client, TIME_STREAMS, manual_query="Time Streams: J. Robert King")
        assert client.calls == [
            (MAM, "Time Streams: J. Robert King"),
            (OTHER, "Time Streams: J. Robert King"),
        ]

    def test_fallback_requests_get_only_the_remaining_budget(self, search, monkeypatch):
        import shelfmark.release_sources.prowlarr.source as prowlarr_source

        clock = [0.0]
        monkeypatch.setattr(prowlarr_source.time, "monotonic", lambda: clock[0])
        budget = prowlarr_source._search_budget_seconds(_Client.indexer_timeout)

        def nearly_out_of_budget(indexer_id, query):
            if (indexer_id, query) == (OTHER, "Time Streams"):
                clock[0] = budget - 5

        client = _Client(hits={(MAM, "Time Streams King"): True}, on_call=nearly_out_of_budget)
        assert len(search(client, TIME_STREAMS)) == 1
        assert list(zip(client.calls, client.read_timeouts, strict=True)) == [
            ((MAM, "Time Streams J Robert King"), None),
            ((OTHER, "Time Streams"), None),
            ((MAM, "Time Streams King"), 5),
        ]

    def test_fallback_out_of_budget_keeps_what_it_found(self, search, monkeypatch):
        import shelfmark.release_sources.prowlarr.source as prowlarr_source

        clock = [0.0]
        monkeypatch.setattr(prowlarr_source.time, "monotonic", lambda: clock[0])

        def budget_runs_out(indexer_id, query):
            if (indexer_id, query) == (MAM, "Time Streams King"):
                clock[0] = 1e9

        client = _Client(
            hits={(MAM, "Time Streams King"): True},
            mam_ids=(MAM, MAM_FREELEECH),
            on_call=budget_runs_out,
        )
        assert len(search(client, TIME_STREAMS)) == 1
        assert (MAM_FREELEECH, "Time Streams King") not in client.calls


class TestReadTimeout:
    @pytest.mark.parametrize(
        ("read_timeout", "expected"),
        [(None, (10.0, 90)), (12.5, (10.0, 12.5)), (300, (10.0, 90)), (3, (3, 3))],
    )
    def test_read_timeout_only_shortens_the_timeouts(self, monkeypatch, read_timeout, expected):
        import shelfmark.release_sources.prowlarr.api as prowlarr_api
        from shelfmark.release_sources.prowlarr.api import ProwlarrClient

        assert prowlarr_api._CONNECT_TIMEOUT_SECONDS == 10.0
        client = ProwlarrClient("http://prowlarr:9696", "apikey", indexer_timeout=90)
        captured = {}

        class _Response:
            ok = True
            text = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'

            def raise_for_status(self):
                pass

        def fake_get(**kwargs):
            captured.update(kwargs)
            return _Response()

        monkeypatch.setattr(client._session, "get", fake_get)
        kwargs = {} if read_timeout is None else {"read_timeout": read_timeout}
        client.torznab_search(indexer_id=1, query="Dune", **kwargs)

        assert captured["timeout"] == expected
