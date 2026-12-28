from app.maintenance.import_legacy_contacts import msisdns, parse_spec


def test_parses_header_quotes_and_embedded_numbers(tmp_path):
    f = tmp_path / "x.csv"
    f.write_text('name,"MSISDN"\na,"255799000001"\nb, 255799000002 \nc,tel:255799000003;\nd,0799000004\ne,255799000001\n')
    assert msisdns(str(f)) == {"255799000001", "255799000002", "255799000003"}


def test_file_without_header_keeps_first_row(tmp_path):
    f = tmp_path / "y.csv"
    f.write_text("255799000009\n255799000008\n")
    assert msisdns(str(f)) == {"255799000009", "255799000008"}


def test_spec():
    path, day, ch = parse_spec("/legacy/a=b.csv=2026-12-28:dr")
    assert path == "/legacy/a=b.csv" and str(day) == "2026-12-28" and ch == "DR"
