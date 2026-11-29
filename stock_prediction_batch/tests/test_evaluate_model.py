"""tools/evaluate_model.py(予測精度の改善案の評価)のテスト。"""

import os
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psycopg
import pytest
from psycopg.rows import DictRow

import const
from common.env import resolve_path
from common.logger import get_logger, log_file_path
from core import features
from tests.sample_data import SAMPLE_CODES, insert_sample_data
from tools import evaluate_model as ev


def test_月の範囲() -> None:
    assert ev.month_ranges(date(2025, 11, 1), date(2026, 1, 1)) == [
        (date(2025, 11, 1), date(2025, 12, 1)),
        (date(2025, 12, 1), date(2026, 1, 1)),
        (date(2026, 1, 1), date(2026, 2, 1)),
    ]


def test_市場比の正解は同じ日の中央値より上がったら1() -> None:
    rows = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-01-05"] * 3 + ["2026-01-06"] * 2),
            "_target_rate": [0.03, 0.01, -0.02, -0.05, -0.01],
        }
    )
    assert ev.add_relative_target(rows)["_target_rel"].tolist() == [1, 0, 0, 0, 1]


def test_業種比_上位_等級の正解() -> None:
    rows = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-01-05"] * 5),
            "sector33": [1, 1, 2, 2, None],
            "_target_rate": [0.05, 0.01, -0.02, -0.04, 0.03],
        }
    )
    result = ev.add_comparison_targets(ev.add_relative_target(rows))
    # 業種1の中央値 0.03、業種2の中央値 -0.03。業種がない行は市場比(中央値 0.01 より上)と同じ
    assert result["_target_sector"].tolist() == [1, 0, 1, 0, 1]
    # 上位20%(5銘柄中1銘柄)
    assert result["_target_top"].tolist() == [1, 0, 0, 0, 0]
    # 5分位の等級(大きいほど上位)
    assert result["_target_grade"].tolist() == [4, 2, 1, 0, 3]


def test_隙間をあけると正解の日が確認用の初日より前の行だけを学習用にする() -> None:
    rows = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2025-06-25", "2025-06-27", "2025-06-30", "2025-07-01"]),
            "_target_date": pd.to_datetime(["2025-06-30", "2025-07-02", "2025-07-03", "2025-07-04"]),
        }
    )
    train, valid = ev.split_train_valid(rows, date(2025, 7, 1), purge=True)
    assert train["trade_date"].dt.day.tolist() == [25]
    assert valid["trade_date"].dt.day.tolist() == [1]
    train, _ = ev.split_train_valid(rows, date(2025, 7, 1), purge=False)
    assert train["trade_date"].dt.day.tolist() == [25, 27, 30]


def test_AUC() -> None:
    assert ev.auc_score(np.array([0, 0, 1, 1]), np.array([0.1, 0.2, 0.3, 0.4])) == 1.0
    assert ev.auc_score(np.array([0, 0, 1, 1]), np.array([0.4, 0.3, 0.2, 0.1])) == 0.0
    assert ev.auc_score(np.array([0, 1]), np.array([0.5, 0.5])) == 0.5
    assert np.isnan(ev.auc_score(np.array([1, 1]), np.array([0.1, 0.2])))


def test_1日分の指標() -> None:
    day = pd.DataFrame(
        {
            "score": [0.9, 0.8, 0.1, 0.2],
            "_target_rate": [0.05, -0.01, 0.0, 0.02],
            "_target_up": [1, 0, 0, 1],
            # 2番目の銘柄だけ、売買代金が少ない
            "turnover_20d_log": [20.0, 10.0, 20.0, 20.0],
        }
    )
    m = ev.daily_metrics(day, top_n=2)
    # 中央値は 0.01。上位2銘柄(0.05、-0.01)の平均は 0.02
    assert m["market_median"] == pytest.approx(0.01)
    assert m["top20_excess"] == pytest.approx(0.01)
    assert m["top20_beat"] == pytest.approx(0.5)
    # 流動性ありの上位2銘柄は 0.05、0.02
    assert m["top20_liquid_excess"] == pytest.approx(0.025)
    assert m["auc_daily"] == pytest.approx(0.75)


def test_絞り込んでから上位を選ぶ() -> None:
    day = pd.DataFrame(
        {
            "score": [0.9, 0.8, 0.7, 0.6],
            "_target_rate": [0.05, -0.01, 0.0, 0.02],
            "_target_up": [1, 0, 0, 1],
            "turnover_20d_log": [20.0, 20.0, 20.0, 20.0],
            # 1番目は上がる確率が50%未満、2番目は見込みがマイナス
            "up_prob": [0.45, 0.6, 0.55, 0.7],
            "pred_rate": [0.01, -0.02, 0.01, 0.03],
        }
    )
    # 絞り込まない: 1・2番目。上がる確率: 2・3番目。見込み: 1・3番目。両方: 3・4番目
    assert ev.candidate_pool(day, ev.FILTER_UP)["score"].tolist() == [0.8, 0.7, 0.6]
    assert ev.candidate_pool(day, ev.FILTER_PRICE)["score"].tolist() == [0.9, 0.7, 0.6]
    m = ev.daily_metrics(day, top_n=2, filter_=ev.FILTER_BOTH)
    assert m["cand_count"] == 2
    assert m["top20_return"] == pytest.approx(0.01)
    # ランクIC と AUC は全銘柄で計算するので、絞り込まない場合と同じ
    assert m["auc_daily"] == ev.daily_metrics(day, top_n=2)["auc_daily"]
    with pytest.raises(ValueError):
        ev.candidate_pool(day, "x")


def test_候補が0銘柄の日() -> None:
    day = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-01-05"] * 2 + ["2026-01-06"] * 2),
            "score": [0.9, 0.8, 0.7, 0.6],
            "_target_rate": [0.04, 0.0, -0.02, -0.04],
            "_target_up": [1, 0, 0, 0],
            "turnover_20d_log": [20.0] * 4,
            "up_prob": [0.6, 0.4, 0.3, 0.2],
            "pred_rate": [0.01] * 4,
        }
    )
    m = ev.summarize(day, ev.FILTER_UP)
    # 1日目は1銘柄(0.04)、2日目は0銘柄
    assert (m["cand_avg"], m["zero_days"]) == (0.5, 1.0)
    assert m["top20_return"] == pytest.approx(0.04)
    assert m["top20_return_cash"] == pytest.approx(0.02)


