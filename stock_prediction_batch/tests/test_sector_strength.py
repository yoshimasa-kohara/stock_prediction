"""core/sector_strength.py(業種の強さと除外の業種。評価の改善案 A1-10-4)のテスト。

- 業種の強さと買い候補の選び方が、tools/simulate_sector_exclusion.py(A1-10-4)と同じになる
- sector_strength の作り直し・読み込み・備考
"""

from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest
from psycopg.rows import DictRow

import const
from core import predict_core, sector_strength
from core.sector_strength import ExcludedSector
from tools import evaluate_model as ev
from tools import simulate_sector_exclusion as sim

D = date(2026, 11, 25)


def _random_day(rng: np.random.Generator, day: pd.Timestamp, n: int = 80) -> pd.DataFrame:
    """1日分の架空の特徴量の行。業種は 5 種類と、業種がない銘柄。値がない銘柄も入れる。"""
    sectors = rng.choice(["3050", "3500", "3650", "7050", "9050", None], size=n)
    ret10 = rng.normal(0, 0.06, n)
    ret10[rng.random(n) < 0.05] = np.nan
    return pd.DataFrame(
        {
            "code": [f"{1000 + i:04d}0" for i in range(n)],
            "trade_date": day,
            "sector33_code": sectors,
            "ret_5d": rng.normal(0, 0.03, n),
            "ret_10d": ret10,
            "ret_20d": rng.normal(0, 0.08, n),
        }
    )


def test_業種の強さはシミュレーションのツールと同じ値になる() -> None:
    rng = np.random.default_rng(3)
    days = [_random_day(rng, pd.Timestamp(d)) for d in ("2026-11-24", "2026-11-25")]
    data = pd.concat(days, ignore_index=True)
    # ツールは 33業種を数(列 sector33)で持ち、複数の日をまとめて計算する
    data["sector33"] = pd.to_numeric(data["sector33_code"], errors="coerce").astype(float)
    tool = data.join(ev.strength_columns(data))
    assert sim.DAYS == const.SECTOR_EXCLUDE_DAYS and sim.A1_PICK.exclude_rate == const.SECTOR_EXCLUDE_THRESHOLD
    for day in days:
        mine = sector_strength.compute_sector_strength(day)
        sub = tool.loc[tool["trade_date"] == day["trade_date"].iloc[0]]
        expected = sub.dropna(subset=["sector33"]).groupby("sector33_code")[sim.SECTOR_COL].first()
        assert list(mine["sector33_code"]) == sorted(expected.index)
        np.testing.assert_allclose(mine["strength"].to_numpy(), expected.sort_index().to_numpy())
        # 除外の業種は、ツールの「外れた業種」(weak_sectors)と同じ
        weak = {f"{int(s):04d}" for s, _ in sim.weak_sectors(sub)}
        assert sector_strength.excluded_codes(mine) == weak


def test_買い候補はシミュレーションのツールのA1と同じになる() -> None:
    rng = np.random.default_rng(5)
    n = 120
    day = _random_day(rng, pd.Timestamp("2026-11-25"), n)
    # 銀行業と非鉄金属を、市場より大きく弱くする(ツールと同じボーダー −4% で外れるように)
    offset = day["sector33_code"].map({"7050": -0.10, "3500": -0.08}).fillna(0.0)
    day["ret_10d"] = day["ret_10d"] + offset
    strength = sector_strength.compute_sector_strength(day)
    excluded = sector_strength.excluded_codes(strength)
    assert excluded == {"7050", "3500"}
    main = day.assign(
        up_prob=rng.uniform(0.4, 0.8, n),
        rel_prob=rng.uniform(0, 1, n).round(2),  # 同じ値を作り、銘柄コードの順も確かめる
        base_price=100.0,
        pred_price=rng.uniform(95, 110, n),
    )
    # ツールの候補(本番の順)に、業種の強さを付けて A1 で選ぶ
    pool, fallback = sim.candidates(main)
    assert not fallback
    by_sector = strength.set_index("sector33_code")["strength"]
    pool = pool.copy()
    pool[sim.SECTOR_COL] = pool["sector33_code"].map(by_sector).astype(float)
    pool[sim.STOCK_COL] = 0.0
    pool["sector33"] = pd.to_numeric(pool["sector33_code"], errors="coerce")
    tool_top = sim.pick_tops(pool, const.BUY_CANDIDATE_COUNT)["A1"]
    # ツールは方式R の予測を調べたものなので、方式R と比べる
    ranks = predict_core.rank_candidates(main, excluded, "R")
    assert list(ranks.index) == list(tool_top["code"])
    assert len(ranks) == const.BUY_CANDIDATE_COUNT
    # 業種がない銘柄は外さない
    assert main.loc[main["code"].isin(ranks.index), "sector33_code"].isna().any()
    assert not main.loc[main["code"].isin(ranks.index), "sector33_code"].isin(list(excluded)).any()


def test_業種の強さの計算_業種がない銘柄と値がない銘柄() -> None:
    day = pd.DataFrame(
        {
            "sector33_code": ["A", "A", "A", "B", "B", None, None, "C"],
            # 市場の中央値は、業種がない銘柄も入れた全銘柄の値(NaN を除く)の中央値 0.0
            "ret_10d": [-0.10, -0.06, -0.02, 0.0, 0.04, 0.0, 0.5, np.nan],
        }
    )
    out = sector_strength.compute_sector_strength(day)
    assert list(out["sector33_code"]) == ["A", "B", "C"]
    assert out["strength"].iloc[0] == pytest.approx(-0.06) and out["strength"].iloc[1] == pytest.approx(0.02)
    assert np.isnan(out["strength"].iloc[2])
    # A は −6% で −4% 未満なので除外。値がない C は除外しない
    assert list(out["is_excluded"]) == [True, False, False]
    # ボーダーちょうどは除外しない
    assert not sector_strength.compute_sector_strength(day, threshold=-0.06)["is_excluded"].iloc[0]


