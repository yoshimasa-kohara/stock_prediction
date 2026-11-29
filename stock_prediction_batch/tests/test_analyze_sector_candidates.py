"""tools/analyze_sector_candidates.py のテスト(集計の関数を小さな DataFrame で確かめる)。"""

from datetime import date
from typing import Any

import pandas as pd
import pytest

import const
from tools import analyze_sector_candidates as t

BANK = ["0050"]


def _frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    base: dict[str, Any] = {
        "code": "1", "pred_date": date(2026, 10, 1), "target_date": date(2026, 10, 29), "sector33_code": "9999",
        "buy_rank": None, "buy_rank_sector": None, "change_rate": None, "verify_status": "PENDING",
        "model_version": "v1",
    }  # fmt: skip
    return pd.DataFrame([{**base, **r} for r in rows])


def _data() -> pd.DataFrame:
    v = const.VERIFY_STATUS_VERIFIED
    raw = _frame(
        [
            # 10月: 銀行2・他2。銀行の1行が買い候補、他の1行が買い候補
            {"code": "1", "sector33_code": "0050", "buy_rank": 1, "change_rate": 0.10, "verify_status": v},
            {"code": "2", "sector33_code": "0050", "change_rate": 0.00, "verify_status": v},
            {"code": "3", "buy_rank": 2, "change_rate": -0.02, "verify_status": v},
            {"code": "4", "change_rate": 0.02, "verify_status": v},
            # 11月: 銀行1・他1。どちらも買い候補で、まだ検証前
            {"code": "1", "pred_date": date(2026, 11, 2), "target_date": date(2026, 11, 30),
             "sector33_code": "0050", "buy_rank": 1, "buy_rank_sector": 1},
            {"code": "3", "pred_date": date(2026, 11, 2), "target_date": date(2026, 11, 30), "buy_rank": 2},
        ]
    )  # fmt: skip
    return t.prepare(raw, BANK)


def test_月は予測日の年月_市場の中央値は同じ対象日の全銘柄() -> None:
    df = _data()
    assert list(df["month"]) == ["2026-10"] * 4 + ["2026-11"] * 2
    # 10月の4行の change_rate(0.10, 0.00, -0.02, 0.02)の中央値は 0.01
    assert df.loc[df["month"] == "2026-10", "market_median"].tolist() == pytest.approx([0.01] * 4)
    assert df.loc[df["month"] == "2026-11", "market_median"].isna().all()


def test_業種の偏り() -> None:
    table = t.sector_bias(_data(), "buy_rank")
    oct_row = table[table["label"] == "2026-10"].iloc[0]
    # 買い候補2件のうち銀行1件 = 50%、全銘柄4件のうち銀行2件 = 50% → 偏り 1.0
    assert (oct_row["cand_n"], oct_row["cand_sector_n"]) == (2, 1)
    assert oct_row["cand_share"] == pytest.approx(0.5)
    assert oct_row["bias"] == pytest.approx(1.0)
    total = table[table["label"] == t.TOTAL_LABEL].iloc[0]
    # 全期間: 買い候補4件のうち銀行2件 = 50%、全銘柄6件のうち銀行3件 = 50%
    assert (total["all_n"], total["all_sector_n"], total["cand_n"], total["cand_sector_n"]) == (6, 3, 4, 2)


def test_業種分散の偏りと該当なしの月() -> None:
    table = t.sector_bias(_data(), "buy_rank_sector")
    # 10月は業種分散の候補がない → 割合も偏りも None(NaN)
    oct_row = table[table["label"] == "2026-10"].iloc[0]
    assert oct_row["cand_n"] == 0
    assert pd.isna(oct_row["cand_share"]) and pd.isna(oct_row["bias"])
    nov = table[table["label"] == "2026-11"].iloc[0]
    assert nov["cand_share"] == pytest.approx(1.0)
    assert nov["bias"] == pytest.approx(1.0 / 0.5)


def test_成績の指標() -> None:
    df = _data()
    cand = t.verified_candidates(df, "buy_rank")
    assert len(cand) == 2  # 11月は未検証なので入らない
    bank = t.perf_stats(cand[cand["is_sector"]])
    assert bank.n == 1
    assert bank.up_rate == pytest.approx(1.0)
    assert bank.mean_change == pytest.approx(0.10)
    assert bank.beat_rate == pytest.approx(1.0)
    assert bank.mean_diff == pytest.approx(0.09)
    other = t.perf_stats(cand[~cand["is_sector"]])
    assert (other.up_rate, other.beat_rate) == (0.0, 0.0)
    assert other.mean_diff == pytest.approx(-0.03)


def test_成績が0件のときはNone() -> None:
    s = t.perf_stats(_data().iloc[0:0])
    assert s == t.PerfStats(0, None, None, None, None)


def test_成績の表は月ごとと全期間に3区分() -> None:
    rows = t.performance_table(_data(), "buy_rank", "銀行業")
    # 検証済みの月は10月だけ。10月 + 全期間 で 3区分 × 2
    assert [r[0] for r in rows] == ["2026-10"] * 3 + [t.TOTAL_LABEL] * 3
    assert [r[1] for r in rows[:3]] == ["銀行業", "買い候補全体", "銀行業以外"]
    assert [r[2] for r in rows[:3]] == ["1", "2", "1"]


def test_最新の営業日() -> None:
    df = _data()
    assert t.latest_sector_dates(df, 5) == [date(2026, 11, 2), date(2026, 10, 1)]
    assert t.latest_sector_dates(df, 1) == [date(2026, 11, 2)]


def test_寄与の表は業種の方が大きい順() -> None:
    sector = pd.DataFrame({"a": [1.0, 3.0], "b": [0.5, 0.5], "c": [-1.0, -1.0]})
    other = pd.DataFrame({"a": [1.0], "b": [0.0], "c": [1.0]})
    values = pd.DataFrame({"a": [10.0, 20.0], "b": [1.0, 3.0], "c": [0.0, 0.0]})
    table = t.contribution_table(sector, other, values, 2)
    # 差: a = 2-1 = 1、b = 0.5-0 = 0.5、c = -1-1 = -2 → 上位2つは a、b
    assert list(table["feature"]) == ["a", "b"]
    assert table["diff"].tolist() == pytest.approx([1.0, 0.5])
    assert table["value_mean"].tolist() == pytest.approx([15.0, 2.0])
    assert table["other_mean"].tolist() == pytest.approx([1.0, 0.0])


def test_寄与の表_業種以外が空でも作れる() -> None:
    sector = pd.DataFrame({"a": [2.0]})
    table = t.contribution_table(sector, pd.DataFrame(), pd.DataFrame({"a": [5.0]}), 15)
    assert table["diff"].tolist() == pytest.approx([2.0])


@pytest.mark.parametrize(
    ("d", "months", "expected"),
    [
        (date(2026, 11, 25), 6, date(2026, 5, 25)),
        (date(2026, 3, 31), 1, date(2026, 2, 28)),
        (date(2026, 1, 15), 2, date(2025, 11, 15)),
    ],
)
def test_月をさかのぼる(d: date, months: int, expected: date) -> None:
    assert t.months_ago(d, months) == expected


def test_レポートの節は表を出す() -> None:
    df = _data()
    text = "\n".join(t.section_bias(df, "銀行業") + t.section_performance(df, "銀行業"))
    assert "### 買い候補(業種分散)" in text
    assert "| 2026-10 |" in text
    contrib = t.ContribResult(pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), [], ["2026-11-02: とばしました"])
    out = "\n".join(t.section_contrib(contrib, "銀行業", 20))
    assert "とばしました" in out and "表は出しません" in out