def test_改善案の設定() -> None:
    a = ev.lgbm_params(ev.VARIANTS["A"])
    assert (a["metric"], a["num_leaves"]) == ("binary_logloss", const.LGBM_PARAMS["num_leaves"])
    d = ev.lgbm_params(ev.VARIANTS["D"])
    assert (d["metric"], d["num_leaves"], d["lambda_l2"]) == ("auc", 31, 10.0)
    assert ev.VARIANTS["E"].target == ev.COL_TARGET_REL
    i = ev.lgbm_params(ev.VARIANTS["I"])
    assert (i["objective"], i["metric"], i["eval_at"]) == ("lambdarank", "ndcg", [const.BUY_CANDIDATE_COUNT])
    assert "eval_at" not in ev.lgbm_params(ev.VARIANTS["G"])
    # J・K・L は E と同じモデルを使い回す
    assert ev.VARIANTS["J"].model_key() == ev.VARIANTS["E"].model_key()
    assert ev.lgbm_params(ev.PRICE_MODEL)["objective"] == "regression"
    # M は L に特徴量の候補を足したもの。モデルは使い回さない
    m, l_ = ev.VARIANTS["M"], ev.VARIANTS["L"]
    assert m.model_key() != l_.model_key() and m.filter == l_.filter
    assert m.feature_names() == features.feature_names() + features.EXTRA_FEATURE_GROUPS["cross"]
    assert l_.feature_names() == features.feature_names()
    assert ev.helper_models(l_) == (ev.UP_MODEL, ev.PRICE_MODEL)
    up, price = ev.helper_models(m)
    assert up.extra == price.extra == ("cross",) and price.objective == "regression"
    # N は L に一目均衡表の特徴量を足したもの
    n = ev.VARIANTS["N"]
    assert n.feature_names() == features.feature_names() + features.EXTRA_FEATURE_GROUPS["ichimoku"]
    assert n.model_key() not in (l_.model_key(), m.model_key())
    assert ev.helper_models(n)[0].extra == ("ichimoku",)
    # P は L と同じモデルで並べ、絞り込みにだけ補正した上がる確率を使う
    p = ev.VARIANTS["P"]
    assert p.model_key() == l_.model_key() and p.filter == l_.filter
    up_cal, price_p = ev.helper_models(p)
    assert up_cal.calibrate and up_cal.model_key() != ev.UP_MODEL.model_key() and price_p == ev.PRICE_MODEL
    # R は L にボリンジャーバンドの収束の特徴量を足したもの
    r = ev.VARIANTS["R"]
    assert r.feature_names() == features.feature_names() + ["bb_width", "bb_squeeze"]
    assert r.model_key() not in (l_.model_key(), m.model_key(), n.model_key()) and r.filter == l_.filter
    assert ev.helper_models(r)[0].extra == ev.helper_models(r)[1].extra == ("bollinger",)
    # S は R と、収束を比べる平均の日数(120日)だけが違う
    s = ev.VARIANTS["S"]
    assert s.feature_names() == features.feature_names() + ["bb_width", "bb_squeeze_120"]
    # U は L の bb_pctb を、25日で計算した bb_pctb_25 に置き換えたもの。数と順番は同じ
    u = ev.VARIANTS["U"]
    names_u = u.feature_names()
    idx = features.feature_names().index("bb_pctb")
    assert len(names_u) == len(features.feature_names()) and names_u[idx] == "bb_pctb_25" and "bb_pctb" not in names_u
    assert u.model_key() != l_.model_key() and u.filter == l_.filter
    assert ev.helper_models(u)[0].replace == ev.helper_models(u)[1].replace == (("bb_pctb", "bb_pctb_25"),)
    assert s.model_key() != r.model_key() and s.filter == r.filter and s.target == r.target
    # O はトレンドラインからの位置、T は終値の回帰直線。2つは分けて比べる
    o, t = ev.VARIANTS["O"], ev.VARIANTS["T"]
    assert o.feature_names() == features.feature_names() + ["trend_support_gap", "trend_resist_gap"]
    assert t.feature_names() == features.feature_names() + ["trend_slope_20d", "trend_slope_60d", "trend_r2_20d"]
    assert o.model_key() != t.model_key() and o.filter == t.filter == l_.filter
    assert ev.helper_models(o)[0].extra == ("trendline",) and ev.helper_models(t)[1].extra == ("regression",)


def test_業種の効き方の改善案とfeature_contriの順番と長さ() -> None:
    l_ = ev.VARIANTS["L"]
    for key, value in (("V", 0.5), ("W", 0.2), ("X", 0.5)):
        v = ev.VARIANTS[key]
        names = v.feature_names()
        contri = ev.lgbm_params(v)["feature_contri"]
        assert len(contri) == len(names)
        assert contri == [value if n == "sector33" else 1.0 for n in names]
        assert v.filter == l_.filter and v.target == l_.target and v.model_key() != l_.model_key()
        # 補助のモデルにも、同じ効き方を使う
        for helper in ev.helper_models(v):
            assert (helper.contri, helper.extra) == (v.contri, v.extra)
            assert ev.lgbm_params(helper)["feature_contri"] == contri
    # X は特徴量が2個多く、足した特徴量の効き方は 1.0
    x = ev.VARIANTS["X"]
    assert x.feature_names() == features.feature_names() + ["sector_mkt_ret_20d", "sector_mkt_ret_60d"]
    assert len(x.feature_contri()) == 49 and x.feature_contri()[-2:] == [1.0, 1.0]
    # V と W は倍率だけが違うので、モデルは使い回さない
    assert ev.VARIANTS["V"].model_key() != ev.VARIANTS["W"].model_key()
    # 指定がない改善案には渡さない
    assert "feature_contri" not in ev.lgbm_params(l_) and "feature_contri" not in ev.lgbm_params(ev.UP_MODEL)
    with pytest.raises(ValueError):
        ev.Variant("Z", "誤り", ev.COL_TARGET_REL, "auc", True, contri=(("sector_33", 0.5),)).feature_contri()


def test_買い候補の業種の偏り() -> None:
    pred = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-01-05"] * 5 + ["2026-01-06"] * 5),
            "score": [0.9, 0.8, 0.7, 0.6, 0.1] * 2,
            "_target_rate": [0.01, 0.02, -0.01, 0.0, 0.03] * 2,
            "_target_up": [1, 1, 0, 0, 1] * 2,
            "turnover_20d_log": [20.0] * 10,
            # 上位4銘柄: 1日目は銀行業(7050)が3つ。2日目は銀行業が1つで、一番多いのは 3050 の2つ
            "sector33": [7050.0, 7050.0, 7050.0, 3050.0, 7050.0, 3050.0, 3050.0, 7050.0, np.nan, 7050.0],
        }
    )
    m = ev.daily_metrics(pred.iloc[:5], top_n=4, bank_sectors={7050.0})
    assert (m["top20_bank_share"], m["top20_max_sector_share"]) == (0.75, 0.75)
    m = ev.daily_metrics(pred.iloc[5:], top_n=4, bank_sectors={7050.0})
    assert (m["top20_bank_share"], m["top20_max_sector_share"]) == (0.25, 0.5)
    # 期間は日ごとの割合の平均。上位は20銘柄までなので、5銘柄の全てが候補(1日目はどちらも 4/5、2日目はどちらも 2/5)
    m = ev.summarize(pred, bank_sectors={7050.0})
    assert m["top20_bank_share"] == pytest.approx(0.6)
    assert m["top20_max_sector_share"] == pytest.approx(0.6)
    # 銀行業のコードがない場合、銀行業の割合は空
    assert np.isnan(ev.summarize(pred)["top20_bank_share"])
    # 候補が0銘柄の日は空
    assert all(np.isnan(v) for v in ev.sector_shares(pred.iloc[:0], {7050.0}).values())


