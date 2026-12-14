"""Daily picks, repeat prevention, publication recovery and midnight scheduling."""

from datetime import datetime, timedelta, timezone
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from musicmind.application import for_you
from musicmind.clients import daily_context
from musicmind.db.schema import init_all


NOW = datetime(2026, 12, 3, 0, 0, tzinfo=ZoneInfo("Europe/London"))


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "musicmind.db"
    with sqlite3.connect(path) as conn:
        init_all(conn)
        conn.executemany("""INSERT INTO tracks
            (rating_key,title,artist,album,play_count,user_rating,genre)
            VALUES (?,?,?,'Album',?,?,?)""",
            [(str(i), f"Song {i}", f"Artist {i % 5}", i * 2, 8 if i % 3 == 0 else 0, "soul")
             for i in range(1, 241)])
    return str(path)


@pytest.fixture
def context():
    return {"date": "Thursday, 03 December 2026", "timezone": "Europe/London",
            "news": [{"title": "A headline", "url": "https://bbc.co.uk/news/one"}],
            "events": [{"year": 1967, "text": "An event", "url": "https://en.wikipedia.org/wiki/Event"}],
            "unavailable": []}


def client_for(choices):
    client = Mock()
    client.chat.completions.create.return_value.choices = [
        SimpleNamespace(message=SimpleNamespace(content=json.dumps({"tracks": choices})))]
    return client


def choice(key, source=None):
    return {"rating_key": str(key), "reason": "A connection to this day in 1967.", "source_url": source}


def daily_choices(context):
    return [choice(1, context["news"][0]["url"]),
            choice(2, context["events"][0]["url"]),
            *[choice(i) for i in range(3, 31)]]


def payload(keys, day="2026-12-03"):
    return {"day": day, "timezone": "Europe/London", "context": {"unavailable": []},
            "tracks": [{"rating_key": str(k), "artist": f"Artist {k % 5}", "title": f"Song {k}",
                        "reason": "A reason", "source_url": None} for k in keys]}


@pytest.mark.parametrize("context_first", [False, True])
def test_context_picks_can_complete_a_playlist_with_personal_picks(context, context_first):
    pool = [{"rating_key": str(i), "artist": f"Artist {i}"} for i in range(1, 41)]
    full = daily_choices(context)
    duplicate = [*full[:-1], full[0]]
    uncited = [choice(i) for i in range(1, 31)]
    client = Mock()
    responses = (full[:2],) if context_first else (duplicate, uncited, full[:2])
    client.chat.completions.create.side_effect = [
        client_for(choices).chat.completions.create.return_value
        for choices in responses
    ]
    tracks, fallback, errors = for_you.select(
        pool, {}, context, client, SimpleNamespace(model="test"), context_first=context_first,
    )
    assert not fallback
    assert len(tracks) == len({track["rating_key"] for track in tracks}) == 30
    assert {track["source_url"] for track in tracks if track["source_url"]} == {
        context["news"][0]["url"], context["events"][0]["url"],
    }
    assert client.chat.completions.create.call_count == len(responses)
    assert [error["code"] for error in errors] == (
        [] if context_first else ["duplicate_track", "missing_context"]
    )


def run_daily(settings, *, now, plex, client, dry_run=False):
    from musicmind.application.daily import build
    from musicmind.clients.database import Database
    from musicmind.plex.history import collect_history

    def recommend(pool, profile, context):
        return for_you.select(pool, profile, context, client, settings)

    return build(Database(settings.db_path), settings, plex, collect_history,
                 for_you.fetch_context, recommend, for_you.publish_playlist).run(now, dry_run=dry_run)


def test_no_repeats_or_alternate_copies_in_next_day_pool(database):
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO tracks(rating_key,title,artist) VALUES ('copy','Song 1','Artist 1')")
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,NULL)",
                     ("2026-12-02", json.dumps(payload([1, 2, 3], "2026-12-02"))))
        pool, _ = for_you.candidates(conn, NOW)
    assert not {"1", "2", "3", "copy"} & {t["rating_key"] for t in pool}
    assert len({_identity(t) for t in pool}) == len(pool)


def _identity(track):
    return track["artist"].casefold(), track["title"].casefold()


