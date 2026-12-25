"""자리 위치와 표기는 국세청 설명서 본문의 예시를 손으로 옮겨 적은 값으로 검사한다."""
import pytest

from krvat.codec import decode_field, decode_file, encode_field, encode_file
from krvat.issues import KrvatError
from krvat.spec import load_spec


def num(length, scale=0, sign="minus"):
    return {"name": "값", "type": "NUMBER", "length": length, "scale": scale, "sign": sign}


CHAR10 = {"name": "글", "type": "CHAR", "length": 10, "sign": "minus"}


@pytest.mark.parametrize("field,value,raw", [
    (num(10), 5230, b"0000005230"), (num(10), -5230, b"-000005230"), (num(9), 100, b"000000100"), (num(9), -100, b"-00000100"),
    (num(5, 2), "53.05", b"05305"), (num(6, 3), "53.05", b"053050"), (num(7, 3), "53.05", b"0053050"),
    (num(15, sign="multikey"), -50000, b"00000000005000}"), (num(15, sign="multikey"), -50001, b"00000000005000J"),
    (num(15, sign="multikey"), -50009, b"00000000005000R"), (num(15, sign="multikey"), 50009, b"000000000050009"),
])
def test_numbers_from_the_manual(field, value, raw):
    assert encode_field(field, value, "T") == raw
    assert float(decode_field(field, raw)) == float(value)


def test_text_is_two_byte_hangul_padded_with_spaces():
    assert encode_field(CHAR10, "홍길동", "T") == "홍길동".encode("euc-kr") + b"    "


@pytest.mark.parametrize("value,code", [("여섯글자이름", "TEXT_TOO_LONG"), ("뷁", "TEXT_CHARSET"), ("a\nb", "TEXT_CONTROL")])
def test_text_is_never_cut_or_replaced_silently(value, code):
    with pytest.raises(KrvatError) as e:
        encode_field(CHAR10, value, "T")
    assert e.value.issues[0]["code"] == code


@pytest.mark.parametrize("value", ["12.5", "abc", float("nan"), 10**12])
def test_bad_numbers(value):
    with pytest.raises(KrvatError):
        encode_field(num(10), value, "T")


def test_published_record_lengths():
    """설명서 'Ⅰ. 4. 서식별 레코드 길이' 표에서 옮긴 값."""
    want = {"HEAD": 600, "I103200.17": 1200, "I106000.17": 1000, "VAT.15": 150, "I104400.14": 200, "I103400.17": 250, "I102300.17": 600, "I102300.18": 200,
            "I103300.17": 200, "I103300.18": 100, "I103800.17": 200, "CARD.HL": 140, "CARD.DL": 140, "CARD.TL": 140, "TI.7": 170, "TI.1": 170, "TI.6": 170,
            "INV.A": 230, "INV.E18": 230, "EXP.C": 180, "I103700.19": 500, "I405200.19": 450, "A102600.17": 430, "I103900.18": 600}
    recs = load_spec()["records"]
    assert {k: recs[k]["length"] for k in want} == want


def test_every_supported_record_is_contiguous():
    for rid, rec in load_spec()["records"].items():
        if not rec["anomalies"]:
            pos = 0
            for f in rec["fields"]:
                assert f["start"] == pos, (rid, f["name"])
                pos += f["length"]
            assert pos == rec["length"]
            assert len({f["name"] for f in rec["fields"]}) == len(rec["fields"]), rid


def test_every_record_survives_a_round_trip():
    spec = load_spec()
    for rid, rec in spec["records"].items():
        if rec["anomalies"] or rid.startswith("OLD"):
            continue
        fields = {f["name"]: "가" if f["type"] == "CHAR" and f["length"] > 1 else 1 for f in rec["fields"] if f["name"] != "공란"}
        first = rec["fields"][0]["name"]
        kind = rid.split(".")[-1]
        fields[first] = "11" if rid == "HEAD" else kind[0] if rid.startswith(("INV", "TI", "EXP")) else kind
        if rid.startswith("INV") and len(kind) == 3:
            fields["자료구분"] = int(kind[1:])
        if "서식코드" in fields:
            fields["서식코드"] = "I103200" if rid.startswith(("HEAD", "VAT")) else rid.split(".")[0]
        raw = encode_file([{"record": rid, "fields": fields}])
        back, issues = decode_file(raw)
        assert not issues and back[0]["record"] == rid, (rid, issues)
        assert all(str(back[0]["fields"][k]).lstrip("0.") == str(v).lstrip("0.") or float(back[0]["fields"][k]) == float(v) for k, v in fields.items()), rid


def test_record_with_inconsistent_source_is_refused():
    with pytest.raises(KrvatError) as e:
        encode_file([{"record": "M120900.18", "fields": {}}])
    assert e.value.issues[0]["code"] == "RECORD_UNSUPPORTED"