def test_銀行業のコードは銘柄マスタから読む(conn: psycopg.Connection[DictRow]) -> None:
    assert ev.bank_sector_codes(conn) == set()
    conn.execute(
        "INSERT INTO stock_master (code, name, sector33_code, sector33_name, market_code, applied_date)"
        " VALUES ('10000', 'a', '7050', '銀行業', '0111', '2026-01-05'),"
        " ('20000', 'b', '3050', '食料品', '0111', '2026-01-05')"
    )
    assert ev.bank_sector_codes(conn) == {7050.0}


def test_引数のチェック() -> None:
    args = ev.parse_args(["--from-month", "2026-01", "--to-month", "2026-06", "--variants", "A,C", "--horizons", "5"])
    assert (args.from_month, args.variant_keys, args.horizon_list) == (date(2026, 1, 1), ["A", "C"], [5])
    with pytest.raises(SystemExit):
        ev.parse_args(["--from-month", "2026-01", "--to-month", "2026-06", "--variants", "Z"])
    with pytest.raises(SystemExit):
        ev.parse_args(["--from-month", "2026-07", "--to-month", "2026-06"])
    with pytest.raises(SystemExit):
        ev.parse_args(["--from-month", "2026/01", "--to-month", "2026-06"])


def test_学習に使う期間の引数() -> None:
    # 省略した場合は全期間(None)だけ。指定した場合は、重なりを除いて指定の順
    base = ["--from-month", "2026-01", "--to-month", "2026-06"]
    assert ev.parse_args(base).train_years_list == [None]
    assert ev.parse_args([*base, "--train-years", "5,10,5"]).train_years_list == [5, 10]
    for wrong in ("5年", "0", "-1"):
        with pytest.raises(SystemExit):
            ev.parse_args([*base, "--train-years", wrong])
    assert (ev.train_years_label(None), ev.train_years_label(5)) == ("ALL", "5")
    assert (ev.train_years_text("ALL"), ev.train_years_text("10")) == ("全期間", "10年")


def test_学習に使う期間で行を絞る() -> None:
    rows = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2020-12-31", "2021-01-04", "2025-11-28", "2025-12-26"]),
            ev.COL_TARGET_DATE: pd.to_datetime(["2021-01-08", "2021-01-12", "2025-12-05", "2026-01-05"]),
        }
    )
    month = date(2026, 1, 1)
    # 全期間: 正解の日がその月の初日より前の行
    assert len(ev.train_rows(rows, month, None)) == 3
    # 直近5年: さらに、日付が 2021-01-01(5年前)以降の行だけ
    assert list(ev.train_rows(rows, month, 5)["trade_date"].dt.strftime("%Y-%m-%d")) == ["2021-01-04", "2025-11-28"]


# L と GL の順位を混ぜる案の全て
BLEND_ALL: list[str] = ["B7", "B7-A1", "B5", "B5-A1", "B3", "B3-A1"]


def test_通しで動かすとCSVを出す(conn: psycopg.Connection[DictRow]) -> None:
    insert_sample_data(conn, date(2024, 7, 1), date(2025, 12, 26))
    assert (
        ev.main(
            [
                "--from-month",
                "2025-10",
                "--to-month",
                "2025-11",
                "--variants",
                "A,E,G,H,I,J,K,L,M,N,O,P,R,S,T,V,W,X,A1-20-2,A2-10-4,A3-20-1,C5,A2C-20-2,S0A2-20-2"
                ",GL,GL-A1,Y1,Y1-A1,Y2,Y2-A1,B7,B7-A1,B5,B5-A1,B3,B3-A1",
                "--horizons",
                "5",
            ]
        )
        == 0
    )
    files = list(Path(resolve_path(const.LOG_DIR)).glob("evaluate_????????_????.csv"))
    assert len(files) == 1
    result = pd.read_csv(files[0], encoding="utf-8-sig")
    assert list(result.columns) == ev.CSV_COLUMNS
    assert sorted(set(result["period"])) == ["2025-10", "2025-11", "ALL"]
    # --train-years を省略したので、全期間で学習した
    assert set(result["train_years"]) == {"ALL"}
    new_keys = ["A1-20-2", "A2-10-4", "A3-20-1", "C5", "A2C-20-2", "S0A2-20-2"]
    bank_keys = ["GL", "GL-A1", "Y1", "Y1-A1", "Y2", "Y2-A1"]
    assert sorted(set(result["variant"])) == sorted([*"AEGHIJKLMNOPRSTVWX", *new_keys, *bank_keys, *BLEND_ALL])
    # 混ぜた点数は確率ではないので hit_rate は空。ほかの1つの点数で計算する指標は出る
    blended = result.loc[result["variant"].isin(BLEND_ALL)]
    assert blended["hit_rate"].isna().all() and result.loc[result["variant"] == "L", "hit_rate"].notna().all()
    assert blended[["rank_ic", "auc_daily", "auc", "score_std", "trees"]].notna().all().all()
    # L の上位20から外れた銘柄は、L と業種の判定の改善案だけに出る。L は外れた銘柄なし
    excluded = result.set_index(["variant", "period"])["excluded_avg"]
    assert excluded.loc[("L", "ALL")] == 0
    assert all(excluded.loc[(k, "ALL")] >= 0 for k in new_keys) and np.isnan(excluded.loc[("M", "ALL")])
    # 選び方だけを変えた改善案は、L と同じモデル(木の本数が同じ)
    trees = result.set_index(["variant", "period"])["trees"]
    assert trees.loc[("A1-20-2", "ALL")] == trees.loc[("L", "ALL")]
    # 業種の偏りの指標が出ている(0〜1 の割合)
    assert result["top20_max_sector_share"].notna().any()
    assert result["top20_max_sector_share"].dropna().between(0, 1).all()
    log = log_file_path().read_text(encoding="utf-8")
    assert "銀行業の割合" in log and "最多の業種の割合" in log
    assert result["days"].gt(0).all()
    # O を選んだので、トレンドラインの線を引く計算も行った(線が引けない日は空なので、O の結果も出る)
    assert (result["variant"] == "O").any()
    # DB には何も書いていない
    count = conn.execute("SELECT count(*) AS n FROM model").fetchone()
    assert count is not None and count["n"] == 0