def test_30_day_freshness_and_reuse_oldest_when_catalog_exhausted(database):
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,NULL)",
                     ("2026-11-15", json.dumps(payload(range(1, 211), "2026-11-15"))))
        pool, _ = for_you.candidates(conn, NOW)
        assert {t["rating_key"] for t in pool} == {str(k) for k in range(211, 241)}
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,NULL)",
                     ("2026-11-16", json.dumps(payload(range(211, 241), "2026-11-16"))))
        pool, _ = for_you.candidates(conn, NOW)
        assert {t["rating_key"] for t in pool[:30]} <= {str(k) for k in range(1, 211)}


def test_insufficient_fresh_tracks_fail_before_publication(database):
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM tracks WHERE CAST(rating_key AS INTEGER)>59")
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,NULL)",
                     ("2026-12-02", json.dumps(payload(range(1, 31), "2026-12-02"))))
        with pytest.raises(ValueError, match="Not enough"):
            for_you.candidates(conn, NOW)


def test_personal_profile_matches_unmapped_names_and_filters_plex_account(database):
    with sqlite3.connect(database) as conn:
        conn.executescript("""CREATE TABLE itunes_history(artist TEXT,title TEXT,rating_key TEXT,play_count INTEGER,last_played TEXT);
        """)
        stamp = int(datetime(2020, 12, 3, 14, tzinfo=timezone.utc).timestamp())
        conn.execute("INSERT INTO lastfm_scrobbles(timestamp,artist,title,rating_key) VALUES (?,'Artist 1','Song 1',NULL)", (stamp,))
        conn.execute("INSERT INTO plex_play_events VALUES ('server',2,'event',?,'2','Other person','Other')", (stamp,))
        conn.execute("INSERT INTO itunes_history VALUES ('Old favourite','Old',NULL,5000,'2010-12-03T12:00:00Z')")
        pool, profile = for_you.candidates(conn, NOW, account_id=1, server_id="server")
    assert "other person" not in profile["favourite_artists"]
    assert profile["favourite_artists"][0] == "old favourite"
    assert next(t for t in pool if t["rating_key"] == "1")["anniversary_plays"] == 1


@pytest.mark.parametrize("choices", [
    [choice(1)] * 30,
    [choice(i) for i in range(1, 30)],
    [*[choice(i) for i in range(1, 30)], choice("unknown")],
    [choice(1, "https://invented.example"), *[choice(i) for i in range(2, 31)]],
])
def test_model_cannot_introduce_unknown_duplicate_or_unsourced_picks(database, context, choices):
    with sqlite3.connect(database) as conn:
        pool, profile = for_you.candidates(conn, NOW)
    with pytest.raises(ValueError):
        for_you.choose_tracks(pool, profile, context, client_for(choices), "test-model")


def test_model_gets_taste_date_news_events_and_only_owned_candidates(database, context):
    with sqlite3.connect(database) as conn:
        pool, profile = for_you.candidates(conn, NOW)
    client = client_for(daily_choices(context))
    result = for_you.choose_tracks(pool, profile, context, client, "test-model")
    request = json.loads(client.chat.completions.create.call_args.kwargs["messages"][1]["content"])
    assert request["context"] == context
    assert request["taste"] == profile
    assert len(result) == 30
    response_format = client.chat.completions.create.call_args.kwargs["response_format"]
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    array = response_format["json_schema"]["schema"]["properties"]["tracks"]
    assert array["minItems"] == array["maxItems"] == 30
    assert set(array["items"]["properties"]["rating_key"]["enum"]) == {str(t["rating_key"]) for t in pool}
    assert set(array["items"]["properties"]["source_url"]["enum"]) == {
        None, context["news"][0]["url"], context["events"][0]["url"]}


@pytest.mark.parametrize("status", [None, 408, 409, 429, 500, 503])
def test_transient_openai_errors_retry_before_fallback(database, context, monkeypatch, status):
    import httpx
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    failure = (for_you.openai.APIConnectionError(request=request) if status is None
               else for_you.openai.APIStatusError("PRIVATE_PROVIDER_MESSAGE",
                    response=httpx.Response(status, request=request), body=None))
    monkeypatch.setattr(for_you.time, "sleep", Mock())
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    client = client_for(daily_choices(context))
    valid = client.chat.completions.create.return_value
    client.chat.completions.create.side_effect = [failure, failure, valid]
    result = run_daily(for_you.Settings(database), now=NOW, dry_run=True,
                               plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client)
    assert not result["fallback"]
    assert client.chat.completions.create.call_count == 3
    assert [call.args[0] for call in for_you.time.sleep.call_args_list] == [1, 2]


