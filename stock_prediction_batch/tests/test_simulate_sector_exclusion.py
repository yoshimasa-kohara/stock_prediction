"""tools/simulate_sector_exclusion.py の、選び方(A1・A2 の外し方と例外)のテスト。DB は使わない。"""

from datetime import date

import numpy as np
import pandas as pd

import const
from tools import simulate_sector_exclusion as sim


def _pool(rows: list[tuple[str, float, float]]) -> pd.DataFrame:
    """(銘柄コード, 業種の強さ, 銘柄の強さ) を、本番の順に並んだ候補の表にする。"""
    return pd.DataFrame(rows, columns=["code", sim.SECTOR_COL, sim.STOCK_COL])


def test_弱い業種を外しA2は強い銘柄を残す() -> None:
    pool = _pool(
        [
            ("weak_down", -0.05, -0.01),  # 弱い業種で、銘柄も弱い: A1・A2 とも外す
            ("weak_up", -0.05, 0.01),  # 弱い業種で、銘柄はプラス: A2 は残す
            ("weak_zero", -0.05, 0.0),  # 銘柄の強さがちょうど0はプラスではないので外す
            ("border", -0.04, -0.01),  # ちょうど −4% は外さない
            ("no_sector", np.nan, -0.01),  # 業種の強さがない銘柄は判定しない
            ("next1", 0.01, 0.0),
            ("next2", 0.02, 0.0),
        ]
    )
    tops = sim.pick_tops(pool, top_n=4)
    assert list(tops["L"]["code"]) == ["weak_down", "weak_up", "weak_zero", "border"]
    assert list(tops["A1"]["code"]) == ["border", "no_sector", "next1", "next2"]
    assert list(tops["A2"]["code"]) == ["weak_up", "border", "no_sector", "next1"]
    assert list(tops["A2"]["rank"]) == [1, 2, 3, 4]


def test_本番の順は多くの銘柄でも保たれる() -> None:
    codes = [f"{i:04d}" for i in range(100)]
    tops = sim.pick_tops(_pool([(c, 0.0, 0.0) for c in codes]))
    for key in sim.KEYS:
        assert list(tops[key]["code"]) == codes[:20]


def test_予測がある行は予測した時点の業種にする() -> None:
    day = pd.Timestamp("2026-10-01")
    data = pd.DataFrame({"code": ["a", "b", "c"], "trade_date": [day] * 3, "sector33": [1.0, 2.0, 3.0]})
    preds = pd.DataFrame({"code": ["a", "b"], "pred_date": [date(2026, 10, 1)] * 2, "sector33_code": ["9", None]})
    out = sim.with_prediction_sector(data, preds)["sector33"]
    assert out.iloc[0] == 9.0
    assert np.isnan(out.iloc[1])
    assert out.iloc[2] == 3.0


def _outcome(rows: list[tuple[str, float, str]]) -> pd.DataFrame:
    """(銘柄コード, 騰落率, 検証の状態) を、同じ target_date の予測の表にして、成績の列を整える。"""
    df = pd.DataFrame(rows, columns=["code", "change_rate", "verify_status"])
    return sim.with_outcome(df.assign(pred_date=date(2026, 10, 1), target_date=date(2026, 10, 30), sector33_code="1"))


def test_市場は検証済みの行の中央値で同じ値は勝ちにしない() -> None:
    ok = const.VERIFY_STATUS_VERIFIED
    out = _outcome(
        [
            ("win", 0.03, ok),
            ("even", 0.01, ok),
            ("lose", -0.02, ok),
            ("skip", 0.50, const.VERIFY_STATUS_UNVERIFIABLE),  # 検証済みでない行は、市場にも成績にも入れない
        ]
    )
    assert list(out["market_median"]) == [0.01] * 4
    assert np.isnan(out["change_rate"].iloc[3])
    assert sim.stat_cells(out) == ["3", "66.7%", "+0.7%", "33.3%", "-0.3%"]
    results = [sim.outcome_cells(r, True)[2] for r in out.to_dict("records")]
    assert results == ["勝ち", "負け", "負け", sim.UNVERIFIABLE_LABEL]


def test_結果待ちの日は未検証として集計から外す() -> None:
    pending = _outcome([("p", np.nan, const.VERIFY_STATUS_PENDING)])
    done = _outcome([("a", 0.01, const.VERIFY_STATUS_VERIFIED), ("b", np.nan, const.VERIFY_STATUS_UNVERIFIABLE)])
    assert not sim.is_verified_day(pending)
    assert sim.is_verified_day(done)
    assert sim.outcome_cells(pending.to_dict("records")[0], False) == [sim.UNVERIFIED_LABEL] * 3
    rows = pd.concat([done.assign(verified=True), pending.assign(verified=False)])
    assert sim.verified_only(rows)["code"].tolist() == ["a", "b"]
    assert sim.swap_cells(pending)[0] == "0"
