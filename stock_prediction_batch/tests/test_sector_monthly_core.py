"""core/sector_monthly_core.py(業種 × 月の実際の騰落率と、予測の的中率。画面「業種の騰落」)のテスト。"""

from datetime import date

import pandas as pd
import psycopg
import pytest
from psycopg.rows import DictRow

import const
from core import sector_monthly_core as smc
from core.sector_monthly_core import ChangeStats, HitStats, MonthEnd


def _closes(rows: list[tuple[str, date, float | None]]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["code", "trade_date", "adj_close"])


def test_月の計算() -> None:
    assert smc.month_key(date(2026, 3, 9)) == "2026-03"
    assert smc.add_months(date(2026, 1, 1), -1) == date(2025, 12, 1)
    assert smc.add_months(date(2026, 11, 1), 2) == date(2027, 1, 1)
    assert smc.count_months("2025-12", "2026-11") == 12
    assert smc.count_months("2026-11", "2026-11") == 1


def test_騰落率の計算() -> None:
    ends = [
        MonthEnd("2026-01", date(2026, 1, 30), False),
        MonthEnd("2026-02", date(2026, 2, 27), False),
        MonthEnd("2026-03", date(2026, 3, 31), True),
    ]
    sectors: dict[str, str | None] = {"A": "3050", "B": "3050", "C": "3650", "D": None, "E": "3650"}
    closes = _closes(
        [
            ("A", date(2026, 1, 30), 100.0), ("A", date(2026, 2, 27), 110.0), ("A", date(2026, 3, 31), 99.0),
            ("B", date(2026, 1, 30), 100.0), ("B", date(2026, 2, 27), 90.0), ("B", date(2026, 3, 31), 90.0),
            ("C", date(2026, 1, 30), 100.0), ("C", date(2026, 2, 27), 100.0), ("C", date(2026, 3, 31), 120.0),
            ("D", date(2026, 1, 30), 100.0), ("D", date(2026, 2, 27), 130.0), ("D", date(2026, 3, 31), 130.0),
            # E は 2月の終値がない(2月・3月とも除く)
            ("E", date(2026, 1, 30), 100.0), ("E", date(2026, 2, 27), None), ("E", date(2026, 3, 31), 100.0),
            # 対象外の銘柄は使わない
            ("Z", date(2026, 1, 30), 100.0), ("Z", date(2026, 2, 27), 500.0),
        ]
    )  # fmt: skip
    r = smc.compute_monthly_changes(closes, ends, sectors)
    assert [m.month for m in r.months] == ["2026-02", "2026-03"]
    assert r.months[1].partial
    # 2月: A +10%、B -10% → 中央値 0、上がった 1/2、下がった 1/2
    assert r.sectors["3050"]["2026-02"] == ChangeStats(pytest.approx(0.0), 0.5, 0.5, 2)  # type: ignore[arg-type]
    # 3650 の 2月は C(0%)だけ。上がった・下がったとも 0
    assert r.sectors["3650"]["2026-02"] == ChangeStats(0.0, 0.0, 0.0, 1)
    assert r.sectors["3650"]["2026-03"].count == 1
    # 市場全体は業種がない D も入れる(2月: +10%, -10%, 0%, +30%)
    m = r.market["2026-02"]
    assert m.count == 4 and m.median == pytest.approx(0.05) and m.up_rate == 0.5 and m.down_rate == 0.25
    # 市場との差 = 業種の中央値 − 市場の中央値
    assert smc.market_diff(r, "3650", "2026-02") == pytest.approx(-0.05)
    assert smc.market_diff(r, "9999", "2026-02") is None


def test_騰落率_月がとんでいたら出さない_データがなければ空() -> None:
    ends = [MonthEnd("2026-01", date(2026, 1, 30), False), MonthEnd("2026-03", date(2026, 3, 31), False)]
    closes = _closes([("A", date(2026, 1, 30), 100.0), ("A", date(2026, 3, 31), 110.0)])
    r = smc.compute_monthly_changes(closes, ends, {"A": "3050"})
    assert r.sectors == {} and r.market == {}
    empty = smc.compute_monthly_changes(_closes([]), ends, {"A": "3050"})
    assert empty.market == {}