@pytest.mark.parametrize("status,code,attempts", [(401, None, 1), (400, None, 1),
                                                (429, "insufficient_quota", 1), (503, None, 3)])
def test_openai_retries_are_bounded_and_diagnostics_are_safe(database, context, monkeypatch, caplog,
                                                           status, code, attempts):
    import httpx
    request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    failure = for_you.openai.APIStatusError("PRIVATE_PROVIDER_MESSAGE",
        response=httpx.Response(status, request=request), body={"code": code})
    monkeypatch.setattr(for_you.time, "sleep", Mock())
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    client = Mock()
    client.chat.completions.create.side_effect = failure
    result = run_daily(for_you.Settings(database), now=NOW, dry_run=True,
                               plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client)
    assert result["fallback"]
    assert client.chat.completions.create.call_count == attempts
    assert result["selection_errors"][-1]["http_status"] == status
    assert "PRIVATE_PROVIDER_MESSAGE" not in caplog.text + json.dumps(result)


def test_available_news_and_history_must_both_be_used(database, context):
    with sqlite3.connect(database) as conn:
        pool, profile = for_you.candidates(conn, NOW)
    choices = daily_choices(context)
    choices[1] = choice(2)
    with pytest.raises(ValueError, match="Missing citations for events"):
        for_you.choose_tracks(pool, profile, context, client_for(choices), "test-model")
    choices[1] = choice(2, context["events"][0]["url"])
    choices[1]["reason"] = "A historical event happened today."
    with pytest.raises(ValueError, match="event year"):
        for_you.choose_tracks(pool, profile, context, client_for(choices), "test-model")


def test_compilations_do_not_become_a_favourite_artist(database):
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE tracks SET artist='Various Artists',play_count=999 WHERE rating_key='1'")
        _, profile = for_you.candidates(conn, NOW)
    assert "various artists" not in profile["favourite_artists"]


def test_events_sharing_a_url_accept_either_supplied_year(database, context):
    context["events"].append({**context["events"][0], "year": 1950})
    with sqlite3.connect(database) as conn:
        pool, profile = for_you.candidates(conn, NOW)
    # The reason cites 1967, which must not be overwritten by the second event.
    assert len(for_you.choose_tracks(pool, profile, context,
                                    client_for(daily_choices(context)), "test-model")) == 30


@pytest.mark.parametrize("content,code", [
    ("not JSON", "invalid_json"),
    ("null", "invalid_shape"),
    ('{"tracks":null}', "wrong_count"),
    (json.dumps({"tracks": [None] * 30}), "invalid_pick"),
    (json.dumps({"tracks": [{**choice(1), "source_url": []}] * 30}), "invalid_source"),
])
def test_bad_response_shapes_have_controlled_diagnostics(database, context, content, code):
    with sqlite3.connect(database) as conn:
        pool, profile = for_you.candidates(conn, NOW)
    client = client_for([])
    client.chat.completions.create.return_value.choices[0].message.content = content
    with pytest.raises(for_you.SelectionValidationError) as caught:
        for_you.choose_tracks(pool, profile, context, client, "test-model")
    assert caught.value.code == code


def test_context_discards_stale_and_future_news(monkeypatch):
    rss = b"""<rss><channel>
      <item><title>Fresh</title><link>https://bbc.co.uk/fresh</link><pubDate>Wed, 02 Dec 2026 23:00:00 GMT</pubDate></item>
      <item><title>Old</title><link>https://bbc.co.uk/old</link><pubDate>Sun, 29 Nov 2026 23:00:00 GMT</pubDate></item>
      <item><title>Future</title><link>https://bbc.co.uk/future</link><pubDate>Thu, 03 Dec 2026 12:00:00 GMT</pubDate></item>
    </channel></rss>"""
    response = Mock(content=rss)
    response.json.return_value = {"events": [{"year": 1960, "text": "Past event", "pages": [
        {"content_urls": {"desktop": {"page": "https://en.wikipedia.org/event"}}}]}]}
    get = Mock(return_value=response)
    monkeypatch.setattr(daily_context.requests, "get", get)
    result = for_you.fetch_context(NOW)
    assert [n["title"] for n in result["news"]] == ["Fresh"]
    assert result["events"][0]["year"] == 1960
    assert get.call_args_list[1].args[0].endswith("/12/03")
    assert result["unavailable"] == []


def test_feed_failure_is_explicit_and_not_invented(monkeypatch):
    monkeypatch.setattr(daily_context.requests, "get", Mock(side_effect=daily_context.requests.Timeout))
    result = for_you.fetch_context(NOW)
    assert result["news"] == result["events"] == []
    assert result["unavailable"] == ["current news", "historical events"]