def test_学習に使う期間を比べるとCSVとログに期間を出す(conn: psycopg.Connection[DictRow]) -> None:
    insert_sample_data(conn, date(2024, 7, 1), date(2025, 12, 26))
    argv = ["--from-month", "2025-11", "--to-month", "2025-11", "--variants", "L", "--horizons", "5"]
    assert ev.main([*argv, "--train-years", "1,2"]) == 0
    files = list(Path(resolve_path(const.LOG_DIR)).glob("evaluate_????????_????.csv"))
    result = pd.read_csv(files[0], encoding="utf-8-sig", dtype={"train_years": str})
    assert sorted(set(result["train_years"])) == ["1", "2"]
    assert sorted(zip(result["train_years"], result["period"], strict=True)) == [
        ("1", "2025-11"), ("1", "ALL"), ("2", "2025-11"), ("2", "ALL"),
    ]  # fmt: skip
    # 直近1年は、全期間(約1年4か月)より学習の行が少ないので、木の本数などが違ってよい。行は出ていること
    assert result["days"].gt(0).all()
    log = log_file_path().read_text(encoding="utf-8")
    assert "学習に使う期間: 1,2" in log
    assert "学習 1年 2025-11" in log and "学習 2年 2025-11" in log
    # ログの要約(全ての月)にも学習に使う期間を出す
    assert log.count("===== 5営業日後(全ての月)=====") == 1
    assert "学習 1年 上位20の超過" in log and "学習 2年 上位20の超過" in log


def test_DBには書き込めない(conn: psycopg.Connection[DictRow], monkeypatch: pytest.MonkeyPatch) -> None:
    def write(c: psycopg.Connection[DictRow], *args: object) -> pd.DataFrame:
        c.execute(
            "INSERT INTO trading_calendar (cal_date, holiday_division, is_business_day)"
            " VALUES ('2026-01-05', '1', true)"
        )
        return pd.DataFrame()

    monkeypatch.setattr(ev, "evaluate", write)
    assert ev.main(["--from-month", "2026-01", "--to-month", "2026-01"]) == 1
    count = conn.execute("SELECT count(*) AS n FROM trading_calendar").fetchone()
    assert count is not None and count["n"] == 0


def test_株価がない場合は失敗(conn: psycopg.Connection[DictRow]) -> None:
    assert ev.main(["--from-month", "2026-01", "--to-month", "2026-01"]) == 1


# =====================================================================
# 業種の判定(改善案 A1・A2・A3・C5 など)
# =====================================================================


def test_業種の強さと銘柄の強さ() -> None:
    data = pd.DataFrame(
        {
            "trade_date": pd.to_datetime(["2026-01-05"] * 5 + ["2026-01-06"] * 2),
            "sector33": [7050.0, 7050.0, 3050.0, 3050.0, np.nan, 7050.0, 3050.0],
            # 5日・20日は特徴量 rel_ret_*(市場の中央値を引いた値)をそのまま使う
            "rel_ret_5d": [0.01, 0.03, -0.05, -0.01, 0.2, 0.0, 0.1],
            "rel_ret_20d": [0.02, 0.04, -0.06, -0.02, 0.0, -0.1, 0.1],
            # 10日は特徴量にないので、ret_10d から作る(1日目の中央値は 0.02、2日目は 0.03)
            "ret_10d": [0.0, 0.02, 0.06, -0.04, 0.03, 0.01, 0.05],
        }
    )
    s = ev.strength_columns(data)
    assert list(s.columns) == ev.STRENGTH_COLUMNS
    assert s[ev.stock_strength_col(5)].tolist() == pytest.approx([0.01, 0.03, -0.05, -0.01, 0.2, 0.0, 0.1])
    # 業種の強さは同じ日・同じ業種の銘柄の強さの中央値。業種がない行は空
    sector5 = s[ev.sector_strength_col(5)]
    assert sector5.dropna().tolist() == pytest.approx([0.02, 0.02, -0.03, -0.03, 0.0, 0.1])
    assert sector5.isna().tolist() == [False, False, False, False, True, False, False]
    assert s[ev.sector_strength_col(20)].iloc[:4].tolist() == pytest.approx([0.03, 0.03, -0.04, -0.04])
    assert s[ev.stock_strength_col(10)].tolist() == pytest.approx([-0.02, 0.0, 0.04, -0.06, 0.01, -0.02, 0.02])
    assert s[ev.sector_strength_col(10)].iloc[:4].tolist() == pytest.approx([-0.01, -0.01, -0.01, -0.01])


def test_業種の強さは先のデータを使わない(conn: psycopg.Connection[DictRow]) -> None:
    """予測日より後の株価があってもなくても、予測日までの業種の強さ・銘柄の強さは同じになる。"""
    insert_sample_data(conn, date(2025, 1, 6), date(2025, 8, 29))
    codes = sorted({c for c, _, _ in SAMPLE_CODES})
    d = date(2025, 6, 30)
    with_future = features.build_features(conn, date(2025, 8, 29), date(2025, 5, 1), codes)
    conn.execute("DELETE FROM daily_price WHERE trade_date > %s", (d,))
    without_future = features.build_features(conn, d, date(2025, 5, 1), codes)
    a = ev.strength_columns(with_future).loc[with_future["trade_date"] <= pd.Timestamp(d)]
    b = ev.strength_columns(without_future)
    assert len(a) == len(b) > 0 and a[ev.sector_strength_col(20)].notna().any()
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True), check_exact=False)


def _pick_day() -> pd.DataFrame:
    """選び方のテスト用の1日分。業種 7050 は弱く(−5%)、3050 は強い(+1%)。最後の銘柄は業種がない。"""
    n20, s20 = ev.sector_strength_col(20), ev.stock_strength_col(20)
    return pd.DataFrame(
        {
            "score": [0.9, 0.8, 0.7, 0.6, 0.5, 0.4],
            "sector33": [7050.0, 7050.0, 7050.0, 3050.0, 3050.0, np.nan],
            n20: [-0.05, -0.05, -0.05, 0.01, 0.01, np.nan],
            # 2番目の銘柄だけ、業種は弱いが銘柄は強い
            s20: [-0.02, 0.03, -0.01, 0.0, 0.02, 0.0],
        }
    )


def test_業種の強さで外す_A1とA2() -> None:
    day = _pick_day()
    # 外す前は点数の順(L と同じ)
    assert ev.select_top(day, ev.PICK_PLAIN, 3)["score"].tolist() == [0.9, 0.8, 0.7]
    # A1: −2% 未満の業種(7050)を外す。業種がない銘柄は外さない
    a1 = ev.VARIANTS["A1-20-2"].pick
    assert ev.select_top(day, a1, 3)["score"].tolist() == [0.6, 0.5, 0.4]
    # −5% は −6% 未満ではないので外さない
    assert ev.select_top(day, ev.Pick(exclude_days=20, exclude_rate=-0.06), 3)["score"].tolist() == [0.9, 0.8, 0.7]
    # A2: 銘柄の強さがプラスなら外さない
    a2 = ev.VARIANTS["A2-20-2"].pick
    assert ev.select_top(day, a2, 3)["score"].tolist() == [0.8, 0.6, 0.5]


def test_業種の強さで点数を下げる_A3() -> None:
    day = _pick_day()
    a3 = ev.VARIANTS["A3-20-2"].pick
    assert (a3.penalty_days, a3.penalty_k, a3.exclude_days) == (20, 2, 0)
    # k = 3: 7050 の銘柄は 0.15 下がる(0.75、0.65、0.55)。3050 はプラスなので下げない。業種がない銘柄も下げない
    top = ev.select_top(day, ev.Pick(penalty_days=20, penalty_k=3), 4)
    assert top["score"].tolist() == [0.9, 0.8, 0.6, 0.7]
    assert "_rank_score" not in top.columns
    # 外さないので、全ての銘柄が残る
    assert len(ev.select_top(day, a3, 10)) == len(day)


