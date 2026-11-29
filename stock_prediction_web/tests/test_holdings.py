"""保有銘柄の API(/api/holdings)のテスト。"""

from datetime import date, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.rows import DictRow
from web_sample import LAST_DAY, add_holding, price_days

import const
from api import common
from api.routers import holdings

TODAY = date(2026, 10, 27)


@pytest.fixture(autouse=True)
def _fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """今日の日付を固定する(購入日・売却日のチェック用)。"""
    monkeypatch.setattr(holdings, "today", lambda: TODAY)
    monkeypatch.setattr(common, "today", lambda: TODAY)


def close_of(conn: psycopg.Connection[DictRow], code: str) -> float:
    row = conn.execute("SELECT close FROM daily_price WHERE code = %s AND trade_date = %s", (code, LAST_DAY)).fetchone()
    assert row is not None
    return float(row["close"])


def test_holdings_empty(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    body = client.get("/api/holdings").json()
    assert body["judge_date"] == LAST_DAY.isoformat()
    assert body["groups"] == []
    assert body["totals"] == {"cost": 0.0, "value": 0.0, "pnl_amount": 0.0, "pnl_rate": None}
    assert body["sold"] == []
    # 売却済みの行がないときの合計(保有中の合計と同じく 0 円、損益(%)は None)
    assert (body["sold_buy_amount"], body["sold_sell_amount"], body["sold_pnl_amount"]) == (0.0, 0.0, 0.0)
    assert body["sold_pnl_rate"] is None
    # 売却済みが0件なら、売却年では絞り込まない
    assert (body["sold_years"], body["sold_year"], body["sold_shown_count"]) == ([], None, 0)


def test_holdings_no_prediction_yet(client: TestClient, conn: psycopg.Connection[DictRow]) -> None:
    """予測がまだなくても一覧は返す(判定は「判定なし」)。"""
    conn.execute("INSERT INTO stock_master (code, name, applied_date) VALUES ('11110', 'A', '2026-07-22')")
    add_holding(conn, "11110", "1000", 100, date(2026, 7, 1))
    body = client.get("/api/holdings").json()
    assert body["judge_date"] is None
    assert body["groups"][0]["judgment"] == "判定なし(本日の予測がありません)"
    assert body["groups"][0]["current"] is None


def test_holdings_group_average_and_judgment(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """買い増しは銘柄ごとに合計の行にまとめ、平均買値で判定と損益を出す。"""
    a = add_holding(sample, "11110", "1000", 100, date(2026, 6, 1))
    b = add_holding(sample, "11110", "1300", 100, date(2026, 6, 29))
    add_holding(sample, "11120", "5000", 200, date(2026, 6, 15))
    body = client.get("/api/holdings").json()
    groups = {g["code"]: g for g in body["groups"]}
    g = groups["11110"]
    assert g["quantity"] == 200
    assert g["avg_buy_price"] == 1150.0
    current = close_of(sample, "11110")
    assert g["current"] == current
    assert g["pnl_rate"] == pytest.approx((current - 1150) / 1150)
    assert g["pnl_amount"] == pytest.approx((current - 1150) * 200)
    assert [lot["holding_id"] for lot in g["lots"]] == [a, b]
    assert g["lots"][0]["pnl_amount"] == pytest.approx((current - 1000) * 100)
    assert g["name"] == "サンプル銀行A"
    assert [h["horizon"] for h in g["horizons"]] == const.PREDICT_HORIZONS
    # 11110 の主となる日数: 市場比 80%・上昇確率 64%以上 → 保持(含み損が3%以上なら注意)
    assert g["judgment"].startswith("保持")
    # 11120 は大きく値下がり(買値 5000) → 損切りラインの備考(判定は変えない)
    g2 = groups["11120"]
    assert g2["notes"][0] == {"text": "損切りライン10%の値を下回っています。", "color": "blue", "bold": True}
    totals = body["totals"]
    assert totals["cost"] == 1150 * 200 + 5000 * 200
    assert totals["pnl_amount"] == pytest.approx(totals["value"] - totals["cost"])


def test_holdings_現在値が判定の日の終値でないときは備考に日付を出す(
    client: TestClient, sample: psycopg.Connection[DictRow]
) -> None:
    """判定の日に取引がない銘柄は、その日以前で一番新しい終値を使い、備考の最初に「MM/DD の終値」を出す。"""
    sample.execute("DELETE FROM daily_price WHERE code = '11110' AND trade_date = %s", (LAST_DAY,))
    prev = sample.execute(
        "SELECT trade_date, close FROM daily_price WHERE code = '11110' ORDER BY trade_date DESC LIMIT 1"
    ).fetchone()
    assert prev is not None
    earlier, earlier_close = prev["trade_date"], float(prev["close"])
    add_holding(sample, "11110", "1000", 100, date(2026, 6, 1))
    add_holding(sample, "11120", "1000", 100, date(2026, 6, 1))
    groups = {g["code"]: g for g in client.get("/api/holdings").json()["groups"]}
    g = groups["11110"]
    assert g["current"] == earlier_close and g["current_date"] == earlier.isoformat()
    assert g["notes"][0] == {"text": f"{earlier:%m/%d} の終値", "color": "orange", "bold": False}
    # その日の終値がある銘柄には出さない
    assert all("の終値" not in n["text"] for n in groups["11120"]["notes"])


def test_holdings_sold(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """売却済みは購入ごとの行のまま、売値で損益を出す。include_sold=false なら返さない(件数は返す)。"""
    add_holding(sample, "11130", "2000", 100, date(2026, 4, 14), date(2026, 6, 12), "2200")
    body = client.get("/api/holdings").json()
    assert body["groups"] == []
    sold = body["sold"][0]
    assert sold["sell_price"] == 2200
    assert sold["pnl_amount"] == pytest.approx(20000)
    assert sold["pnl_rate"] == pytest.approx(0.1)
    assert sold["held_days"] == 59
    assert sold["current"] == close_of(sample, "11130")
    assert body["sold_pnl_amount"] == pytest.approx(20000)
    hidden = client.get("/api/holdings?include_sold=false").json()
    assert hidden["sold"] == []
    assert hidden["sold_count"] == 1


def test_holdings_sold_totals(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """売却済みの合計: 買値・売値は (値 × 売り株数) の合計。

    一部の売却の行は売った株数で数え、売値が NULL の行は買値で数える。
    """
    # 一部の売却(300株のうち100株を 1200円で売る)
    holding_id = add_holding(sample, "11110", "1000", 300, date(2026, 6, 1))
    client.post(
        f"/api/holdings/{holding_id}/sell", json={"sell_date": "2026-07-23", "quantity": 100, "sell_price": 1200}
    )
    # 全部の売却(2000円 × 100株 → 1800円)
    add_holding(sample, "11130", "2000", 100, date(2026, 4, 14), date(2026, 6, 12), "1800")
    # 売値が NULL の行(買値で数える)
    add_holding(sample, "11120", "500", 200, date(2026, 4, 1), date(2026, 5, 1), None)
    body = client.get("/api/holdings").json()
    buy = 1000 * 100 + 2000 * 100 + 500 * 200
    sell = 1200 * 100 + 1800 * 100 + 500 * 200
    assert body["sold_count"] == 3
    assert body["sold_buy_amount"] == pytest.approx(buy)
    assert body["sold_sell_amount"] == pytest.approx(sell)
    assert body["sold_pnl_amount"] == pytest.approx(sell - buy)
    # 損益の合計は、各行の損益(円)の合計と同じ
    assert body["sold_pnl_amount"] == pytest.approx(sum(r["pnl_amount"] for r in body["sold"]))
    assert body["sold_pnl_rate"] == pytest.approx((sell - buy) / buy)
    # 保有中の行(残りの200株)は売却済みの合計に入らない
    assert body["groups"][0]["quantity"] == 200


def test_holdings_bad_date(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    assert client.get("/api/holdings?date=2026-07-25").status_code == 404


def test_create(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    res = client.post(
        "/api/holdings",
        json={"code": "11110", "buy_price": 1234.5, "quantity": 100, "buy_date": "2026-07-23", "note": " メモ "},
    )
    assert res.status_code == 200
    holding_id = res.json()["holding_id"]
    row = sample.execute("SELECT * FROM holding WHERE holding_id = %s", (holding_id,)).fetchone()
    assert row is not None
    assert float(row["buy_price"]) == 1234.5
    assert row["note"] == "メモ"
    assert row["sell_date"] is None


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"code": "99999"}, "銘柄が見つかりません"),
        ({"buy_price": 0}, "買値は0より大きい値を入れてください"),
        ({"quantity": 0}, "買い株数は1以上を入れてください"),
        ({"buy_date": (TODAY + timedelta(days=1)).isoformat()}, "購入日は今日以前の日付を入れてください"),
        ({"note": "x" * 501}, "メモは500文字以内にしてください"),
    ],
)
def test_create_bad_input(
    client: TestClient, sample: psycopg.Connection[DictRow], body: dict[str, object], message: str
) -> None:
    base = {"code": "11110", "buy_price": 1000, "quantity": 100, "buy_date": "2026-07-01", "note": None}
    res = client.post("/api/holdings", json={**base, **body})
    assert res.status_code == 400
    assert res.json() == {"detail": message}


def test_update(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    holding_id = add_holding(sample, "11110", "1000", 100, date(2026, 6, 1))
    res = client.put(
        f"/api/holdings/{holding_id}",
        json={"buy_price": 1100, "quantity": 200, "buy_date": "2026-06-02", "note": ""},
    )
    assert res.status_code == 200
    row = sample.execute("SELECT * FROM holding WHERE holding_id = %s", (holding_id,)).fetchone()
    assert row is not None
    assert (float(row["buy_price"]), row["quantity"], row["buy_date"], row["note"]) == (
        1100.0,
        200,
        date(2026, 6, 2),
        None,
    )
    assert row["updated_at"] >= row["created_at"]


def test_update_errors(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    body = {"buy_price": 1100, "quantity": 200, "buy_date": "2026-06-02"}
    assert client.put("/api/holdings/999", json=body).json() == {"detail": "保有銘柄が見つかりません"}
    sold_id = add_holding(sample, "11110", "1000", 100, date(2026, 6, 1), date(2026, 7, 1), "1100")
    res = client.put(f"/api/holdings/{sold_id}", json=body)
    assert res.status_code == 400
    assert res.json() == {"detail": "売却済みの行は変更できません"}


def test_sell_all(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """全部の売却は、その行に売却日と売値を入れる。"""
    holding_id = add_holding(sample, "11110", "1000", 300, date(2026, 6, 1))
    res = client.post(
        f"/api/holdings/{holding_id}/sell", json={"sell_date": "2026-07-23", "quantity": 300, "sell_price": 1200}
    )
    assert res.json()["sold_holding_id"] is None
    row = sample.execute("SELECT * FROM holding WHERE holding_id = %s", (holding_id,)).fetchone()
    assert row is not None
    assert row["sell_date"] == date(2026, 7, 23)
    assert float(row["sell_price"]) == 1200
    assert sample.execute("SELECT count(*) AS n FROM holding").fetchone() == {"n": 1}


def test_sell_part(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """一部の売却は、元の行の株数を減らし、売った株数の行を足す。"""
    holding_id = add_holding(sample, "11110", "1000", 300, date(2026, 6, 1))
    sample.execute("UPDATE holding SET note = 'メモ' WHERE holding_id = %s", (holding_id,))
    res = client.post(
        f"/api/holdings/{holding_id}/sell", json={"sell_date": "2026-07-23", "quantity": 100, "sell_price": 1200}
    ).json()
    assert res["message"] == "100株の売却を登録しました(残り 200株は保有中のままです)"
    rows = sample.execute("SELECT * FROM holding ORDER BY holding_id").fetchall()
    assert [(r["quantity"], r["sell_date"], r["note"]) for r in rows] == [
        (200, None, "メモ"),
        (100, date(2026, 7, 23), "メモ"),
    ]
    assert rows[1]["buy_date"] == date(2026, 6, 1)
    assert res["sold_holding_id"] == rows[1]["holding_id"]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"sell_date": "2026-05-31"}, "売却日は購入日以降で、今日以前の日付を入れてください"),
        ({"sell_date": "2026-10-28"}, "売却日は購入日以降で、今日以前の日付を入れてください"),
        ({"quantity": 0}, "売却株数は1〜300株にしてください"),
        ({"quantity": 301}, "売却株数は1〜300株にしてください"),
        ({"sell_price": 0}, "売値は0より大きい値を入れてください"),
    ],
)
def test_sell_bad_input(
    client: TestClient, sample: psycopg.Connection[DictRow], body: dict[str, object], message: str
) -> None:
    holding_id = add_holding(sample, "11110", "1000", 300, date(2026, 6, 1))
    base = {"sell_date": "2026-07-23", "quantity": 100, "sell_price": 1200}
    res = client.post(f"/api/holdings/{holding_id}/sell", json={**base, **body})
    assert res.status_code == 400
    assert res.json() == {"detail": message}


def test_sell_twice(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    holding_id = add_holding(sample, "11110", "1000", 100, date(2026, 6, 1), date(2026, 7, 1), "1100")
    res = client.post(
        f"/api/holdings/{holding_id}/sell", json={"sell_date": "2026-07-23", "quantity": 100, "sell_price": 1200}
    )
    assert res.json() == {"detail": "売却済みの行は変更できません"}


def test_holdings_amounts(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """保有中の金額: 1回の購入、買い増しの合計の行と購入ごとの行(買いの金額・現在の金額)。"""
    add_holding(sample, "11110", "1000", 100, date(2026, 6, 1))
    add_holding(sample, "11110", "1300", 100, date(2026, 6, 29))
    add_holding(sample, "11120", "5000", 200, date(2026, 6, 15))
    groups = {g["code"]: g for g in client.get("/api/holdings").json()["groups"]}
    current = close_of(sample, "11110")
    many = groups["11110"]
    # 合計の行: 平均買値 × 合計の株数、現在値 × 合計の株数
    assert many["buy_amount"] == pytest.approx(1150 * 200)
    assert many["current_amount"] == pytest.approx(current * 200)
    # 購入ごとの行: 買値 × 買い株数、現在値 × 買い株数
    assert [lot["buy_amount"] for lot in many["lots"]] == [100000, 130000]
    assert [lot["current_amount"] for lot in many["lots"]] == [pytest.approx(current * 100)] * 2
    # 1回の購入
    single = groups["11120"]
    assert single["buy_amount"] == 1000000
    assert single["current_amount"] == pytest.approx(close_of(sample, "11120") * 200)
    assert single["lots"][0]["buy_amount"] == 1000000


def test_holdings_amounts_no_close(client: TestClient, conn: psycopg.Connection[DictRow]) -> None:
    """現在値がない(一度も終値がない)銘柄は、現在の金額を None(画面では「-」)にする。買いの金額は出す。"""
    conn.execute("INSERT INTO stock_master (code, name, applied_date) VALUES ('11110', 'A', '2026-07-22')")
    add_holding(conn, "11110", "1000", 100, date(2026, 7, 1))
    g = client.get("/api/holdings").json()["groups"][0]
    assert g["current"] is None and g["current_amount"] is None
    assert g["buy_amount"] == 100000
    assert g["lots"][0]["buy_amount"] == 100000 and g["lots"][0]["current_amount"] is None


def test_holdings_sold_amounts(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """売却済みの金額: 買いの金額 = 買値 × 売り株数、売りの金額 = 売値 × 売り株数(売値が NULL の行は買値で数える)。"""
    add_holding(sample, "11130", "2000", 100, date(2026, 4, 14), date(2026, 6, 12), "2200")
    add_holding(sample, "11120", "500", 200, date(2026, 4, 1), date(2026, 5, 1), None)
    sold = {s["code"]: s for s in client.get("/api/holdings").json()["sold"]}
    assert (sold["11130"]["buy_amount"], sold["11130"]["sell_amount"]) == (200000, 220000)
    assert (sold["11120"]["buy_amount"], sold["11120"]["sell_amount"]) == (100000, 100000)


def _add_sold_years(conn: psycopg.Connection[DictRow]) -> dict[str, int]:
    """売却年が 2024・2025(2行)・2026 の売却済みの行と、保有中の行を1つ入れる。"""
    ids = {
        "2024": add_holding(conn, "11110", "1000", 100, date(2024, 3, 1), date(2024, 12, 31), "1100"),
        "2025a": add_holding(conn, "11120", "500", 200, date(2024, 12, 2), date(2025, 1, 1), "450"),
        "2025b": add_holding(conn, "11130", "2000", 100, date(2025, 4, 14), date(2025, 12, 31), "2300"),
        "2026": add_holding(conn, "11110", "1000", 300, date(2025, 11, 4), date(2026, 6, 12), "1200"),
    }
    add_holding(conn, "11120", "5000", 200, date(2026, 6, 15))
    return ids


def test_holdings_sold_year_default(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """sold_year を省略すると、売却日の最新の年で絞り込む。sold_count は全件のまま。"""
    ids = _add_sold_years(sample)
    body = client.get("/api/holdings").json()
    assert body["sold_years"] == [2026, 2025, 2024]
    assert body["sold_year"] == 2026
    assert [s["holding_id"] for s in body["sold"]] == [ids["2026"]]
    assert body["sold_shown_count"] == 1
    assert body["sold_count"] == 4
    assert body["sold_buy_amount"] == pytest.approx(1000 * 300)
    assert body["sold_sell_amount"] == pytest.approx(1200 * 300)
    assert body["sold_pnl_amount"] == pytest.approx(200 * 300)
    assert body["sold_pnl_rate"] == pytest.approx(0.2)
    # 保有中の内容は変わらない
    assert [g["code"] for g in body["groups"]] == ["11120"]


def test_holdings_sold_year_all(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """sold_year=all は年で絞り込まない(sold_year は None)。並びは売却日の新しい順。"""
    ids = _add_sold_years(sample)
    body = client.get("/api/holdings?sold_year=all").json()
    assert body["sold_year"] is None
    assert body["sold_years"] == [2026, 2025, 2024]
    assert [s["holding_id"] for s in body["sold"]] == [ids["2026"], ids["2025b"], ids["2025a"], ids["2024"]]
    assert (body["sold_shown_count"], body["sold_count"]) == (4, 4)
    buy = 1000 * 100 + 500 * 200 + 2000 * 100 + 1000 * 300
    sell = 1100 * 100 + 450 * 200 + 2300 * 100 + 1200 * 300
    assert body["sold_buy_amount"] == pytest.approx(buy)
    assert body["sold_sell_amount"] == pytest.approx(sell)
    assert body["sold_pnl_amount"] == pytest.approx(sell - buy)
    assert body["sold_pnl_rate"] == pytest.approx((sell - buy) / buy)


def test_holdings_sold_year_specified(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """指定した年(1月1日〜12月31日)に売った行だけを返し、合計もその行で計算する。"""
    ids = _add_sold_years(sample)
    body = client.get("/api/holdings?sold_year=2025").json()
    assert body["sold_year"] == 2025
    # 1月1日と12月31日の行は入り、前の年の12月31日の行は入らない
    assert [s["holding_id"] for s in body["sold"]] == [ids["2025b"], ids["2025a"]]
    assert (body["sold_shown_count"], body["sold_count"]) == (2, 4)
    buy = 500 * 200 + 2000 * 100
    sell = 450 * 200 + 2300 * 100
    assert body["sold_buy_amount"] == pytest.approx(buy)
    assert body["sold_sell_amount"] == pytest.approx(sell)
    assert body["sold_pnl_amount"] == pytest.approx(sell - buy)
    assert body["sold_pnl_amount"] == pytest.approx(sum(r["pnl_amount"] for r in body["sold"]))
    assert body["sold_pnl_rate"] == pytest.approx((sell - buy) / buy)
    # 売却済みの行がない年は 0件(合計は 0、損益(%)は None)
    none = client.get("/api/holdings?sold_year=2020").json()
    assert (none["sold"], none["sold_year"], none["sold_shown_count"], none["sold_count"]) == ([], 2020, 0, 4)
    assert (none["sold_buy_amount"], none["sold_pnl_rate"]) == (0.0, None)
    # include_sold=false でも件数と年は返す
    hidden = client.get("/api/holdings?include_sold=false&sold_year=2025").json()
    assert (hidden["sold"], hidden["sold_shown_count"], hidden["sold_count"]) == ([], 2, 4)


@pytest.mark.parametrize("value", ["", "ALL", "26", "20261", "2026年", "abcd", "-202", "２０２６"])
def test_holdings_sold_year_bad(client: TestClient, sample: psycopg.Connection[DictRow], value: str) -> None:
    res = client.get("/api/holdings", params={"sold_year": value})
    assert res.status_code == 400
    assert res.json() == {"detail": "売却年が正しくありません"}


def _add_calendar(conn: psycopg.Connection[DictRow]) -> None:
    """取引カレンダーを入れる(株価がある日と LAST_DAY の次の日が営業日。ほかの日は非営業日)。"""
    business = {*price_days(), LAST_DAY + timedelta(days=1)}
    day = price_days()[0]
    while day <= LAST_DAY + timedelta(days=1):
        conn.execute(
            "INSERT INTO trading_calendar (cal_date, holiday_division, is_business_day) VALUES (%s, %s, %s)"
            " ON CONFLICT (cal_date) DO UPDATE SET is_business_day = EXCLUDED.is_business_day",
            (day, "1" if day in business else "0", day in business),
        )
        day += timedelta(days=1)


def _close_on(conn: psycopg.Connection[DictRow], code: str, day: date) -> float:
    row = conn.execute("SELECT close FROM daily_price WHERE code = %s AND trade_date = %s", (code, day)).fetchone()
    assert row is not None
    return float(row["close"])


def _assert_matches_totals(client: TestClient, point: dict[str, float]) -> None:
    """グラフの最後の点が、一覧のカード(今の評価額・損益)と同じ。"""
    totals = client.get("/api/holdings").json()["totals"]
    assert point["value"] == pytest.approx(totals["value"])
    assert point["pnl"] == pytest.approx(totals["pnl_amount"])


def test_history(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """営業日ごとの評価額と損益。購入日の前の行と、売った行は含めない。終値がない日は直前の終値で補う。"""
    _add_calendar(sample)
    days = price_days()[-10:]
    add_holding(sample, "11110", "1000", 100, days[0])
    add_holding(sample, "11120", "5000", 200, days[5])
    add_holding(sample, "11130", "2000", 100, days[0], days[8], "2200")
    # 始まりの日(直前の終値を使う)と途中の日の終値を消す
    before = _close_on(sample, "11110", price_days()[-11])
    sample.execute("DELETE FROM daily_price WHERE code = '11110' AND trade_date IN (%s, %s)", (days[0], days[7]))
    points = client.get("/api/holdings/history").json()["points"]
    assert [p["date"] for p in points] == [d.isoformat() for d in days]
    assert points[0]["value"] == pytest.approx(before * 100)
    assert points[0]["pnl"] == pytest.approx((before - 1000) * 100)
    # 11120 は購入日の前の日は含めず、購入日から含める
    assert points[4]["value"] == pytest.approx(_close_on(sample, "11110", days[4]) * 100)
    a, b = _close_on(sample, "11110", days[5]), _close_on(sample, "11120", days[5])
    assert points[5]["value"] == pytest.approx(a * 100 + b * 200)
    assert points[5]["pnl"] == pytest.approx((a - 1000) * 100 + (b - 5000) * 200)
    filled = _close_on(sample, "11110", days[6]) * 100 + _close_on(sample, "11120", days[7]) * 200
    assert points[7]["value"] == pytest.approx(filled)
    _assert_matches_totals(client, points[-1])


def test_history_最新の終値の日より後に買った行も最後の点に入れる(
    client: TestClient, sample: psycopg.Connection[DictRow]
) -> None:
    _add_calendar(sample)
    add_holding(sample, "11110", "1000", 100, price_days()[-3])
    add_holding(sample, "11120", "5000", 200, LAST_DAY + timedelta(days=1))
    points = client.get("/api/holdings/history").json()["points"]
    assert points[-1]["date"] == (LAST_DAY + timedelta(days=1)).isoformat()
    assert len(points) == 4
    _assert_matches_totals(client, points[-1])


def test_history_終値がない銘柄は外す(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    _add_calendar(sample)
    sample.execute("DELETE FROM daily_price WHERE code = '11120'")
    add_holding(sample, "11120", "5000", 200, price_days()[-3])
    assert client.get("/api/holdings/history").json() == {"points": []}
    add_holding(sample, "11110", "1000", 100, price_days()[-3])
    points = client.get("/api/holdings/history").json()["points"]
    assert points[-1]["value"] == pytest.approx(close_of(sample, "11110") * 100)
    _assert_matches_totals(client, points[-1])


def test_history_empty(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """保有中の行がなければ(売却済みだけでも)空。"""
    _add_calendar(sample)
    add_holding(sample, "11130", "2000", 100, date(2026, 4, 14), date(2026, 6, 12), "2200")
    assert client.get("/api/holdings/history").json() == {"points": []}


def test_sold_history(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    """売却日ごとの累計。同じ売却日は1つの点。year を指定すると、その年の0から積み上げる。"""
    _add_sold_years(sample)
    add_holding(sample, "11120", "500", 200, date(2025, 4, 1), date(2025, 12, 31), None)
    points = client.get("/api/holdings/sold-history").json()["points"]
    assert [(p["date"], p["sell_amount"], p["pnl"]) for p in points] == [
        ("2024-12-31", 110000, 10000),
        ("2025-01-01", 200000, 0),
        ("2025-12-31", 530000, 30000),
        ("2026-06-12", 890000, 90000),
    ]
    year = client.get("/api/holdings/sold-history?year=2025").json()["points"]
    assert [(p["date"], p["sell_amount"], p["pnl"]) for p in year] == [
        ("2025-01-01", 90000, -10000),
        ("2025-12-31", 420000, 20000),
    ]
    # 最後の点は、一覧のカードの合計と同じ
    for query, last in (("sold_year=all", points[-1]), ("sold_year=2025", year[-1])):
        body = client.get(f"/api/holdings?{query}").json()
        assert last["sell_amount"] == pytest.approx(body["sold_sell_amount"])
        assert last["pnl"] == pytest.approx(body["sold_pnl_amount"])


def test_sold_history_empty(client: TestClient, sample: psycopg.Connection[DictRow]) -> None:
    add_holding(sample, "11110", "1000", 100, date(2026, 6, 1))
    assert client.get("/api/holdings/sold-history").json() == {"points": []}
    assert client.get("/api/holdings/sold-history?year=2020").json() == {"points": []}


@pytest.mark.parametrize("value", ["", "26", "2026年", "abcd"])
def test_sold_history_bad_year(client: TestClient, sample: psycopg.Connection[DictRow], value: str) -> None:
    res = client.get("/api/holdings/sold-history", params={"year": value})
    assert res.status_code == 400
    assert res.json() == {"detail": "売却年が正しくありません"}
