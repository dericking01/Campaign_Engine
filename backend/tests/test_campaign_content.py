from app.campaigns.content import config_hash, sms_info, validate_messages, validate_sender_id


def test_segments_gsm_and_ucs2():
    assert sms_info("a" * 160)["segments"] == 1 and sms_info("a" * 161)["segments"] == 2
    assert sms_info("a" * 159 + "€")["segments"] == 2  # extension char counts double
    u = sms_info("Habari 😀")
    assert u["encoding"] == "UCS-2" and u["segments"] == 1
    assert sms_info("😀" * 40)["segments"] == 2


def test_sender_and_content_validation():
    assert validate_sender_id("AFYACALL") is None and validate_sender_id("15723") is None
    assert validate_sender_id("TOO-LONG-SENDER") is not None
    _, errs = validate_messages(["SMS"], None, None)
    assert errs
    _, errs = validate_messages(["SMS", "IVR"], "hi", {"DOCTOR": "x"})
    assert errs  # content for a channel the campaign does not use


def test_config_hash_is_order_independent():
    assert config_hash({"a": 1, "b": [1, 2]}) == config_hash({"b": [1, 2], "a": 1})
    assert config_hash({"a": 1}) != config_hash({"a": 2})
