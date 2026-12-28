from app.campaigns.encoding import analyze, render


def test_gsm7_single_and_multipart():
    assert analyze("a" * 160) | {} == analyze("a" * 160)
    a = analyze("a" * 160)
    assert (a["encoding"], a["segments"], a["single_segment"]) == ("GSM7", 1, True)
    assert analyze("a" * 161)["segments"] == 2
    assert analyze("a" * 306)["segments"] == 2 and analyze("a" * 307)["segments"] == 3


def test_extension_chars_cost_two():
    a = analyze("€" * 80)
    assert a["encoding"] == "GSM7" and a["characters"] == 160 and a["segments"] == 1
    assert analyze("€" * 81)["segments"] == 2


def test_unicode_forces_ucs2():
    a = analyze("Habari 😊")
    assert a["encoding"] == "UCS2" and "😊" in a["non_gsm_chars"]
    assert analyze("ŵ" * 70)["segments"] == 1 and analyze("ŵ" * 71)["segments"] == 2


def test_variables_and_render():
    a = analyze("Karibu {{zone}} {{ price }}")
    assert a["variables"] == ["price", "zone"]
    assert render("Karibu {{zone}}, {{x}}", {"zone": "LAKE"}) == "Karibu LAKE, {{x}}"