def fake_plex(keys):
    plex = Mock(machineIdentifier="server")
    plex.library.section.return_value.key = 7
    plex.fetchItem.side_effect = lambda key: SimpleNamespace(ratingKey=key, type="track", librarySectionID=7)
    playlist = Mock(title="For You", smart=False, playlistType="audio")
    items = [SimpleNamespace(ratingKey=key) for key in keys]
    playlist.items.side_effect = lambda: list(items)
    playlist.addItems.side_effect = lambda new: items.extend(new)
    def remove(old):
        for track in old:
            items.remove(track)
    playlist.removeItems.side_effect = remove
    def move(track, after=None):
        item = next(t for t in items if t.ratingKey == track.ratingKey)
        items.remove(item)
        index = next(i + 1 for i, t in enumerate(items) if t.ratingKey == after.ratingKey) if after else 0
        items.insert(index, item)
    playlist.moveItem.side_effect = move
    plex.playlists.return_value = [playlist]
    return plex, playlist


def test_publish_preserves_playlist_and_converges_after_partial_update():
    plex, playlist = fake_plex([30, 2, 31, 1])
    for_you.publish_playlist(plex, payload(range(1, 31)), "Music")
    assert [t.ratingKey for t in playlist.items()] == list(range(1, 31))
    plex.createPlaylist.assert_not_called()
    playlist.delete.assert_not_called()
    moves = playlist.moveItem.call_count
    for_you.publish_playlist(plex, payload(range(1, 31)), "Music")
    assert len(playlist.items()) == 30
    assert playlist.moveItem.call_count == moves
    assert "2026-12-03" in playlist.editSummary.call_args.args[0]


def test_publish_rejects_an_order_update_that_plex_ignored():
    plex, playlist = fake_plex(list(range(30, 0, -1)))
    playlist.moveItem.side_effect = None
    with pytest.raises(RuntimeError, match="playlist order"):
        for_you.publish_playlist(plex, payload(range(1, 31)), "Music")
    playlist.editSummary.assert_not_called()


def test_missing_plex_track_does_not_modify_old_playlist():
    plex, playlist = fake_plex([4, 5, 6])
    plex.fetchItem.side_effect = [SimpleNamespace(type="track", librarySectionID=7), RuntimeError("offline")]
    with pytest.raises(RuntimeError):
        for_you.publish_playlist(plex, payload(range(1, 31)), "Music")
    playlist.addItems.assert_not_called()
    playlist.removeItems.assert_not_called()


def test_run_persists_pending_picks_and_retries_without_ai(database, context, monkeypatch):
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    publish = Mock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(for_you, "publish_playlist", publish)
    client = client_for(daily_choices(context))
    settings = for_you.Settings(database)
    plex = Mock(machineIdentifier="server", playlists=Mock(return_value=[]))
    with pytest.raises(RuntimeError):
        run_daily(settings, now=NOW, plex=plex, client=client)
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT status FROM for_you_runs").fetchone()[0] == "pending"
    publish.side_effect = None
    result = run_daily(settings, now=NOW, plex=plex, client=client)
    assert result["status"] == "completed"
    assert [t["rating_key"] for t in result["tracks"]] == [str(i) for i in range(1, 31)]
    assert client.chat.completions.create.call_count == 1
    plex, _ = fake_plex(range(1, 31))
    run_daily(settings, now=NOW, plex=plex, client=client)
    assert publish.call_count == 2


def test_dry_run_and_fallback_do_not_publish_or_consume_picks(database, context, monkeypatch):
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    publish = Mock()
    monkeypatch.setattr(for_you, "publish_playlist", publish)
    client = Mock()
    client.chat.completions.create.side_effect = RuntimeError("offline")
    result = run_daily(for_you.Settings(database), now=NOW, dry_run=True,
                               plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client)
    assert result["status"] == "preview"
    assert result["fallback"]
    assert len(result["tracks"]) == len({_identity(t) for t in result["tracks"]}) == 30
    assert "contextual selection was unavailable" in for_you.playlist_summary(result)
    publish.assert_not_called()
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM for_you_runs").fetchone()[0] == 0