def test_文言() -> None:
    sectors = [ExcludedSector("3500", "非鉄金属", -0.116), ExcludedSector("7050", "銀行業", -0.074)]
    assert sector_strength.excluded_line(sectors) == "本日除外の業種: 非鉄金属 -11.6%、銀行業 -7.4%"
    assert sector_strength.excluded_line([]) == "本日除外の業種: なし"
    assert sector_strength.exclusion_note() == (
        "※業種の強さ = 業種の銘柄の直近10営業日の騰落率(市場比)の中央値。"
        "-4.0% 未満の業種の銘柄は、買い候補・業種分散に出しません"
    )
    assert sector_strength.weak_sector_note(-0.074) == "業種が弱い(業種の強さ -7.4%)"
    assert sector_strength.is_weak_sector_note("業種が弱い(業種の強さ -7.4%)")


def test_説明の日数とボーダーは設定値から作る(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(const, "SECTOR_EXCLUDE_DAYS", 20)
    monkeypatch.setattr(const, "SECTOR_EXCLUDE_THRESHOLD", -0.025)
    assert "直近20営業日" in sector_strength.exclusion_note()
    assert "-2.5% 未満" in sector_strength.exclusion_note()
    assert sector_strength.ret_column() == "ret_20d"


def _strength_frame(values: dict[str, float]) -> pd.DataFrame:
    out = pd.DataFrame({"sector33_code": list(values), "strength": list(values.values())})
    out["is_excluded"] = out["strength"] < const.SECTOR_EXCLUDE_THRESHOLD
    return out


def test_登録は指定日の分を消して作り直す(conn: psycopg.Connection[DictRow]) -> None:
    other = date(2026, 11, 24)
    with conn.cursor() as cur:
        sector_strength.save_sector_strength(cur, other, _strength_frame({"3050": 0.01}))
        sector_strength.save_sector_strength(cur, D, _strength_frame({"3050": 0.01, "3500": -0.05, "7050": -0.1}))
        sector_strength.save_sector_strength(cur, D, _strength_frame({"3500": -0.116, "7050": -0.074, "9050": np.nan}))
    rows = conn.execute(
        "SELECT pred_date, sector33_code, strength, is_excluded FROM sector_strength ORDER BY pred_date, sector33_code"
    ).fetchall()
    assert [(r["pred_date"], r["sector33_code"], r["is_excluded"]) for r in rows] == [
        (other, "3050", False),
        (D, "3500", True),
        (D, "7050", True),
        (D, "9050", False),
    ]
    assert rows[3]["strength"] is None  # 計算できない業種は NULL


def test_除外の業種の読み込みと備考(conn: psycopg.Connection[DictRow]) -> None:
    conn.execute(
        "INSERT INTO stock_master (code, name, sector33_code, sector33_name, applied_date) VALUES"
        " ('11110', '銀行A', '7050', '銀行業', %s), ('22220', '非鉄B', '3500', '非鉄金属', %s),"
        " ('33330', '食品C', '3050', '食料品', %s), ('44440', '業種変更D', '3050', '食料品', %s)",
        (D, D, D, D),
    )
    # 行がない日は None(この機能を入れる前の予測)。備考も出さない
    assert sector_strength.load_excluded_sectors(conn, D) is None
    assert sector_strength.weak_sector_notes_on(conn, D, ["11110"]) == {}
    with conn.cursor() as cur:
        sector_strength.save_sector_strength(cur, D, _strength_frame({"3050": 0.01}))
    assert sector_strength.load_excluded_sectors(conn, D) == []
    with conn.cursor() as cur:
        sector_strength.save_sector_strength(cur, D, _strength_frame({"3050": 0.01, "3500": -0.116, "7050": -0.074}))
    # 業種の強さの低い順
    assert sector_strength.load_excluded_sectors(conn, D) == [
        ExcludedSector("3500", "非鉄金属", -0.116),
        ExcludedSector("7050", "銀行業", -0.074),
    ]
    # 予測がある銘柄は予測した時点の33業種(44440 は予測では 7050)、ない銘柄は銘柄マスタの今の値
    conn.execute(
        "INSERT INTO prediction (code, pred_date, horizon, target_date, up_prob, rel_prob, pred_price, base_price,"
        " model_version, sector33_code, verify_status)"
        " VALUES ('44440', %s, %s, %s, 0.5, 0.5, 1, 1, 'v', '7050', 'PENDING')",
        (D, const.MAIN_HORIZON, D),
    )
    notes = sector_strength.weak_sector_notes_on(conn, D, ["11110", "22220", "33330", "44440", "99990"])
    assert notes == {
        "11110": ["業種が弱い(業種の強さ -7.4%)"],
        "22220": ["業種が弱い(業種の強さ -11.6%)"],
        "44440": ["業種が弱い(業種の強さ -7.4%)"],
    }
    assert sector_strength.weak_sector_notes_on(conn, D, []) == {}
