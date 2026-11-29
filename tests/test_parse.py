from routermon.collector import parse

LOG = """2026-01-02 10:00:01,100 ERROR [ReadForwardCacheTask-1] x.y.DcmCStoreForwardPlugin: Plugin [Odesílání]: Error creating association to [dest-9.example@10.0.0.20:2380] from [router-a]
org.dcm4che3.net.pdu.AAssociateRJ: A-ASSOCIATE-RJ[result: 1 - rejected-permanent, source: 1 - service-user, reason: 7 - called-AE-title-not-recognized]]
\tat org.dcm4che3.net.PDUDecoder.nextPDU(PDUDecoder.java:182)
2026-01-02 10:00:02,200 INFO  [main] x.y.Other: nič zvláštne
2026-01-02 10:00:03,300 WARN  [main] x.y.Net: Both IP addresses are not reachable, returning the primary IP!
"""


def test_parse_size():
    assert parse.parse_size("660.85 MiB") == int(660.85 * 1024**2)
    assert parse.parse_size("1.14 GiB") == int(1.14 * 1024**3)
    assert parse.parse_size("1021.98 kiB") == int(1021.98 * 1024)
    assert parse.parse_size("2,7 MiB") == int(2.7 * 1024**2)
    assert parse.parse_size("") is None and parse.parse_size("abc") is None


def test_parse_dt_and_int():
    assert parse.parse_dt("2024-03-21 21:42") == "2024-03-21 21:42:00"
    assert parse.parse_dt("20261123") == "2026-11-23 00:00:00"
    assert parse.parse_dt("nonsense") is None
    assert parse.parse_int("1 319") == 1319 and parse.parse_int("") is None


def test_normalize_and_transfer():
    headers = ["Date", "Sender", "Patient", "Patient ident.", "UID", "Modalities", "Description", "# of Series", "# of Images", "Size", "Completed", "Start time", "End time"]
    cells = ["2026-01-01 10:05", "site-1.example", "PACIENT Test", "123", "1.2.3", "CT,SR", "Hlava", "6", "1 319", "660.85 MiB", "Yes", "2026-01-01 10:01:30", "2026-01-01 10:05:39"]
    row = parse.normalize_row(headers, cells)
    t = parse.make_transfer("history", "recv", row, store_names=True)
    assert t["party"] == "site-1.example" and t["images"] == 1319 and t["completed"] == 1 and t["patient_name"] == "PACIENT Test"
    assert "patient_ref" not in t  # rodné číslo sa neukladá
    assert parse.make_transfer("history", "recv", row, store_names=False)["patient_name"] is None
    assert t["uniq"] == parse.make_transfer("history", "recv", row, True)["uniq"]


def test_classify_grids():
    # skutocny router: prazdna hlavickova kopia + tabulka s datami pre Sender aj Recipient
    g = [{"headers": ["Date", "Sender", "Patient"], "rows": []}, {"headers": ["Date", "Sender", "Patient"], "rows": [["a"]] * 19},
         {"headers": ["Date", "Recipient"], "rows": []}, {"headers": ["Date", "Recipient"], "rows": [["a", "b"]] * 26}]
    c = parse.classify_grids(g)
    assert c["history"] is g[1] and c["sent"] is g[3]


def test_parse_log():
    ev = parse.parse_log(LOG)
    assert len(ev) == 2
    err = ev[0]
    assert err["level"] == "ERROR" and err["dest"] == "dest-9.example" and err["reason"] == "called-AE-title-not-recognized"
    assert ev[1]["level"] == "WARN" and ev[1]["dest"] is None
    assert parse.reason_text(err["reason"]) == "AE title cieľa nerozpoznaný"


def test_classify_grids_tolerant_headers():
    from routermon.collector.parse import classify_grids
    g = classify_grids([{"headers": ["Date", "Sender AET", "Patient"], "rows": [["x"]]},
                        {"headers": ["Date", "Recipient AET"], "rows": []}, {"headers": ["Date", "Recipient"], "rows": []}])
    assert g["history"] and g["sent"]