def test_invalid_selection_retries_once_with_feedback(database, context, monkeypatch):
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    client = client_for(daily_choices(context))
    valid = client.chat.completions.create.return_value
    invalid = client_for([choice(1)] * 30).chat.completions.create.return_value
    client.chat.completions.create.side_effect = [invalid, valid]
    result = run_daily(for_you.Settings(database), now=NOW, dry_run=True,
                               plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client)
    assert not result["fallback"]
    assert len(result["tracks"]) == 30
    assert result["selection_errors"][0]["code"] == "duplicate_track"
    assert client.chat.completions.create.call_count == 2
    retry = client.chat.completions.create.call_args.kwargs["messages"][0]["content"]
    assert "Pick 2 repeats an earlier song" in retry


def test_failed_validation_is_saved_without_model_text_or_credentials(database, context, monkeypatch, caplog):
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    publish = Mock()
    monkeypatch.setattr(for_you, "publish_playlist", publish)
    secret = "PRIVATE_MODEL_TEXT_AND_TOKEN"
    choices = daily_choices(context)
    choices[0]["source_url"] = "https://example.test/?token=" + secret
    choices[0]["reason"] = secret
    client = client_for(choices)
    settings = for_you.Settings(database)
    result = run_daily(settings, now=NOW, plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client)
    assert result["fallback"]
    assert client.chat.completions.create.call_count == 2
    assert [e["code"] for e in result["selection_errors"]] == ["unknown_source", "unknown_source"]
    assert "Pick 1 cited an unknown source" in caplog.text
    assert secret not in caplog.text
    with sqlite3.connect(database) as conn:
        stored = conn.execute("SELECT payload FROM for_you_runs").fetchone()[0]
        assert secret not in stored
        assert json.loads(stored)["selection_errors"] == result["selection_errors"]
    # Reading a completed day still cannot regenerate picks or publish again.
    plex, _ = fake_plex([int(t["rating_key"]) for t in result["tracks"]])
    run_daily(settings, now=NOW, plex=plex, client=client)
    assert publish.call_count == 1
    assert client.chat.completions.create.call_count == 2


@pytest.mark.parametrize("status", ["pending", "completed"])
def test_old_three_song_run_is_replaced_with_30(database, context, monkeypatch, status):
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO for_you_runs VALUES (?,?,?,NULL)",
                     ("2026-12-03", status, json.dumps(payload([1, 2, 3]))))
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    monkeypatch.setattr(for_you, "publish_playlist", Mock())
    result = run_daily(for_you.Settings(database), now=NOW,
                               plex=Mock(machineIdentifier="server", playlists=Mock(return_value=[])), client=client_for(daily_choices(context)))
    assert len(result["tracks"]) == 30
    with sqlite3.connect(database) as conn:
        saved = json.loads(conn.execute("SELECT payload FROM for_you_runs").fetchone()[0])
        assert len(saved["tracks"]) == 30


def test_shared_lock_prevents_concurrent_generation(database):
    with for_you.daily_lock(database) as acquired:
        assert acquired
        result = run_daily(for_you.Settings(database), now=NOW, plex=Mock(), client=Mock())
        assert result["status"] == "busy"


def test_opening_artist_rotates_even_when_the_same_artists_return(database):
    previous = payload(range(1, 6), "2026-12-02")
    tracks = payload([6, 11, 7, 8, 9, 10])["tracks"]
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,NULL)",
                     (previous["day"], json.dumps(previous)))
        ordered = for_you.vary_opening_artists(conn, NOW.date().isoformat(), tracks)
    assert ordered[0]["artist"] != previous["tracks"][0]["artist"]
    assert len({t["artist"] for t in ordered[:5]}) == 5
    assert sorted(t["rating_key"] for t in ordered) == sorted(t["rating_key"] for t in tracks)


@pytest.mark.parametrize("played_during_selection", [False, True])
def test_played_mix_stays_in_plex(database, context, monkeypatch, played_during_selection):
    plex, playlist = fake_plex(range(31, 61))
    prior = NOW - timedelta(days=2)
    # A later Plex metadata edit must not hide a play since publication.
    playlist.updatedAt = NOW
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO for_you_runs VALUES (?,'completed',?,?)",
                     (prior.date().isoformat(), json.dumps(payload(range(31, 61))), prior.isoformat()))
    play = SimpleNamespace(type="track", ratingKey=31, viewedAt=prior + timedelta(hours=1))
    other = SimpleNamespace(type="track", ratingKey=99, viewedAt=NOW)
    older = SimpleNamespace(type="track", ratingKey=31, viewedAt=prior - timedelta(hours=1))
    plex.history.side_effect = [[other, older], [play]] if played_during_selection else [[play]]
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    client = client_for(daily_choices(context))
    result = run_daily(for_you.Settings(database, account_id=7), now=NOW, plex=plex, client=client)
    assert result == {"status": "listened", "day": NOW.date().isoformat()}
    assert plex.history.call_args.kwargs["accountID"] == 7
    assert plex.history.call_args.kwargs["mindate"] == prior - timedelta(seconds=1)
    assert client.chat.completions.create.call_count == int(played_during_selection)
    playlist.addItems.assert_not_called()
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM for_you_runs").fetchone()[0] == 1


