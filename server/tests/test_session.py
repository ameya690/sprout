"""End-to-end over the real WebSocket endpoint, with fake providers and fakeredis."""

from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.conftest import TOKEN, Conversation, Fakes, frames, silence, tone

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_rejects_bad_token(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        ws.send_json({"type": "session.start", "token": "nope", "child_id": "kid1"})
        assert ws.receive_json()["code"] == "unauthorized"
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4401


def test_rejects_missing_start(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        ws.send_json({"type": "text.input", "text": "hi"})
        assert ws.receive_json()["code"] == "bad_start"


def test_full_turn_streams_state_text_visemes_and_audio(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        ready = c.start()
        assert ready["sample_rate"] == 16_000 and ready["child_name"] is None

        c.say("hello there")
        end = c.until("tts.end")
        states = [m["state"] for m in c.rx.of("state")]
        assert states[:3] == ["listening", "thinking", "speaking"]

        segments = c.rx.of("tts.segment")
        assert segments and segments[0]["start_ms"] == 0
        assert all(s["visemes"] for s in segments)
        # Segment timing tiles the turn's audio exactly.
        for a, b in itertools.pairwise(segments):
            assert b["start_ms"] == pytest.approx(a["start_ms"] + a["duration_ms"], abs=0.2)
        audio_ms = len(c.rx.audio[1]) / 2 / 16_000 * 1000
        assert end["total_ms"] == pytest.approx(audio_ms, abs=1)

        # No playback.done: the server's fallback timer ends the turn once the
        # audio would have finished playing in real time.
        metrics = c.until("metrics.turn")
        for mark in ("llm_first_token", "first_phrase", "tts_first_audio", "first_audio_sent"):
            assert mark in metrics["marks"]


def test_playback_reports_complete_latency(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.say("hello")
        c.until("tts.segment")
        c.send({"type": "playback.started", "turn": 1, "delay_ms": 42.0})
        c.send({"type": "playback.progress", "turn": 1, "played_ms": 500.0})
        c.send({"type": "playback.done", "turn": 1})
        assert c.until("state", state="listening")["turn"] == 1
        marks = c.until("metrics.turn")["marks"]
        assert marks["client_play_delay"] == 42.0
        assert marks["e2e"] == pytest.approx(marks["first_audio_sent"] + 42.0)


def test_tools_write_memory_that_survives_sessions(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start("maya")
        c.turn("my name is Maya")
        assert "Hi Maya" in c.spoken(1)
        c.turn("I love dinosaurs")
        c.send({"type": "session.end"})

    profile = client.get("/v1/parent/children/maya", headers=AUTH).json()
    assert profile["profile"]["name"] == "Maya"
    assert profile["profile"]["interests"] == ["dinosaurs"]
    assert len(profile["summaries"]) == 1

    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        assert c.start("maya")["child_name"] == "Maya"
        c.turn("hi again")
        assert "Maya" in c.spoken(1)


def test_system_prompt_carries_memory(client: TestClient, fakes: Fakes) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start("sam")
        c.turn("my name is Sam")
        c.turn("I'm five years old")
        c.send({"type": "session.end"})
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start("sam")
        c.turn("hello")
    system, _ = fakes.llm.calls[-1]
    assert "- Name: Sam" in system and "- Age: 5" in system
    assert "Recent conversations" in system
    assert "conversation number 2" in system


def test_lesson_flow_sends_progress(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start("lee")
        c.turn("teach me about space")
        (started,) = c.rx.of("lesson.update")
        assert started["lesson_id"] == "space-explorers" and started["status"] == "started"
        assert "big hot star" in c.spoken(1)
        c.turn("the sun")
        progress = c.rx.of("lesson.update")[-1]
        assert progress["status"] == "progress" and progress["step"] == 1
    lessons = client.get("/v1/parent/children/lee", headers=AUTH).json()["lessons"]
    assert lessons["space-explorers"]["step"] == 1


def test_client_barge_in_keeps_only_heard_words(client: TestClient, fakes: Fakes) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.say("hello there")
        c.until("tts.segment")
        # "That's really interesting! What's your name?" at 65 ms/char:
        # 1000 ms covers "That's really i" -> the cut-off word is dropped.
        c.send({"type": "interrupt", "turn": 1, "played_ms": 1000})
        msg = c.until("turn.interrupted")
        assert msg == {
            "type": "turn.interrupted",
            "turn": 1,
            "heard_text": "That's really",
            "source": "client",
        }
        assert c.until("state")["state"] == "listening"
        assert fakes.tts.streams[0].cancelled or fakes.tts.streams[0].sent

        c.turn("my name is Ana")
        _, history = fakes.llm.calls[-1]
        assert history[1] == {"role": "assistant", "content": "That's really…"}


def test_barge_in_before_any_audio_merges_the_childs_words(
    client: TestClient, fakes: Fakes
) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.say("my favorite")
        c.until("state", state="thinking")
        c.send({"type": "interrupt", "turn": 1, "played_ms": 0})
        assert c.until("turn.interrupted")["heard_text"] == ""
        c.turn("animal is a fox")
        _, history = fakes.llm.calls[-1]
        assert history[0]["role"] == "user"
        assert "my favorite" in str(history[0]["content"])
        assert "animal is a fox" in str(history[0]["content"])


def test_server_side_barge_in_from_mic_audio(client: TestClient, fakes: Fakes) -> None:
    fakes.stt.script.extend(["wait I have a question"])
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.say("hello there")
        c.until("tts.end")  # ~3 s of reply audio, "playing" in real time; no playback.done
        for f in frames(tone(400) + silence(400)):
            ws.send_bytes(f)
        msg = c.until("turn.interrupted")
        assert msg["source"] == "server" and msg["turn"] == 1
        final = c.until("transcript", final=True, text="wait I have a question")
        assert final
        c.until("tts.end", turn=2)


def test_echo_of_sprouts_own_voice_is_not_a_barge_in(client: TestClient, fakes: Fakes) -> None:
    # The "child" utterance is Sprout's own words picked up by the mic.
    fakes.stt.script.extend(["interesting"])
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.say("hello there")
        c.until("tts.segment")
        for f in frames(tone(500)):
            ws.send_bytes(f)
        c.until("transcript", final=False)
        c.send({"type": "playback.done", "turn": 1})
        c.until("state", state="listening")
        assert not c.rx.of("turn.interrupted")


def test_goodbye_closes_the_session(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start()
        c.turn("bye bye")
        with pytest.raises((WebSocketDisconnect, AssertionError)):
            c.until("never")


def test_rating_is_recorded(client: TestClient, fakes: Fakes, memory) -> None:  # type: ignore[no-untyped-def]
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start(mouth_sync="baseline")
        c.send({"type": "feedback.rating", "score": 4})
        c.send({"type": "session.end"})
    entries = client.portal.call(memory.r.xrange, "sprout:metrics:ratings")  # type: ignore[union-attr]
    assert entries[0][1]["mouth_sync"] == "baseline" and entries[0][1]["score"] == "4"


def test_rating_over_http_after_the_session_closed(client: TestClient, memory) -> None:  # type: ignore[no-untyped-def]
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        session_id = c.start(mouth_sync="baseline")["session_id"]
        c.send({"type": "session.end"})
    url = f"/v1/sessions/{session_id}/rating"
    assert client.post(url, json={"score": 3}).status_code == 401
    assert client.post(url, json={"score": 9}, headers=AUTH).status_code == 422
    assert (
        client.post("/v1/sessions/nope/rating", json={"score": 3}, headers=AUTH).status_code == 404
    )
    assert client.post(url, json={"score": 3}, headers=AUTH).json() == {"ok": True}
    entries = client.portal.call(memory.r.xrange, "sprout:metrics:ratings")  # type: ignore[union-attr]
    assert entries[-1][1]["mouth_sync"] == "baseline"


def test_parent_can_forget_a_child(client: TestClient) -> None:
    with client.websocket_connect("/v1/session") as ws:
        c = Conversation(ws)
        c.start("zoe")
        c.turn("my name is Zoe")
        c.send({"type": "session.end"})
    assert client.delete("/v1/parent/children/zoe").status_code == 401
    r = client.delete("/v1/parent/children/zoe", headers=AUTH)
    assert r.json()["keys_deleted"] >= 2
    after = client.get("/v1/parent/children/zoe", headers=AUTH).json()
    assert after["profile"]["name"] is None and after["summaries"] == []
