"""買い候補の並べ方の方式B(市場比と業種比の順位の割合を混ぜる。評価の改善案 B7。2026-11-27)のテスト。

- 小さな例で、手で計算した順位と一致する。同じ点数の並び
- 業種の除外(A1-10-4)と重ねたとき、順位の割合は除外の前の候補で計算する
- 業種分散の上限は今のまま
- 方式R にすると今と同じ結果
- 評価ツール(tools/evaluate_model.py)の B7-A1 の上位20と、本番の買い候補が同じになる
"""

import numpy as np
import pandas as pd
import pytest

import const
from core import predict_core
from tools import evaluate_model


def _frame() -> pd.DataFrame:
    """候補は A〜E(上昇確率60%・見込みプラス)。F は上昇確率が50%未満で対象外。

    候補の中の順位の割合(大きいほど上位):
      市場比 A 1.0、B 0.8、C 0.6、D 0.4、E 0.2
      業種比 A 0.2、B 1.0、C 0.8、D 0.6、E 0.4
    点数 = 0.7 × 市場比 + 0.3 × 業種比: A 0.76、B 0.86、C 0.66、D 0.46、E 0.26
    """
    return pd.DataFrame(
        {
            "code": ["A", "B", "C", "D", "E", "F"],
            "up_prob": [0.6, 0.6, 0.6, 0.6, 0.6, 0.4],
            "rel_prob": [0.9, 0.8, 0.7, 0.6, 0.5, 0.99],
            "sector_rel_prob": [0.4, 0.9, 0.8, 0.7, 0.6, 0.99],
            "pred_price": [101.0] * 6,
            "base_price": [100.0] * 6,
            "sector33_code": ["S1", "S1", "S1", "S1", "S2", "S1"],
        }
    )


def test_方式Bは手で計算した順位と同じ() -> None:
    assert (const.RANKING_METHOD, const.BLEND_WEIGHT_REL) == ("B", 0.7)
    main = _frame()
    scores = predict_core.blend_scores(main["rel_prob"].iloc[:5], main["sector_rel_prob"].iloc[:5])
    assert list(scores) == pytest.approx([0.76, 0.86, 0.66, 0.46, 0.26])
    # 候補の外の F は、順位の割合にも入らない(入れると点数が変わる)
    assert predict_core.rank_candidates(main).to_dict() == {"B": 1, "A": 2, "C": 3, "D": 4, "E": 5}
    # 方式R(市場比の確率が高い順)なら A が1位のまま
    assert predict_core.rank_candidates(main, method="R").to_dict() == {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5}


def test_方式Bで同じ点数は市場比の確率が大きい方を上にし同じなら銘柄コード順(monkeypatch: pytest.MonkeyPatch) -> None:
    # 重み 0.5 で、D(市場比 1.0、業種比 0.25)と C(市場比 0.75、業種比 0.5)が同じ点数 0.625。
    # 市場比の確率が大きい D が上(銘柄コードの順なら C が上)
    monkeypatch.setattr(const, "BLEND_WEIGHT_REL", 0.5)
    main = pd.DataFrame(
        {
            "code": ["D", "C", "R", "S"],
            "up_prob": [0.6] * 4,
            "rel_prob": [0.9, 0.8, 0.7, 0.6],
            "sector_rel_prob": [0.5, 0.6, 0.8, 0.7],
            "pred_price": [101.0] * 4,
            "base_price": [100.0] * 4,
        }
    )
    assert predict_core.rank_candidates(main).to_dict() == {"R": 1, "D": 2, "C": 3, "S": 4}
    # 市場比の確率も業種比の確率も同じなら、銘柄コードの小さい順
    same = pd.DataFrame(
        {
            "code": ["Y", "X", "Z"],
            "up_prob": [0.6] * 3,
            "rel_prob": [0.8, 0.8, 0.5],
            "sector_rel_prob": [0.7, 0.7, 0.5],
            "pred_price": [101.0] * 3,
            "base_price": [100.0] * 3,
        }
    )
    assert predict_core.rank_candidates(same).to_dict() == {"X": 1, "Y": 2, "Z": 3}


def test_方式Bの順位の割合は業種の除外の前の候補で計算する() -> None:
    main = _frame().assign(sector33_code=["S0", "S9", "S1", "S2", "S3", "S1"])
    # B(業種 S9)を外す。点数は除外の前のまま(A 0.76、C 0.66、D 0.46、E 0.26)なので A が1位。
    # 除外の後の候補(A・C・D・E)で計算し直すと、C(0.825)が A(0.775)より上になってしまう
    assert predict_core.rank_candidates(main, {"S9"}).to_dict() == {"A": 1, "C": 2, "D": 3, "E": 4}
    assert predict_core.rank_candidates_sector(main, {"S9"}).to_dict() == {"A": 1, "C": 2, "D": 3, "E": 4}
    after = main.loc[main["code"] != "B"]
    assert list(predict_core.rank_candidates(after).index) == ["C", "A", "D", "E"]