def test_同じ業種の上限_C5() -> None:
    day = pd.DataFrame(
        {
            "score": [0.9 - i * 0.01 for i in range(9)],
            "sector33": [7050.0] * 7 + [np.nan, 3050.0],
        }
    )
    top = ev.select_top(day, ev.VARIANTS["C5"].pick, 7)
    # 7050 は5銘柄まで。超えた分は次の順位の銘柄(業種なし、3050)で埋める
    assert top["sector33"].isna().sum() == 1 and (top["sector33"] == 7050.0).sum() == 5 and len(top) == 7
    # A1C は外したうえで上限をかける
    pick = ev.VARIANTS["A1C-20-2"].pick
    assert (pick.exclude_days, pick.exclude_rate, pick.sector_cap) == (20, -0.02, 5)


def test_業種の判定の改善案の設定() -> None:
    l_ = ev.VARIANTS["L"]
    keys = [k for k in ev.VARIANTS if k.startswith(("A1", "A2", "A3", "C5", "S0"))]
    assert len(keys) == 6 + 6 + 4 + 1 + 2 + 1
    for key in keys:
        v = ev.VARIANTS[key]
        assert v.filter == l_.filter and not v.pick.is_plain() and ev.needs_base(v)
        if key != "S0A2-20-2":
            # L と同じモデルを使い回す
            assert v.model_key() == l_.model_key() and ev.helper_models(v) == ev.helper_models(l_)
    s0 = ev.VARIANTS["S0A2-20-2"]
    assert s0.pick == ev.VARIANTS["A2-20-2"].pick and s0.model_key() != l_.model_key()
    assert "sector33" not in s0.feature_names() and len(s0.feature_names()) == len(l_.feature_names()) - 1
    assert all("sector33" not in h.feature_names() for h in ev.helper_models(s0))
    assert ev.needs_base(l_) and not ev.needs_base(ev.VARIANTS["M"])


def test_Lの上位20から外れた銘柄() -> None:
    day = _pick_day()
    day["_target_rate"] = [0.05, -0.01, 0.0, 0.02, 0.01, 0.03]
    day["_target_up"] = [1, 0, 0, 1, 1, 1]
    day["turnover_20d_log"] = 20.0
    day["up_prob"] = 0.6
    day["pred_rate"] = 0.01
    # L の予測(ここでは同じ値)
    day[ev.COL_BASE_SCORE] = day["score"]
    day[ev.COL_BASE_UP_PROB] = 0.6
    day[ev.COL_BASE_PRED_RATE] = 0.01
    # A1-20-2 の上位3は 0.6、0.5、0.4。L の上位3(0.9、0.8、0.7)は全て外れ、市場の中央値(0.015)に勝ったのは1つ
    m = ev.daily_metrics(day, top_n=3, filter_=ev.FILTER_BOTH, pick=ev.VARIANTS["A1-20-2"].pick)
    assert (m["excluded_count"], m["excluded_beat_count"]) == (3.0, 1.0)
    # L 自身は外れた銘柄なし
    m = ev.daily_metrics(day, top_n=3, filter_=ev.FILTER_BOTH)
    assert (m["excluded_count"], m["excluded_beat_count"]) == (0.0, 0.0)
    # 期間の集計: 外れた銘柄の数は1日あたりの平均、勝った割合は全ての外れた銘柄で数える
    two = pd.concat(
        [day.assign(trade_date=pd.Timestamp("2026-01-05")), day.assign(trade_date=pd.Timestamp("2026-01-06"))]
    )
    s = ev.summarize(two, ev.FILTER_BOTH, pick=ev.VARIANTS["A1-20-2"].pick)
    assert (s["excluded_avg"], s["excluded_beat"]) == pytest.approx((3.0, 1 / 3))
    # L の予測の列がない場合は空
    s = ev.summarize(two.drop(columns=[ev.COL_BASE_SCORE]), ev.FILTER_BOTH)
    assert np.isnan(s["excluded_avg"]) and np.isnan(s["excluded_beat"])


# =====================================================================
# 銀行業に偏る件の対策案(GL・Y1・Y2 と、業種の除外を重ねた -A1)
# =====================================================================


def test_GL_Y1_Y2の正解と特徴量() -> None:
    l_ = ev.VARIANTS["L"]
    base = features.feature_names()
    op = ["op_yoy", "op_progress", "op_forecast_revision"]
    # GL は正解だけが違う(G と同じモデル)。絞り込みと補助のモデルは L と同じ
    gl = ev.VARIANTS["GL"]
    assert (gl.target, gl.metric, gl.purge, gl.filter) == (ev.COL_TARGET_SECTOR, "auc", True, ev.FILTER_BOTH)
    assert gl.feature_names() == base and gl.model_key() == ev.VARIANTS["G"].model_key()
    assert ev.helper_models(gl) == ev.helper_models(l_)
    # Y1 は営業利益の3つを外す
    y1 = ev.VARIANTS["Y1"]
    assert sorted(ev.OP_FEATURES) == sorted(op)
    assert y1.feature_names() == [n for n in base if n not in op] and len(y1.feature_names()) == len(base) - 3
    # Y2 は同じ位置で経常利益版に置き換える
    y2 = ev.VARIANTS["Y2"]
    odp = {"op_yoy": "odp_yoy", "op_progress": "odp_progress", "op_forecast_revision": "odp_forecast_revision"}
    assert y2.feature_names() == [odp.get(n, n) for n in base]
    for v in (y1, y2):
        assert (v.target, v.filter) == (l_.target, l_.filter) and v.model_key() != l_.model_key()
        # 補助のモデルも同じ特徴量
        assert all(h.feature_names() == v.feature_names() for h in ev.helper_models(v))


def test_業種の除外を重ねた案は元の案とモデルを使い回す() -> None:
    pick = ev.VARIANTS["A1-10-4"].pick
    assert (pick.exclude_days, pick.exclude_rate, pick.keep_strong, pick.sector_cap) == (10, -0.04, False, 0)
    for key in ("GL", "V", "W", "X", "Y1", "Y2"):
        original, stacked = ev.VARIANTS[key], ev.VARIANTS[f"{key}-A1"]
        assert stacked.key == f"{key}-A1" and stacked.pick == pick and original.pick.is_plain()
        assert stacked.title.startswith(original.title) and "−4%" in stacked.title
        assert stacked.model_key() == original.model_key() and stacked.filter == original.filter
        assert [h.model_key() for h in ev.helper_models(stacked)] == [h.model_key() for h in ev.helper_models(original)]


