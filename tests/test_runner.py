from __future__ import annotations

from app.runner import extract_query


def test_extract_query_direct_message_any_text():
    assert extract_query("регламент отпусков", "ainton", is_direct=True) == "регламент отпусков"
    assert extract_query("", "ainton", is_direct=True) == ""


def test_extract_query_channel_triggers():
    assert extract_query("просто сообщение", "ainton", is_direct=False) is None
    assert extract_query("@ainton регламент отпусков", "ainton", is_direct=False) == "регламент отпусков"
    assert extract_query("@ainton, регламент отпусков", "ainton", is_direct=False) == "регламент отпусков"
    assert extract_query("Привет @ainton: вопрос про VPN", "ainton", is_direct=False) == "Привет вопрос про VPN"
    assert extract_query("!eva vpn", "ainton", is_direct=False) == "vpn"
    assert extract_query("eva больничный", "ainton", is_direct=False) == "больничный"
    assert extract_query("/eva ", "ainton", is_direct=False) == ""