def test_方式Bの業種分散は同じ業種を上限までにする(monkeypatch: pytest.MonkeyPatch) -> None:
    main = _frame()
    # 方式Bの順(B・A・C・D・E)で、S1 は上から3銘柄(B・A・C)まで。D は4銘柄目なので外れ、S2 の E が入る
    assert predict_core.rank_candidates_sector(main).to_dict() == {"B": 1, "A": 2, "C": 3, "E": 4}
    monkeypatch.setattr(const, "SECTOR_CAP_PER_SECTOR", 1)
    assert predict_core.rank_candidates_sector(main).to_dict() == {"B": 1, "E": 2}
    # 33業種がない銘柄は、銘柄ごとに別の業種として扱う
    assert predict_core.rank_candidates_sector(main.assign(sector33_code=None)).to_dict() == {
        "B": 1, "A": 2, "C": 3, "D": 4, "E": 5,
    }  # fmt: skip


def test_方式Rにすると今と同じ結果(monkeypatch: pytest.MonkeyPatch) -> None:
    main = _frame()
    monkeypatch.setattr(const, "RANKING_METHOD", "R")
    # 業種比の確率は使わない(列がなくても並べられる)
    assert predict_core.rank_candidates(main).to_dict() == {"A": 1, "B": 2, "C": 3, "D": 4, "E": 5}
    plain = main.drop(columns="sector_rel_prob")
    assert predict_core.rank_candidates(plain).to_dict() == predict_core.rank_candidates(main).to_dict()
    assert predict_core.rank_candidates_sector(plain).to_dict() == {"A": 1, "B": 2, "C": 3, "E": 4}


def test_方式Bで足りない日は置き換えた候補の中で順位の割合を計算する() -> None:
    # 上昇確率50%以上が A だけで足りないので、上位25%(8銘柄の2銘柄 = A・B)に置き換える。
    # A・B の中で、市場比 A 0.5・B 1.0、業種比 A 1.0・B 0.5 → A 0.65、B 0.85
    main = pd.DataFrame(
        {
            "code": list("ABCDEFGH"),
            "up_prob": [0.55, 0.48, 0.3, 0.3, 0.3, 0.3, 0.3, 0.3],
            "rel_prob": [0.6, 0.7, 0.9, 0.9, 0.9, 0.9, 0.9, 0.9],
            "sector_rel_prob": [0.9, 0.1, 0.9, 0.9, 0.9, 0.9, 0.9, 0.9],
            "pred_price": [101.0] * 8,
            "base_price": [100.0] * 8,
        }
    )
    assert predict_core.rank_candidates(main).to_dict() == {"B": 1, "A": 2}


def test_評価ツールのB7_A1の上位20と本番の買い候補が同じ() -> None:
    """同じ予測値を、評価ツールの B7-A1 の選び方(candidate_pool → blend_pool → select_top)と、
    本番の rank_candidates に渡す。
    """
    pick = evaluate_model.VARIANTS["B7-A1"].pick
    weight = evaluate_model.VARIANTS["B7"].blend_weight
    # 評価ツールの B7-A1 は、本番と同じ重み・同じ業種の除外(A1-10-4)
    assert weight == const.BLEND_WEIGHT_REL
    assert (pick.exclude_days, pick.exclude_rate) == (const.SECTOR_EXCLUDE_DAYS, const.SECTOR_EXCLUDE_THRESHOLD)
    rng = np.random.default_rng(20261127)
    n = 300
    sectors = [f"{s:04d}" for s in rng.integers(1, 9, n) * 50]
    strength = {s: (-0.06 if s in ("0050", "0100") else 0.01) for s in set(sectors)}
    main = pd.DataFrame(
        {
            "code": [f"{10000 + i * 10}" for i in range(n)],
            "up_prob": rng.uniform(0.3, 0.8, n).round(4),
            "rel_prob": rng.uniform(0.2, 0.9, n).round(4),
            "sector_rel_prob": rng.uniform(0.2, 0.9, n).round(4),
            "base_price": rng.uniform(500, 3000, n).round(1),
            "sector33_code": sectors,
        }
    )
    main["pred_price"] = (main["base_price"] * (1 + rng.uniform(-0.05, 0.05, n))).round(4)
    excluded = {s for s, v in strength.items() if v < const.SECTOR_EXCLUDE_THRESHOLD}
    assert excluded == {"0050", "0100"}

    # 評価ツール: 1日分の行。score は混ぜる案では blend_pool が並びの番号に置き換える
    day = pd.DataFrame(
        {
            "code": main["code"],
            "score": 0.0,
            evaluate_model.COL_L_SCORE: main["rel_prob"],
            evaluate_model.COL_GL_SCORE: main["sector_rel_prob"],
            evaluate_model.COL_UP_PROB: main["up_prob"],
            evaluate_model.COL_PRED_RATE: main["pred_price"] / main["base_price"] - 1,
            "sector33": main["sector33_code"],
            evaluate_model.sector_strength_col(pick.exclude_days): main["sector33_code"].map(strength),
        }
    )
    pool = evaluate_model.candidate_pool(day, evaluate_model.FILTER_BOTH)
    assert len(pool) - pool["sector33"].isin(excluded).sum() >= 20  # 本番の足切りの置き換えが起きない
    assert pool["sector33"].isin(excluded).any()  # 除外する銘柄が候補にある
    top = evaluate_model.select_top(evaluate_model.blend_pool(pool, weight), pick)

    ranks = predict_core.rank_candidates(main, excluded)
    assert list(ranks.index) == list(top["code"])
    assert list(ranks) == list(range(1, 21))
    # 方式R(L-A1 に当たる)とは違う並びになる(混ぜた効果がある)
    assert list(predict_core.rank_candidates(main, excluded, "R").index) != list(ranks.index)