def test_同じモデルは1回だけ学習する(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[object, ...]] = []

    def fake(
        train_all: pd.DataFrame, test: pd.DataFrame, variant: ev.Variant, valid_start: date
    ) -> tuple[np.ndarray, int]:
        calls.append(variant.model_key())
        return np.zeros(len(test)), 1

    monkeypatch.setattr(ev, "fit_predict", fake)
    cache: ev.PredictCache = {}
    empty = pd.DataFrame()
    for key in ("L", "A1-10-4", "GL", "GL-A1"):
        ev.predict_columns(cache, ev.VARIANTS[key], empty, empty, date(2025, 1, 1))
    # L の3つ(市場比、上がる確率、予測株価)と、GL の業種比の1つだけ
    assert len(calls) == len(set(calls)) == 4


# =====================================================================
# L と GL の順位を混ぜる案(B7・B5・B3 と -A1)
# =====================================================================


def test_混ぜる案の設定() -> None:
    l_ = ev.VARIANTS["L"]
    for key, weight in (("B7", 0.7), ("B5", 0.5), ("B3", 0.3)):
        b, stacked = ev.VARIANTS[key], ev.VARIANTS[f"{key}-A1"]
        assert (b.blend_weight, stacked.blend_weight) == (weight, weight)
        assert b.pick.is_plain() and stacked.pick == ev.VARIANTS["A1-10-4"].pick
        for v in (b, stacked):
            # 絞り込みと補助のモデルは L と同じ
            assert v.filter == l_.filter and ev.helper_models(v) == ev.helper_models(l_)
    assert all(v.blend_weight is None for k, v in ev.VARIANTS.items() if k not in BLEND_ALL)


def test_混ぜた点数と順位は手計算と同じ() -> None:
    l_score = pd.Series([0.90, 0.80, 0.70, 0.60])
    gl_score = pd.Series([0.10, 0.40, 0.30, 0.20])
    # 順位の割合: L は 1、0.75、0.5、0.25。GL は 0.25、1、0.75、0.5
    assert ev.blend_scores(l_score, gl_score, 0.7).tolist() == pytest.approx([0.775, 0.825, 0.575, 0.325])
    assert ev.blend_scores(l_score, gl_score, 0.3).tolist() == pytest.approx([0.475, 0.925, 0.675, 0.425])
    # 日付を渡すと日ごとに順位を付ける
    day = pd.Series(["a", "a", "b", "b"])
    assert ev.blend_scores(l_score, gl_score, 0.5, day).tolist() == pytest.approx([0.75, 0.75, 1.0, 0.5])
    # 同じ点数は平均の順位(L の割合は 0.75、0.75)
    tied = ev.blend_scores(pd.Series([0.5, 0.5]), pd.Series([0.1, 0.2]), 0.5)
    assert tied.tolist() == pytest.approx([0.625, 0.875])
    pool = pd.DataFrame({ev.COL_L_SCORE: l_score, ev.COL_GL_SCORE: gl_score, "score": 0.0})
    ordered = ev.blend_pool(pool, 0.7)
    assert ordered.index.tolist() == [1, 0, 2, 3]
    assert ordered[ev.COL_BLEND_SCORE].tolist() == pytest.approx([0.825, 0.775, 0.575, 0.325])
    assert ev.select_top(ordered, ev.PICK_PLAIN, 2).index.tolist() == [1, 0]
    assert ev.blend_pool(pool.iloc[:0], 0.7).empty


@pytest.mark.parametrize("top_n", [1, 2, 3])
def test_混ぜた点数が同じ場合はLの点数が大きい方が上(top_n: int) -> None:
    # 重み 0.5 で、順位の割合(L、GL)は (1/3, 1)、(1, 1/3)、(2/3, 2/3)。混ぜた点数は全て同じになる
    pool = pd.DataFrame({ev.COL_L_SCORE: [0.1, 0.3, 0.2], ev.COL_GL_SCORE: [0.9, 0.7, 0.8], "score": 0.0})
    ordered = ev.blend_pool(pool, 0.5)
    assert ordered[ev.COL_BLEND_SCORE].nunique() == 1
    assert ev.select_top(ordered, ev.PICK_PLAIN, top_n).index.tolist() == [1, 2, 0][:top_n]
    # 業種の除外を重ねる選び方でも、同じ順
    ordered = ordered.assign(**{ev.sector_strength_col(10): 0.0})
    assert ev.select_top(ordered, ev.VARIANTS["B5-A1"].pick, top_n).index.tolist() == [1, 2, 0][:top_n]


def _random_day(size: int = 60) -> pd.DataFrame:
    """L と GL の順位がばらばらな1日分。L の点数には同じ値もある。"""
    rng = np.random.default_rng(1)
    rate = rng.normal(0, 0.05, size)
    l_score = rng.integers(0, 20, size) / 20
    return pd.DataFrame(
        {
            "score": l_score,
            ev.COL_L_SCORE: l_score,
            ev.COL_GL_SCORE: rng.random(size),
            "up_prob": 0.6,
            "pred_rate": 0.01,
            "_target_rate": rate,
            "_target_up": (rate > 0).astype(int),
            "turnover_20d_log": rng.choice([10.0, 20.0], size),
        }
    )


def test_重み1ならLと同じ上位20() -> None:
    day = _random_day()
    pool = ev.candidate_pool(day, ev.FILTER_BOTH)
    assert len(pool) > ev.TOP_N
    expected = ev.select_top(pool, ev.PICK_PLAIN)
    actual = ev.select_top(ev.blend_pool(pool, 1.0), ev.PICK_PLAIN)
    assert actual.index.tolist() == expected.index.tolist()
    a = ev.daily_metrics(day, filter_=ev.FILTER_BOTH, blend_weight=1.0)
    b = ev.daily_metrics(day, filter_=ev.FILTER_BOTH)
    assert a == pytest.approx(b, nan_ok=True)
    # 重みを変えると、選ぶ銘柄は変わる
    other = ev.select_top(ev.blend_pool(pool, 0.3), ev.PICK_PLAIN)
    assert set(other.index) != set(expected.index)


def test_順位の割合は候補の中で計算しランクICとAUCは列scoreで計算する() -> None:
    day = pd.DataFrame(
        {
            # 全銘柄の順位で混ぜた点数の代わり(ランクIC と AUC はこの列で計算する)
            "score": [0.1, 0.2, 0.4, 0.3],
            # 1番目は絞り込みで外れる。L は一番下で、GL は2番目と3番目の間
            ev.COL_L_SCORE: [0.5, 0.9, 0.8, 0.1],
            ev.COL_GL_SCORE: [0.2, 0.1, 0.3, 0.05],
            "up_prob": [0.4, 0.6, 0.6, 0.6],
            "pred_rate": [0.01] * 4,
            "_target_rate": [-0.05, -0.01, 0.02, 0.0],
            "_target_up": [0, 0, 1, 1],
            "turnover_20d_log": [20.0] * 4,
        }
    )
    # 候補(2〜4番目)の中の割合は、L が 1、2/3、1/3、GL が 2/3、1、1/3。重み 0.5 では2番目と3番目が同じ点数になり、
    # L の点数が大きい2番目が上。全銘柄の中の割合で計算すると GL の差が開いて、3番目が上になる
    pool = ev.blend_pool(ev.candidate_pool(day, ev.FILTER_BOTH), 0.5)
    assert pool.index.tolist() == [1, 2, 3]
    assert pool[ev.COL_BLEND_SCORE].tolist() == pytest.approx([5 / 6, 5 / 6, 1 / 3])
    everyone = ev.blend_scores(day[ev.COL_L_SCORE], day[ev.COL_GL_SCORE], 0.5)
    assert everyone[2] > everyone[1]
    m = ev.daily_metrics(day, top_n=1, filter_=ev.FILTER_BOTH, blend_weight=0.5)
    assert m["top20_return"] == pytest.approx(-0.01)
    assert m["cand_count"] == 1.0
    # 列 score の順は、騰落率の順と同じ
    assert m["auc_daily"] == 1.0
    assert m["rank_ic"] == pytest.approx(1.0)


