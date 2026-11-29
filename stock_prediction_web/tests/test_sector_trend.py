"""業種の騰落の API(/api/sector-trend/changes、/api/sector-trend/accuracy)のテスト。

架空のデータ(web_sample)は 2026-07-22 までの160営業日分の株価と、
一番古い予測日の最初の予測日数(5日後)だけが検証済みの予測。
"""

from datetime import date
from statistics import median

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import DictRow
from web_sample import LAST_DAY, PRED_CODES, pred_days, price_days

import const
from api.routers import sector_trend


@pytest.fixture(autouse=True)
def _today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sector_trend, "today", lambda: LAST_DAY)


def _closes(conn: psycopg.Connection[DictRow], day: date) -> dict[str, float]:
    rows = conn.execute("SELECT code, close FROM daily_price WHERE trade_date = %s", (day,)).fetchall()
    return {str(r["code"]): float(r["close"]) for r in rows}


def test_実際の騰落率(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    body = client.get("/api/sector-trend/changes").json()
    # 初期値は今月を含む直近12か月
    assert body["from_month"] == "2025-08" and body["to_month"] == "2026-07"
    assert body["max_months"] == 60 and body["min_count"] == 5
    months = body["months"]
    # 株価の最初の月は前月としてだけ使う。最新の月は 07-22 までの途中
    first = price_days()[0]
    assert months[0]["month"] == f"{first.year}-{first.month + 1:02d}" and len(months) >= 7
    assert months[-1]["month"] == "2026-07"
    assert months[-1] == {"month": "2026-07", "end_date": LAST_DAY.isoformat(), "partial": True}
    assert not months[0]["partial"]
    # 対象外の市場(13050、9999 その他)は入れない
    assert [(s["sector33_code"], s["sector33"]) for s in body["sectors"]] == [
        ("3050", "銀行業"),
        ("3650", "電気機器"),
        ("6050", "卸売業"),
    ]
    # 6月 → 7月の騰落率を、DB の終値から計算した値と比べる
    prev = _closes(sample, date.fromisoformat(months[-2]["end_date"]))
    last = _closes(sample, LAST_DAY)
    change = {c: last[c] / prev[c] - 1 for c in PRED_CODES}
    bank = [change[c] for c in ("11110", "11140", "11145")]
    cell = body["sectors"][0]["cells"]["2026-07"]
    assert cell["count"] == 3 and cell["median"] == pytest.approx(median(bank), abs=1e-9)
    assert cell["up_rate"] == pytest.approx(sum(v > 0 for v in bank) / 3)
    assert cell["down_rate"] == pytest.approx(sum(v < 0 for v in bank) / 3)
    market = body["market"]["2026-07"]
    assert market["count"] == 5 and market["median"] == pytest.approx(median(change.values()), abs=1e-9)
    assert market["diff"] is None
    assert cell["diff"] == pytest.approx(cell["median"] - market["median"], abs=1e-9)


def test_実際の騰落率_期間の指定(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    body = client.get("/api/sector-trend/changes?from=2026-03&to=2026-04").json()
    assert [m["month"] for m in body["months"]] == ["2026-03", "2026-04"]
    assert set(body["market"]) == {"2026-03", "2026-04"}
    # 60か月まで指定できる。株価がない期間は空
    assert client.get("/api/sector-trend/changes?from=2021-08&to=2026-07").status_code == 200
    empty = client.get("/api/sector-trend/changes?from=2020-01&to=2020-12").json()
    assert empty["months"] == [] and empty["sectors"] == [] and empty["market"] == {}


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("from=2026-13&to=2026-07", "YYYY-MM"),
        ("to=202607", "YYYY-MM"),
        ("from=2026-07&to=2026-06", "開始月が終了月より後"),
        ("from=2021-07&to=2026-07", "60 か月以内"),
    ],
)
def test_期間の入力チェック(client: TestClient, query: str, message: str) -> None:
    for path in ("changes", "accuracy"):
        res = client.get(f"/api/sector-trend/{path}?{query}")
        assert res.status_code == 400 and message in res.json()["detail"]


def _went_up(r: DictRow) -> bool:
    """実際に上がったか(的中の判定と同じ定義。上昇予測で的中、または下降予測で外れ)。"""
    return bool(r["is_hit"]) == bool(r["up_prob"] >= const.UP_PROB_THRESHOLD)


def test_予測の的中率(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    h0 = const.PREDICT_HORIZONS[0]
    body = client.get(f"/api/sector-trend/accuracy?horizon={h0}").json()
    assert body["from_month"] == "2025-08" and body["to_month"] == "2026-07"
    # 絞り込みの初期値は上昇予測
    assert body["horizon"] == h0 and body["direction"] == "up" and body["min_count"] == 5
    month = pred_days()[0].strftime("%Y-%m")
    assert body["months"] == [month]
    rows = sample.execute(
        "SELECT code, sector33_code, is_hit, up_prob FROM prediction WHERE verify_status = %s AND horizon = %s",
        (const.VERIFY_STATUS_VERIFIED, h0),
    ).fetchall()
    for direction in ("up", "down"):
        res = (
            body
            if direction == "up"
            else client.get(f"/api/sector-trend/accuracy?horizon={h0}&direction={direction}").json()
        )
        picked = [r for r in rows if (r["up_prob"] >= const.UP_PROB_THRESHOLD) == (direction == "up")]
        if not picked:
            assert res["total"] == {}
            continue
        hit = sum(bool(r["is_hit"]) for r in picked) / len(picked)
        # 予測を見ずに当たる割合は、向きに関係なく全ての予測で、上がった(下降予測は上がらなかった)割合
        ups = sum(_went_up(r) for r in rows) / len(rows)
        base = ups if direction == "up" else 1 - ups
        assert res["total"][month] == {
            "hit_rate": pytest.approx(hit),
            "count": len(picked),
            "codes": len({r["code"] for r in picked}),
            "base_rate": pytest.approx(base),
            "lift": pytest.approx(hit - base),
        }
        bank_all = [r for r in rows if r["sector33_code"] == "3050"]
        bank = [r for r in picked if r["sector33_code"] == "3050"]
        if bank:
            cell = next(s for s in res["sectors"] if s["sector33_code"] == "3050")["cells"][month]
            bank_ups = sum(_went_up(r) for r in bank_all) / len(bank_all)
            bank_base = bank_ups if direction == "up" else 1 - bank_ups
            assert cell["count"] == len(bank) and cell["base_rate"] == pytest.approx(bank_base)
            assert cell["lift"] == pytest.approx(sum(bool(r["is_hit"]) for r in bank) / len(bank) - bank_base)
    # 主となる日数(初期値)は、検証済みの予測がない
    main = client.get("/api/sector-trend/accuracy").json()
    assert main["horizon"] == const.MAIN_HORIZON and main["months"] == [] and main["total"] == {}


def test_予測の的中率_入力チェック(client: TestClient) -> None:
    assert client.get("/api/sector-trend/accuracy?horizon=7").status_code == 400
    # 「全て」はなくした
    for value in ("x", "all"):
        res = client.get(f"/api/sector-trend/accuracy?direction={value}")
        assert res.status_code == 400 and "絞り込み" in res.json()["detail"]
