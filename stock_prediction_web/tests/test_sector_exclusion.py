"""業種の除外(評価の改善案 A1-10-4)の API のテスト。

- /api/candidates、/api/candidates/range: その日の除外の業種(業種名と強さ)。行がない日は None
- 備考「業種が弱い」: 買い候補と同じ備考を出す所(銘柄詳細・保有銘柄など。api/notes.py の signal_notes)に出す
"""

from datetime import date

import psycopg
from fastapi.testclient import TestClient
from psycopg.rows import DictRow
from web_sample import LAST_DAY, add_holding, pred_days

from api.notes import signal_notes, stock_notes

WEAK_NOTE = {"text": "業種が弱い(業種の強さ -11.6%)", "color": "blue", "bold": False}


def _strength(conn: psycopg.Connection[DictRow], d: date, rows: list[tuple[str, float, bool]]) -> None:
    for code, value, excluded in rows:
        conn.execute(
            "INSERT INTO sector_strength (pred_date, sector33_code, strength, is_excluded) VALUES (%s, %s, %s, %s)",
            (d, code, value, excluded),
        )


def test_candidates_excluded_sectors(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    # 行がない日(この機能を入れる前の予測)は None
    assert client.get("/api/candidates").json()["excluded_sectors"] is None
    _strength(sample, LAST_DAY, [("3650", -0.116, True), ("3050", -0.074, True), ("6050", 0.02, False)])
    expected = [
        {"code": "3650", "name": "電気機器", "strength": -0.116},
        {"code": "3050", "name": "銀行業", "strength": -0.074},
    ]
    # 通常と業種分散で同じ(業種の強さの低い順)
    assert client.get("/api/candidates").json()["excluded_sectors"] == expected
    assert client.get("/api/candidates?kind=sector").json()["excluded_sectors"] == expected


def test_candidates_no_excluded_sector(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """除外がない日は空の配列。"""
    _strength(sample, LAST_DAY, [("6050", 0.02, False)])
    assert client.get("/api/candidates").json()["excluded_sectors"] == []


def test_candidates_range_excluded_sectors(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """予測日ごとに、その日の除外の業種を返す。"""
    days = pred_days()
    _strength(sample, days[-1], [("3650", -0.116, True)])
    _strength(sample, days[-2], [("3650", 0.01, False)])
    body = client.get(f"/api/candidates/range?from={days[0].isoformat()}&to={days[-1].isoformat()}").json()
    assert [d["excluded_sectors"] for d in body] == [
        None,
        [],
        [{"code": "3650", "name": "電気機器", "strength": -0.116}],
    ]


def test_weak_sector_note(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """除外の業種の銘柄(11130 電気機器)の備考に、今の備考の後ろに「業種が弱い」を青で出す。"""
    assert all(n["text"] != WEAK_NOTE["text"] for n in client.get("/api/stocks/11130").json()["notes"])
    _strength(sample, LAST_DAY, [("3650", -0.116, True), ("6050", 0.02, False)])
    # 銘柄詳細(銘柄検索・検討中銘柄も同じ stock_notes)
    notes = client.get("/api/stocks/11130").json()["notes"]
    assert notes[-1] == WEAK_NOTE
    assert stock_notes(sample, LAST_DAY, ["11130"])["11130"][-1] == WEAK_NOTE["text"]
    # 除外の業種でない銘柄には出さない
    assert all(n["text"] != WEAK_NOTE["text"] for n in client.get("/api/stocks/11120").json()["notes"])
    # 保有銘柄
    add_holding(sample, "11130", "1000", 100, date(2026, 6, 1))
    groups = {g["code"]: g for g in client.get("/api/holdings").json()["groups"]}
    assert groups["11130"]["notes"][-1] == WEAK_NOTE
    # 共通の部品
    assert signal_notes(sample, LAST_DAY, ["11130", "11120"])["11130"][-1] == WEAK_NOTE["text"]
