from __future__ import annotations

from app.mattermost.payload import help_text, parse_payload
from app.mattermost.verify import extract_token, verify_token


def test_parse_slash_command_payload():
    p = parse_payload(
        {
            "command": "/eva",
            "text": "  регламент   отпусков ",
            "channel_id": "ch1",
            "user_name": "ivanov",
            "token": "t0ken",
        }
    )
    assert p.command == "/eva"
    assert p.query == "регламент отпусков"
    assert p.channel_id == "ch1"
    assert p.user_name == "ivanov"


def test_verify_token_from_payload_and_header():
    payload = {"token": "secret"}
    assert verify_token("secret", {}, payload)
    assert not verify_token("other", {}, payload)
    assert verify_token("secret", {"Authorization": "Bearer secret"}, {})
    assert extract_token({"authorization": "Token abc"}, {}) == "abc"


def test_verify_empty_token_dev():
    assert not verify_token("", {}, {})
    assert verify_token("", {}, {}, allow_empty_in_dev=True)


def test_help_text():
    assert "/eva" in help_text("/eva")