def test_unplayed_mix_can_refresh_but_history_failure_preserves_it(database, context, monkeypatch):
    plex, playlist = fake_plex(range(31, 61))
    playlist.updatedAt = NOW - timedelta(days=1)
    plex.history.side_effect = ConnectionError("Plex history unavailable")
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    client = client_for(daily_choices(context))
    settings = for_you.Settings(database)
    with pytest.raises(ConnectionError):
        run_daily(settings, now=NOW, plex=plex, client=client)
    client.chat.completions.create.assert_not_called()
    playlist.addItems.assert_not_called()
    plex.history.side_effect = None
    plex.history.return_value = []
    assert run_daily(settings, now=NOW, plex=plex, client=client)["status"] == "completed"
    assert [t.ratingKey for t in playlist.items()] == list(range(1, 31))


@pytest.mark.parametrize("day,hours", [("2026-03-29", 23), ("2026-10-25", 25), ("2026-12-03", 24)])
def test_midnight_schedule_handles_daylight_saving(day, hours):
    now = datetime.fromisoformat(day).replace(tzinfo=ZoneInfo("Europe/London"))
    assert for_you.seconds_to_midnight(now) == hours * 3600


def test_one_play_only_defers_one_day_and_retries_are_idempotent(database, context, monkeypatch):
    plex, playlist = fake_plex(range(31, 61))
    playlist.updatedAt = NOW - timedelta(days=2)
    play = SimpleNamespace(type="track", ratingKey=31, viewedAt=NOW - timedelta(minutes=5))
    plex.history.return_value = [play]
    monkeypatch.setattr(for_you, "fetch_context", Mock(return_value=context))
    monkeypatch.setattr("musicmind.plex.history.collect_history", Mock())
    client = client_for(daily_choices(context))
    settings = for_you.Settings(database)
    for _ in range(2):
        assert run_daily(settings, now=NOW, plex=plex, client=client)["status"] == "listened"
    assert plex.history.call_count == 1
    client.chat.completions.create.assert_not_called()
    later = NOW + timedelta(days=1)
    assert run_daily(settings, now=later, plex=plex, client=client)["status"] == "completed"
    assert [t.ratingKey for t in playlist.items()] == list(range(1, 31))


def test_new_play_can_defer_another_day_without_preview_consuming_it(database):
    plex, playlist = fake_plex(range(31, 61))
    playlist.updatedAt = NOW - timedelta(days=2)
    settings = for_you.Settings(database)
    for day in (NOW, NOW + timedelta(days=1)):
        play = SimpleNamespace(type="track", ratingKey=31, viewedAt=day - timedelta(minutes=5))
        plex.history.return_value = [play]
        for preview in (True, False):
            result = run_daily(settings, now=day, plex=plex, client=Mock(), dry_run=preview)
            assert result["status"] == "listened"
    assert plex.history.call_count == 4
    playlist.addItems.assert_not_called()


@pytest.mark.parametrize("deleted", [False, True])
def test_completed_day_repairs_plex_from_saved_picks(database, deleted):
    plex, playlist = fake_plex(range(30, 0, -1))
    playlist.updatedAt = NOW
    plex.history.return_value = []
    if deleted:
        plex.playlists.return_value = []
        _, fresh = fake_plex(range(1, 31))
        plex.createPlaylist.return_value = fresh
    day = NOW.date().isoformat()
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO for_you_runs VALUES (?, 'completed', ?, ?)",
                     (day, json.dumps(payload(range(1, 31))), NOW.isoformat()))
    client = Mock()
    result = run_daily(for_you.Settings(database), now=NOW, plex=plex, client=client)
    assert result["status"] == "completed"
    client.chat.completions.create.assert_not_called()
    if deleted:
        plex.createPlaylist.assert_called_once()
    else:
        assert [t.ratingKey for t in playlist.items()] == list(range(1, 31))