def _insert_stocks(conn: psycopg.Connection[DictRow]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
        INSERT INTO stock_master (code, name, market_code, market_name, sector33_code, sector33_name, applied_date)
        VALUES (%s, %s, %s, 'x', %s, %s, '2026-11-01')
        """,
            [
                ("11110", "銀行A", "0111", "3050", "銀行業"),
                ("11120", "銀行B", "0112", "3050", "銀行業"),
                ("11130", "電機A", "0113", "3650", "電気機器"),
                ("11140", "業種なし", "0111", None, None),
                ("13050", "ETF", "0109", "9999", "その他"),
            ],
        )


def _insert_price(conn: psycopg.Connection[DictRow], rows: list[tuple[date, str, float, float]]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """
        INSERT INTO daily_price (trade_date, code, open, high, low, close, volume, turnover, adj_factor,
                                 upper_limit_flag, lower_limit_flag)
        VALUES (%s, %s, %s, %s, %s, %s, 1000, 1000, %s, false, false)
        """,
            [(d, c, p, p, p, p, f) for d, c, p, f in rows],
        )


def test_騰落率_DBから読む(conn: psycopg.Connection[DictRow]) -> None:
    _insert_stocks(conn)
    rows: list[tuple[date, str, float, float]] = []
    for code, (p_sep, p_oct_mid, p_oct, p_nov) in {
        "11110": (1000, 1000, 1100, 1100),
        "11120": (2000, 2000, 1800, 1800),
        "11130": (500, 500, 550, 605),
        "11140": (300, 300, 300, 330),
        "13050": (100, 100, 900, 900),
    }.items():
        rows += [
            (date(2026, 9, 29), code, p_sep, 1.0),
            (date(2026, 9, 30), code, p_sep, 1.0),
            (date(2026, 10, 15), code, p_oct_mid, 1.0),
            (date(2026, 10, 30), code, p_oct, 1.0),
            (date(2026, 11, 26), code, p_nov, 1.0),
        ]
    # 11130 は 11-10 に 1:2 の分割(調整前の株価は半分になる)。11月の騰落率は調整して +10%
    rows = [(d, c, p / 2 if c == "11130" and d.month == 11 else p, f) for d, c, p, f in rows]
    rows.append((date(2026, 11, 10), "11130", 280.0, 0.5))
    # 11120 は 11月の終値がない(11月は除く)
    rows = [r for r in rows if not (r[1] == "11120" and r[0].month == 11)]
    _insert_price(conn, rows)
    r = smc.load_monthly_changes(conn, "2026-10", "2026-11")
    # 9月は前月としてだけ使う。11月は 11-26 まで(27日は平日なので途中)
    assert [(m.month, m.end_date, m.partial) for m in r.months] == [
        ("2026-10", date(2026, 10, 30), False),
        ("2026-11", date(2026, 11, 26), True),
    ]
    assert r.sectors["3050"]["2026-10"].median == pytest.approx(0.0)  # +10% と -10%
    assert r.sectors["3050"]["2026-11"] == ChangeStats(0.0, 0.0, 0.0, 1)
    assert r.sectors["3650"]["2026-11"].median == pytest.approx(0.10)
    # 対象外の市場(13050)は使わない。業種がない 11140 は市場全体にだけ入れる
    assert "9999" not in r.sectors
    assert r.market["2026-10"].count == 4 and r.market["2026-11"].count == 3
    assert r.market["2026-11"].median == pytest.approx(0.10)


def test_騰落率_月の最後の営業日まであれば途中ではない(conn: psycopg.Connection[DictRow]) -> None:
    _insert_stocks(conn)
    _insert_price(conn, [(date(2026, 9, 30), "11110", 100.0, 1.0), (date(2026, 10, 30), "11110", 110.0, 1.0)])
    r = smc.load_monthly_changes(conn, "2026-10", "2026-10")
    assert [(m.month, m.partial) for m in r.months] == [("2026-10", False)]
    assert r.market["2026-10"].median == pytest.approx(0.10)
    # 株価がない期間は空
    assert smc.load_monthly_changes(conn, "2020-01", "2020-03").months == []


def _insert_predictions(conn: psycopg.Connection[DictRow]) -> None:
    conn.execute(
        """
        INSERT INTO model (model_version, horizon, model_type, base_date, train_start_date, train_end_date,
                           train_rows, feature_names, file_path)
        VALUES ('v1', %s, %s, '2026-01-01', '2025-01-01', '2026-01-01', 1, '[]', 'x')
        """,
        (const.MAIN_HORIZON, const.MODEL_TYPE_UP_PROB),
    )
    # (銘柄, 予測日, 予測日数, 業種, 上昇確率, 的中, 状態)
    rows = [
        ("11110", date(2026, 9, 30), 20, "3050", 0.6, True, const.VERIFY_STATUS_VERIFIED),
        ("11110", date(2026, 10, 1), 20, "3050", 0.6, True, const.VERIFY_STATUS_VERIFIED),
        ("11120", date(2026, 10, 1), 20, "3050", 0.4, False, const.VERIFY_STATUS_VERIFIED),
        ("11110", date(2026, 10, 5), 20, "3050", 0.6, True, const.VERIFY_STATUS_VERIFIED),
        ("11120", date(2026, 10, 5), 20, "3050", 0.65, False, const.VERIFY_STATUS_VERIFIED),
        ("11130", date(2026, 10, 2), 20, "3650", 0.7, False, const.VERIFY_STATUS_VERIFIED),
        ("11140", date(2026, 10, 2), 20, None, 0.3, True, const.VERIFY_STATUS_VERIFIED),
        ("11130", date(2026, 11, 2), 20, "3650", 0.55, True, const.VERIFY_STATUS_VERIFIED),
        ("11110", date(2026, 11, 2), 20, "3050", 0.6, None, const.VERIFY_STATUS_PENDING),
        ("11110", date(2026, 10, 1), 5, "3050", 0.6, False, const.VERIFY_STATUS_VERIFIED),
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """
        INSERT INTO prediction (code, pred_date, horizon, target_date, up_prob, rel_prob, pred_price, base_price,
                                model_version, sector33_code, is_hit, verify_status)
        VALUES (%s, %s, %s, %s, %s, 0.5, 100, 100, 'v1', %s, %s, %s)
        """,
            [(c, d, h, d, u, s, hit, st) for c, d, h, s, u, hit, st in rows],
        )


def test_的中率(conn: psycopg.Connection[DictRow]) -> None:
    """的中率・件数・銘柄数は選んだ向きの予測だけ、予測を見ずに当たる割合は向きに関係なく全ての予測で数える。

    10月の銀行業(3050): 上がった(上昇予測で的中・下降予測で外れ)のは 4件のうち 3件。
    """
    _insert_stocks(conn)
    _insert_predictions(conn)
    # 初期値は上昇予測
    up = smc.load_monthly_accuracy(conn, "2026-10", "2026-11", 20)
    assert up.months == ["2026-10", "2026-11"]
    bank = up.sectors["3050"]["2026-10"]
    # 上昇予測 3件(2銘柄)のうち 2件が的中。予測を見ずに当たる割合は 3/4
    assert (bank.count, bank.codes) == (3, 2)
    assert bank.hit_rate == pytest.approx(2 / 3) and bank.base_rate == pytest.approx(0.75)
    assert bank.lift == pytest.approx(2 / 3 - 0.75)
    assert up.sectors["3650"] == {"2026-10": HitStats(0.0, 1, 1, 0.0, 0.0), "2026-11": HitStats(1.0, 1, 1, 1.0, 0.0)}
    # 合計には業種がない予測も入る(全て 6件のうち上がったのは 3件)。銘柄数は重なりを除く。
    # 検証していない行・ほかの予測日数・期間の外は数えない
    assert up.total["2026-10"] == HitStats(0.5, 4, 3, 0.5, 0.0)
    assert up.total["2026-11"] == HitStats(1.0, 1, 1, 1.0, 0.0)
    # 下降予測: 予測を見ずに当たる割合は、下がった(上がらなかった)割合
    down = smc.load_monthly_accuracy(conn, "2026-10", "2026-11", 20, smc.DIRECTION_DOWN)
    assert down.months == ["2026-10"]
    assert down.sectors["3050"] == {"2026-10": HitStats(0.0, 1, 1, 0.25, -0.25)}
    assert down.total["2026-10"] == HitStats(0.5, 2, 2, 0.5, 0.0)
    # 下降予測がない業種は入れない
    assert "3650" not in down.sectors
    with pytest.raises(ValueError, match="絞り込み"):
        smc.load_monthly_accuracy(conn, "2026-10", "2026-11", 20, "all")
    assert smc.load_sector_names(conn) == {"3050": "銀行業", "3650": "電気機器", "9999": "その他"}