def test_混ぜる案の業種の除外は並べる前の候補にかける() -> None:
    day = _pick_day()
    day[ev.COL_L_SCORE] = day["score"]
    # GL の順位は L の逆
    day[ev.COL_GL_SCORE] = [0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
    day = day.assign(_target_rate=[0.05, -0.01, 0.0, 0.02, 0.01, 0.03], _target_up=1, turnover_20d_log=20.0)
    day = day.assign(up_prob=0.6, pred_rate=0.01)
    pool = ev.blend_pool(ev.candidate_pool(day, ev.FILTER_BOTH), 0.7)
    # 重み 0.7 では L の順のまま。除外する前の上位2は、弱い業種(7050)の銘柄
    assert ev.select_top(pool, ev.PICK_PLAIN, 2).index.tolist() == [0, 1]
    # 上位2を選んだ後に外すのではなく、外してから2銘柄を選ぶので、件数は減らずに次の順位の銘柄が入る
    pick = ev.Pick(exclude_days=20, exclude_rate=-0.02)
    top = ev.select_top(pool, pick, 2)
    assert top.index.tolist() == [3, 4]
    # 残った銘柄の混ぜた点数は、除外しない場合と同じ(順位の割合は除外する前の候補で計算する)
    assert top[ev.COL_BLEND_SCORE].tolist() == pool.loc[[3, 4], ev.COL_BLEND_SCORE].tolist()
    m = ev.daily_metrics(day, top_n=2, filter_=ev.FILTER_BOTH, pick=pick, blend_weight=0.7)
    assert m["cand_count"] == 2.0
    assert m["top20_return"] == pytest.approx(0.015)


@pytest.mark.parametrize(
    "keys",
    [
        # L・GL を同じ実行に入れない場合も、L の3つ(市場比、上がる確率、予測株価)と GL の1つを1回ずつ
        ["B7", "B7-A1", "B5", "B5-A1", "B3", "B3-A1"],
        ["L", "A1-10-4", "GL", "GL-A1", "B7", "B7-A1", "B5", "B5-A1", "B3", "B3-A1"],
        ["B7", "B3-A1", "GL", "L"],
    ],
)
def test_混ぜる案はLとGLのモデルを使い回す(monkeypatch: pytest.MonkeyPatch, keys: list[str]) -> None:
    calls: list[tuple[object, ...]] = []
    l_key, gl_key = ev.VARIANTS["L"].model_key(), ev.VARIANTS["GL"].model_key()
    values = {l_key: [0.1, 0.2, 0.9, 0.8], gl_key: [0.4, 0.3, 0.1, 0.2]}

    def fake(
        train_all: pd.DataFrame, test: pd.DataFrame, variant: ev.Variant, valid_start: date
    ) -> tuple[np.ndarray, int]:
        calls.append(variant.model_key())
        return np.array(values.get(variant.model_key(), [0.5] * 4)), 30 if variant.model_key() == gl_key else 11

    monkeypatch.setattr(ev, "fit_predict", fake)
    cache: ev.PredictCache = {}
    test = pd.DataFrame({"trade_date": pd.to_datetime(["2026-01-05"] * 2 + ["2026-01-06"] * 2)})
    results = {key: ev.predict_columns(cache, ev.VARIANTS[key], pd.DataFrame(), test, date(2025, 1, 1)) for key in keys}
    assert len(calls) == len(set(calls)) == 4
    columns, rounds = results["B7"]
    assert columns[ev.COL_L_SCORE].tolist() == values[l_key]
    assert columns[ev.COL_GL_SCORE].tolist() == values[gl_key]
    # 指標に使う点数は、日ごとの全銘柄の中の順位の割合を混ぜたもの
    assert columns["score"].tolist() == pytest.approx([0.65, 0.85, 0.85, 0.65])
    assert set(columns) == {"score", ev.COL_L_SCORE, ev.COL_GL_SCORE, ev.COL_UP_PROB, ev.COL_PRED_RATE}
    # 木の本数は L と GL の平均
    assert rounds == 20.5


# =====================================================================
# 途中保存と再開
# =====================================================================

RESUME_VARIANTS: str = "L,A1-10-4,Y2,Y2-A1,B5,B5-A1"


def _argv(out: Path, *extra: str, variants: str = RESUME_VARIANTS) -> list[str]:
    return ["--from-month", "2025-09", "--to-month", "2025-11", "--variants", variants, "--horizons", "5",
            "--train-years", "5", "--out", str(out), *extra]  # fmt: skip


def _read(out: Path) -> pd.DataFrame:
    return pd.read_csv(out, encoding="utf-8-sig", dtype={"train_years": str})


def _insert_resume_data(conn: psycopg.Connection[DictRow]) -> None:
    insert_sample_data(conn, date(2024, 7, 1), date(2025, 12, 26))
    conn.execute("UPDATE fin_summary SET odp = op, f_odp = f_op")


def test_途中で止めて再開した結果は通しの結果と同じ(
    conn: psycopg.Connection[DictRow], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _insert_resume_data(conn)
    full, part = tmp_path / "full.csv", tmp_path / "part.csv"
    assert ev.main(_argv(full)) == 0
    original = ev.evaluate_unit

    def stop_at_second(*args: Any) -> None:
        if args[1] == (date(2025, 10, 1), date(2025, 11, 1)):
            raise KeyboardInterrupt
        original(*args)

    monkeypatch.setattr(ev, "evaluate_unit", stop_at_second)
    assert ev.main(_argv(part)) == 1
    # 止めた所までの月の結果が残り、ALL の行はまだない
    partial = _read(part)
    assert list(partial.columns) == ev.CSV_COLUMNS
    assert list(partial["period"]) == ["2025-09"] * 6
    assert part.read_bytes().startswith(b"\xef\xbb\xbf") and part.read_bytes().count(b"\xef\xbb\xbf") == 1
    assert "中断しました" in log_file_path().read_text(encoding="utf-8")

    # 再開する。後から収集した日が増えても、最初に実行したときの日までの株価を使う
    monkeypatch.setattr(ev, "evaluate_unit", original)
    first_day, last_day = ev.data_range(conn)
    monkeypatch.setattr(ev, "data_range", lambda c: (first_day, date(2026, 1, 30)))
    build = features.build_features
    base_dates: list[date] = []

    def spy(*args: Any, **kwargs: Any) -> pd.DataFrame:
        base_dates.append(args[1])
        return build(*args, **kwargs)

    monkeypatch.setattr(features, "build_features", spy)
    assert ev.main(_argv(part, "--resume")) == 0
    assert base_dates == [last_day]
    assert part.read_bytes() == full.read_bytes()
    assert (tmp_path / "part_days.csv").read_bytes() == (tmp_path / "full_days.csv").read_bytes()
    result = _read(part)
    assert list(result["period"]) == ["2025-09", "2025-10", "2025-11", "ALL"] * 6
    assert result.loc[result["variant"] == "B5", "hit_rate"].isna().all()
    assert list(result["variant"].drop_duplicates()) == RESUME_VARIANTS.split(",")
    assert not list(tmp_path.rglob("*.tmp"))
    # 全部終わったファイルを再開しても、特徴量は計算せず、同じ内容になる
    assert ev.main(_argv(part, "--resume")) == 0
    assert base_dates == [last_day] and part.read_bytes() == full.read_bytes()


def test_書き足しの途中で止めた月は計算し直す(
    conn: psycopg.Connection[DictRow], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """日ごとの指標を書いた後、指標の表を書く前に止めた場合。"""
    _insert_resume_data(conn)
    full, part = tmp_path / "full.csv", tmp_path / "part.csv"
    assert ev.main(_argv(full, variants="L")) == 0
    original = ev.write_atomic
    writes: list[str] = []

    def stop(path: Path, content: bytes, logger: Any = None) -> None:
        if path == part:
            writes.append(path.name)
            # 1回目は見出しの行、2回目は1か月目。3回目の、2か月目を書くところで止める
            if len(writes) == 3:
                raise KeyboardInterrupt
        original(path, content, logger)

    monkeypatch.setattr(ev, "write_atomic", stop)
    assert ev.main(_argv(part, variants="L")) == 1
    assert list(_read(part)["period"]) == ["2025-09"]
    days = pd.read_csv(tmp_path / "part_days.csv", encoding="utf-8-sig")
    assert sorted(set(days["period"])) == ["2025-09", "2025-10"]
    monkeypatch.setattr(ev, "write_atomic", original)
    assert ev.main(_argv(part, "--resume", variants="L")) == 0
    assert part.read_bytes() == full.read_bytes()
    assert (tmp_path / "part_days.csv").read_bytes() == (tmp_path / "full_days.csv").read_bytes()


def test_再開の条件が合わない場合と上書きはエラー(conn: psycopg.Connection[DictRow], tmp_path: Path) -> None:
    insert_sample_data(conn, date(2024, 7, 1), date(2025, 12, 26))
    out = tmp_path / "a.csv"
    # 出力するファイルがない場合の --resume は、最初から実行する
    assert ev.main(_argv(out, "--resume", variants="L")) == 0
    saved = out.read_bytes()
    # --resume を付けないと、既にあるファイルは上書きしない
    assert ev.main(_argv(out, variants="L")) == 1
    wrong = [
        ("--from-month", "2025-10"),
        ("--to-month", "2025-10"),
        ("--variants", "L,C5"),
        ("--horizons", "10"),
        ("--train-years", "10"),
    ]
    for name, value in wrong:
        argv = _argv(out, "--resume", variants="L")
        argv[argv.index(name) + 1] = value
        assert ev.main(argv) == 1, name
        assert out.read_bytes() == saved
    assert "指定した条件が、既存のファイルと合わない" in log_file_path().read_text(encoding="utf-8")
    # 条件のファイルがない場合は再開できない
    (tmp_path / "a_conditions.json").unlink()
    assert ev.main(_argv(out, "--resume", variants="L")) == 1
    assert out.read_bytes() == saved


def test_ALLの行は全ての月をまとめて計算した値と同じ(tmp_path: Path) -> None:
    """日ごとの指標と、区切りごとの予測のファイルから計算しても、全部の予測から直接計算した値と同じになる。"""
    rng = np.random.default_rng(0)
    logger = get_logger("テスト", date(2026, 1, 5))
    store = ev.ResultStore(tmp_path / "s.csv")
    conditions = {
        "from_month": "2025-10", "to_month": "2025-11", "variants": ["E"], "horizons": [5], "train_years": ["ALL"],
    }  # fmt: skip
    store.prepare(conditions, (date(2025, 1, 6), date(2025, 12, 26)), logger)
    preds: list[pd.DataFrame] = []
    for period in ("2025-10", "2025-11"):
        rates = rng.normal(0, 0.05, 150)
        pred = pd.DataFrame(
            {
                "trade_date": pd.to_datetime([f"{period}-0{i % 3 + 1}" for i in range(150)]),
                "score": rng.random(150),
                "_target_rate": rates,
                "_target_up": (rates > 0).astype(int),
                "turnover_20d_log": 20.0,
            }
        )
        preds.append(pred)
        daily = ev.daily_table(pred)
        record = {"variant": "E", "title": "t", "horizon": 5, "train_years": "ALL", "period": period, "trees": 10}
        daily["trade_date"] = daily["trade_date"].dt.strftime("%Y-%m-%d")
        labels = pd.DataFrame({"horizon": 5, "train_years": "ALL", "variant": "E", "period": period}, index=daily.index)
        arrays = {"target_up": pred["_target_up"].to_numpy(), "score:E": pred["score"].to_numpy()}
        store.append(
            (5, "ALL", period), [{**record, **ev.summarize(pred)}], pd.concat([labels, daily], axis=1), arrays, logger
        )
    result = store.finalize(["2025-10", "2025-11"], ["E"], [5], ["ALL"], logger)
    expected = ev.summarize(pd.concat(preds, ignore_index=True))
    row = result.loc[result["period"] == "ALL"].iloc[0]
    for name, value in expected.items():
        assert row[name] == pytest.approx(value, abs=1e-6, nan_ok=True), name


def test_書き込み先を開いていたらやり直す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replace = os.replace
    failures = [PermissionError(), PermissionError()]

    def locked(src: Path, dst: Path) -> None:
        if failures:
            raise failures.pop()
        replace(src, dst)

    monkeypatch.setattr(os, "replace", locked)
    monkeypatch.setattr(ev, "REPLACE_RETRY_WAIT_SEC", 0)
    ev.write_atomic(tmp_path / "x.csv", b"abc")
    assert (tmp_path / "x.csv").read_bytes() == b"abc" and not failures
    assert not list(tmp_path.glob("*.tmp"))


def test_途中保存の引数() -> None:
    base = ["--from-month", "2026-01", "--to-month", "2026-06"]
    args = ev.parse_args([*base, "--out", "logs/a.csv", "--resume"])
    assert (args.out, args.resume) == ("logs/a.csv", True)
    assert (ev.parse_args(base).out, ev.parse_args(base).resume) == ("", False)
    with pytest.raises(SystemExit):
        ev.parse_args([*base, "--resume"])
