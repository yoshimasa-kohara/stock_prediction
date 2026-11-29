"""予測精度の改善案を、同じ条件で比べる評価用のスクリプト(精度改善の段階0)。

本番のバッチからは呼ばない。DB は読み取り専用で使い、モデルのファイルも保存しない。

  1. DB にある全ての期間の特徴量を、本番と同じ features.build_features で1回だけ計算する。
  2. 評価する月ごとに、「正解の日(N営業日後)がその月の初日より前の行」だけで学習し、その月の各日を予測する
     (ウォークフォワード。未来のデータを学習に使わない)。
  3. 改善案(VARIANTS)ごと・予測日数ごとに、上昇確率用のモデルだけを学習して、買い候補(上位20銘柄)が
     市場(全銘柄の中央値)に勝ったかなどの指標を計算し、logs/evaluate_YYYYMMDD_HHMM.csv に出す
     (--out で変えられる)。
  4. 改善案 J・K・L は、市場比の順位(E と同じモデル)で並べる前に、補助のモデル(上がる確率、予測株価)で
     買い候補を絞り込む。絞り込んだ結果、20銘柄に届かない日や0銘柄の日もある。
  5. 改善案 M・N・R は、本番の方式R(改善案 L と同じ)に、特徴量の候補(features.EXTRA_FEATURE_GROUPS)を足したもの。
     L と比べて、特徴量を足すかを決める。M: 移動平均のクロス、N: 一目均衡表、
     R・S: ボリンジャーバンドの収束(R は過去60日、S は過去120日の幅の平均と比べる)、
     O: トレンドラインからの位置、T: 終値の回帰直線。
     改善案の R と、買い候補の方式R(RANKING_METHOD)は別のもの。
     U は、L の特徴量 bb_pctb(ボリンジャーバンドの %b。20日)を、25日で計算した bb_pctb_25 に置き換えたもの。
     特徴量の数は L と同じ47個。
     O を選んだ場合だけ、トレンドラインの線を引く計算(重い)を行う(features.build_features の with_trendline)。
     V・W・X は、買い候補が銀行株に偏る件の評価用で、L の特徴量 sector33(33業種コード)の効き方を弱めたもの
     (LightGBM の feature_contri)。V は 0.5 倍、W は 0.2 倍。X は 0.5 倍にしたうえで、特徴量の候補の業種の勢い
     ("sector_trend")を足す。V・W の特徴量の数は L と同じ47個で、X は2個多い。
     効き方の指定は、補助のモデル(上がる確率、予測株価)にも同じように使う。
  6. 改善案 P は、L の買い候補の条件「上がる確率50%以上」に、補正した上がる確率を使うもの。
     補正の対応表は、本番と同じく、学習の1段階目のモデルで確認用の期間を予測した値と実際の結果から作る。
  7. --train-years 5,10 を指定すると、学習に使う期間(TRAIN_PERIOD_YEARS)を比べる。
     各月を「その月の初日より前の直近N年(trade_date がその月の初日のN年前以降)の行だけ」で学習した場合を、
     N ごとに評価する。CSV とログの要約の train_years の列に N を出す。省略した場合は今までと同じく全期間で学習し、
     train_years は ALL になる。
  8. 業種の偏りの指標として、上位20の買い候補の中の銀行業の割合(top20_bank_share)と、その日に一番多い業種の
     割合(top20_max_sector_share)を日ごとに数え、期間で平均して出す。業種は銘柄マスタの今の値を使う。
  9. 業種の判定の改善案(A1・A2・A3・C5・A1C・A2C・S0A2)は、L と同じモデル・同じ絞り込みで、上位20の選び方だけを変える
     (S0A2 だけは、特徴量から sector33 を外したモデル)。予測日までの「業種の強さ(N)」(同じ日・同じ33業種の銘柄の
     「N営業日の騰落率 − 市場全体の中央値」の中央値)で、弱い業種の銘柄を外す(A1)・外すが銘柄の強さ(N)が
     プラスなら残す(A2)・点数を下げる(A3)。C5 は同じ業種を5銘柄までにする。33業種がない銘柄は判定しない。
     excluded_avg は L の上位20に入っていたがその案で入らなかった銘柄の数(1日あたり)、excluded_beat はそのうち
     実際に市場の中央値に勝っていた割合。
 10. 銀行業に偏る件の対策案。GL は、正解を業種比(G と同じ。同じ日・同じ33業種の中央値より上がったか)にして、
     L と同じ絞り込みをする(補助のモデルは L と同じ)。Y1 は L から営業利益の特徴量(op_forecast_revision、
     op_progress、op_yoy)を外し、Y2 はこの3つを、経常利益で同じ計算をした特徴量
     (tools/evaluate_extra_features.py)に置き換える(Y1・Y2 は補助のモデルも同じ特徴量)。
     名前が -A1 の案(GL-A1、V-A1 など)は、元の案に A1-10-4 と同じ業種の除外を重ねたもので、
     モデルは元の案と同じものを使う。
 11. 途中の結果は、月(予測日数 × 学習に使う期間 × 月)が終わるたびに CSV に書き足す。途中で止めた場合は、
     同じ条件に --out <CSV> --resume を付けると、終わった月を飛ばして続きから実行する。株価は最初に実行した
     ときと同じ日までを使う。ALL の行は最後に計算する。CSV のほかに、同じ名前の _days.csv、_rows フォルダ、
     _conditions.json を作る(再開と ALL の行の計算に使う)。
 12. B7・B5・B3 は、L と GL の順位を混ぜる案。モデルは新しく学習せず、L と GL(と L の補助のモデル)の予測を使う。
     L と同じ絞り込みを通った候補の中で、L の点数と GL の点数をそれぞれ順位の割合(0〜1。大きいほど上位)にし、
     w × L の割合 + (1 − w) × GL の割合(w は B7 が 0.7、B5 が 0.5、B3 が 0.3)の大きい順に上位20を選ぶ。同じ場合は
     L の点数が大きい方が上。-A1 の案の業種の除外は、並べる前の候補に対して行う(順位の割合は除外する前の候補で
     計算するので、残った銘柄の点数は元の案と同じ)。
     ランクIC・AUC・score_std は、その日の全銘柄の中の順位の割合を同じ重みで混ぜた点数で計算する。
     混ぜた点数は確率ではないので hit_rate は空。trees は L と GL の木の本数の平均。

実行(stock_prediction_batch のフォルダで):
  python -m tools.evaluate_model --from-month 2026-01 --to-month 2026-06
  python -m tools.evaluate_model --from-month 2025-07 --to-month 2026-06 --variants L --train-years 5,10
  python -m tools.evaluate_model --from-month 2025-11 --to-month 2026-10 --variants L,GL --out logs/a.csv --resume
"""

import argparse
import io
import json
import math
import os
import sys
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from dataclasses import replace as dc_replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import DictRow

import const
from common import business_day, db
from common.args import today_jst
from common.env import resolve_path
from common.logger import BatchLogger, get_logger
from core import features
from core.calibration import fit_calibration
from core.features import CATEGORICAL_FEATURES
from core.train_core import COL_TARGET_RATE, COL_TARGET_UP, add_targets, target_codes
from tools import evaluate_extra_features as extra_features

LABEL: str = "評価"

# 正解の列
COL_TARGET_REL: str = "_target_rel"  # 市場比: 同じ日の全銘柄の中央値より上がったか
COL_TARGET_SECTOR: str = "_target_sector"  # 業種比: 同じ日・同じ33業種の中央値より上がったか
COL_TARGET_TOP: str = "_target_top"  # 上位に入ったか: 同じ日の騰落率で上位 TOP_SHARE に入ったか
COL_TARGET_GRADE: str = "_target_grade"  # ランキング学習の等級: 同じ日の騰落率の5分位(0〜4。大きいほど上位)
# 「上位に入ったか」の上位の割合(20%)
TOP_SHARE: float = 0.2
# ランキング学習の等級の数
GRADE_COUNT: int = 5
# 予測株価用の正解(騰落率の極端な値を、境目の値に置き換えたもの。本番の予測株価用と同じ)
COL_TARGET_RATE_CLIPPED: str = "_target_rate_clipped"
# 正解の日(add_targets が付ける列)
COL_TARGET_DATE: str = "_target_date"
# 買い候補の銘柄数(本番の BUY_CANDIDATE_COUNT と同じ)
TOP_N: int = const.BUY_CANDIDATE_COUNT
# 流動性ありとみなす20日平均売買代金(本番の流動性注意の基準と同じ。1億円)
LIQUID_TURNOVER_LOG: float = math.log(const.LIQUIDITY_WARN_TURNOVER + 1)
# 控えめの設定(改善案 D、F)
CONSERVATIVE_PARAMS: dict[str, float | int | bool] = {"num_leaves": 31, "feature_fraction": 0.6, "lambda_l2": 10.0}
# 買い候補の絞り込み方(改善案 J、K、L)
FILTER_NONE: str = ""  # 絞り込まない
FILTER_UP: str = "up"  # 上がる確率が UP_PROB_THRESHOLD(50%)以上
FILTER_PRICE: str = "price"  # 見込み(予測株価 ÷ 今日の株価 − 1)がプラス
FILTER_BOTH: str = "both"  # 両方を満たす
# 補助のモデルの予測を入れる列
COL_UP_PROB: str = "up_prob"  # 上がる確率
COL_PRED_RATE: str = "pred_rate"  # 見込み(予測した騰落率)
# L と GL の順位を混ぜる案(B7・B5・B3)
BLEND_KEYS: tuple[str, str] = ("L", "GL")  # 混ぜる元の改善案
BLEND_WEIGHTS: tuple[tuple[str, float], ...] = (("B7", 0.7), ("B5", 0.5), ("B3", 0.3))  # (名前, L の重み w)
COL_L_SCORE: str = "_l_score"  # L の点数(市場比の確率)
COL_GL_SCORE: str = "_gl_score"  # GL の点数(業種比の確率)
COL_BLEND_SCORE: str = "_blend_score"  # 候補の中の順位の割合を混ぜた点数
# 混ぜた点数を丸める桁。計算の誤差で、同じはずの点数に差が付かないようにする(順位の割合の差はこれよりずっと大きい)
BLEND_DECIMALS: int = 12
# 効き方を弱める特徴量と、その倍率(改善案 V、W、X)
SECTOR_FEATURE: str = "sector33"
SECTOR_CONTRI_HALF: float = 0.5
SECTOR_CONTRI_WEAK: float = 0.2
# 銀行業の割合(top20_bank_share)を数える33業種の名前(stock_master の sector33_name)
BANK_SECTOR_NAME: str = "銀行業"
# 業種の判定(改善案 A1・A2・A3・C5 など)
STRENGTH_DAYS: tuple[int, ...] = (5, 10, 20)  # 業種の強さ・銘柄の強さの日数 N
EXCLUDE_DAYS: tuple[int, ...] = (5, 10, 20)  # A1・A2 の N
EXCLUDE_RATES_PCT: tuple[int, ...] = (2, 4)  # A1・A2 の T(%)
PENALTY_DAYS: tuple[int, ...] = (10, 20)  # A3 の N
PENALTY_KS: tuple[int, ...] = (1, 2)  # A3 の k
SECTOR_CAP_EVAL: int = 5  # C5 の、同じ業種の上限
# L の上位20(excluded_avg・excluded_beat の基準)
BASE_VARIANT_KEY: str = "L"
COL_BASE_SCORE: str = "_base_score"
COL_BASE_UP_PROB: str = "_base_up_prob"
COL_BASE_PRED_RATE: str = "_base_pred_rate"


def sector_strength_col(days: int) -> str:
    """業種の強さ(N)の列の名前。"""
    return f"_sector_strength_{days}d"


def stock_strength_col(days: int) -> str:
    """銘柄の強さ(N)の列の名前。"""
    return f"_stock_strength_{days}d"


STRENGTH_COLUMNS: list[str] = [f(n) for n in STRENGTH_DAYS for f in (sector_strength_col, stock_strength_col)]


@dataclass(frozen=True)
class Pick:
    """上位20の選び方(モデルは変えない)。全て既定値なら、L と同じく点数の高い順に選ぶ。"""

    exclude_days: int = 0  # 業種の強さで外す場合の N(0 = 外さない。A1・A2)
    exclude_rate: float = 0.0  # 業種の強さ(N)がこの値未満(例: −2% は −0.02)の業種の銘柄を外す
    keep_strong: bool = False  # 銘柄の強さ(N)がプラスの銘柄は外さない(A2)
    penalty_days: int = 0  # 点数を下げる場合の N(0 = 下げない。A3)
    penalty_k: float = 0.0  # 点数 + k × min(0, 業種の強さ(N))
    sector_cap: int = 0  # 同じ業種の上限(0 = 上限なし。C5)

    def is_plain(self) -> bool:
        """L と同じ選び方か。"""
        return self == PICK_PLAIN


# L と同じ選び方(点数の高い順)
PICK_PLAIN: Pick = Pick()


@dataclass(frozen=True)
class Variant:
    """比べる改善案。"""

    key: str
    title: str
    target: str  # 正解の列(COL_TARGET_UP、COL_TARGET_REL など)
    metric: str  # 学習を止める基準(binary_logloss、auc、ndcg)
    purge: bool  # 学習用と確認用の間に隙間をあけるか
    params: dict[str, float | int | bool] = field(default_factory=dict)  # LGBM_PARAMS に上書きする設定
    objective: str = "binary"  # 学習の種類(binary: 二択、lambdarank: ランキング学習、regression: 回帰)
    filter: str = FILTER_NONE  # 買い候補の絞り込み方(FILTER_*)
    extra: tuple[str, ...] = ()  # 足す特徴量の候補のグループ(features.EXTRA_FEATURE_GROUPS のキー)
    calibrate: bool = False  # 予測した確率を、確認用の期間で作った対応表で補正するか(補助の上がる確率のモデル用)
    calibrate_up_filter: bool = False  # 買い候補の絞り込みに、補正した上がる確率を使うか(改善案 P)
    replace: tuple[tuple[str, str], ...] = ()  # 置き換える特徴量((本番の名前, 候補の名前)。改善案 U)
    contri: tuple[tuple[str, float], ...] = ()  # 特徴量の効き方((特徴量の名前, 倍率)。指定のない特徴量は 1.0)
    drop: tuple[str, ...] = ()  # 外す特徴量(改善案 S0A2)
    pick: Pick = PICK_PLAIN  # 上位20の選び方(モデルの設定ではないので、model_key には入れない)
    # L と GL の順位を混ぜる案の、L の重み w(None = 混ぜない)。混ぜる案は自分のモデルを学習せず、BLEND_KEYS の
    # モデルを使う(predict_columns)。target などの学習の設定は使わない
    blend_weight: float | None = None

    def model_key(self) -> tuple[object, ...]:
        """学習するモデルの設定。同じ設定の改善案(E と J・K・L、L と A1 など)は、同じモデルを使い回す。"""
        return (
            self.target, self.metric, self.purge, tuple(sorted(self.params.items())), self.objective,
            self.extra, self.calibrate, self.replace, tuple(sorted(self.contri)), self.drop,
        )  # fmt: skip

    def feature_names(self) -> list[str]:
        """学習と予測に使う特徴量の名前。"""
        swap = dict(self.replace)
        base = [swap.get(n, n) for n in features.feature_names() if n not in self.drop]
        return base + [n for g in self.extra for n in features.EXTRA_FEATURE_GROUPS[g]]

    def feature_contri(self) -> list[float]:
        """feature_names() の順番どおりの、全特徴量の効き方の倍率。使わない特徴量の指定は、間違いとして止める。"""
        names = self.feature_names()
        contri = dict(self.contri)
        unknown = [n for n in contri if n not in names]
        if unknown:
            raise ValueError(f"効き方を指定した特徴量がありません({','.join(unknown)})")
        return [contri.get(n, 1.0) for n in names]


def sector_pick_variants() -> list[Variant]:
    """業種の判定の改善案(L と同じモデル・同じ絞り込みで、上位20の選び方だけを変える。S0A2 だけは別のモデル)。"""

    def make(key: str, title: str, pick: Pick, drop: tuple[str, ...] = ()) -> Variant:
        return Variant(key, title, COL_TARGET_REL, "auc", True, filter=FILTER_BOTH, drop=drop, pick=pick)

    def a1(n: int, t: int) -> Pick:
        return Pick(exclude_days=n, exclude_rate=-t / 100)

    def a2(n: int, t: int) -> Pick:
        return Pick(exclude_days=n, exclude_rate=-t / 100, keep_strong=True)

    out: list[Variant] = []
    for n in EXCLUDE_DAYS:
        for t in EXCLUDE_RATES_PCT:
            out.append(make(f"A1-{n}-{t}", f"L+業種の強さ({n}日)−{t}%未満の業種を外す", a1(n, t)))
    for n in EXCLUDE_DAYS:
        for t in EXCLUDE_RATES_PCT:
            out.append(make(f"A2-{n}-{t}", f"L+業種の強さ({n}日)−{t}%未満の業種を外す(銘柄が強ければ残す)", a2(n, t)))
    for n in PENALTY_DAYS:
        for k in PENALTY_KS:
            out.append(
                make(f"A3-{n}-{k}", f"L+業種の強さ({n}日)のマイナス×{k}を点数に足す", Pick(penalty_days=n, penalty_k=k))
            )
    cap = SECTOR_CAP_EVAL
    out.append(make(f"C{cap}", f"L+同じ業種は{cap}銘柄まで", Pick(sector_cap=cap)))
    out.append(make("A1C-20-2", f"A1-20-2+同じ業種は{cap}銘柄まで", dc_replace(a1(20, 2), sector_cap=cap)))
    out.append(make("A2C-20-2", f"A2-20-2+同じ業種は{cap}銘柄まで", dc_replace(a2(20, 2), sector_cap=cap)))
    out.append(make("S0A2-20-2", "sector33を外したモデル+A2-20-2", a2(20, 2), drop=(SECTOR_FEATURE,)))
    return out


def blend_variants() -> list[Variant]:
    """L と GL の順位を混ぜる改善案(B7・B5・B3)。絞り込みと補助のモデルは L と同じ。"""
    return [
        Variant(
            key,
            f"LとGLの順位を混ぜる(L {w:.0%}、GL {1 - w:.0%})",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            blend_weight=w,
        )
        for key, w in BLEND_WEIGHTS
    ]


# 改善案 Y1 で外す(Y2 で経常利益版に置き換える)、営業利益の特徴量
OP_FEATURES: tuple[str, ...] = tuple(old for old, _ in extra_features.ODP_REPLACE)
# 業種の除外を重ねる案(名前が「元の名前-A1」)の、元になる改善案と、重ねる業種の除外を持つ改善案
STACK_BASE_KEYS: tuple[str, ...] = ("GL", "V", "W", "X", "Y1", "Y2", "B7", "B5", "B3")
STACK_PICK_KEY: str = "A1-10-4"
STACK_SUFFIX: str = "-A1"


def stacked_variants(variants: dict[str, Variant]) -> list[Variant]:
    """STACK_BASE_KEYS の改善案に、STACK_PICK_KEY と同じ業種の除外を重ねた改善案。

    上位20の選び方だけが違うので、モデルは元の改善案と同じものを使い回す(model_key が同じ)。
    """
    pick = variants[STACK_PICK_KEY].pick
    note = f"+業種の強さ({pick.exclude_days}日)−{-pick.exclude_rate * 100:.0f}%未満の業種を外す"
    return [
        dc_replace(
            variants[key],
            key=f"{key}{STACK_SUFFIX}",
            title=variants[key].title + note,
            pick=pick,
        )
        for key in STACK_BASE_KEYS
    ]


VARIANTS: dict[str, Variant] = {
    v.key: v
    for v in [
        Variant("A", "現行", COL_TARGET_UP, "binary_logloss", False),
        Variant("B", "AUC", COL_TARGET_UP, "auc", False),
        Variant("C", "AUC+隙間", COL_TARGET_UP, "auc", True),
        Variant("D", "AUC+隙間+控えめ", COL_TARGET_UP, "auc", True, CONSERVATIVE_PARAMS),
        Variant("E", "市場比+AUC+隙間", COL_TARGET_REL, "auc", True),
        Variant("F", "市場比+AUC+隙間+控えめ", COL_TARGET_REL, "auc", True, CONSERVATIVE_PARAMS),
        Variant("G", "業種比+AUC+隙間", COL_TARGET_SECTOR, "auc", True),
        Variant("H", "上位20%+AUC+隙間", COL_TARGET_TOP, "auc", True),
        Variant("I", "ランキング学習+隙間", COL_TARGET_GRADE, "ndcg", True, objective="lambdarank"),
        Variant("J", "市場比の順位+上がる確率50%以上", COL_TARGET_REL, "auc", True, filter=FILTER_UP),
        Variant("K", "市場比の順位+見込みプラス", COL_TARGET_REL, "auc", True, filter=FILTER_PRICE),
        Variant("L", "市場比の順位+両方", COL_TARGET_REL, "auc", True, filter=FILTER_BOTH),
        Variant("M", "L+クロスの特徴量", COL_TARGET_REL, "auc", True, filter=FILTER_BOTH, extra=("cross",)),
        Variant("N", "L+一目均衡表の特徴量", COL_TARGET_REL, "auc", True, filter=FILTER_BOTH, extra=("ichimoku",)),
        Variant("P", "L+上がる確率の補正", COL_TARGET_REL, "auc", True, filter=FILTER_BOTH, calibrate_up_filter=True),
        Variant(
            "R",
            "L+ボリンジャーバンドの収束(60日)",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            extra=("bollinger",),
        ),
        Variant(
            "S",
            "L+ボリンジャーバンドの収束(120日)",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            extra=("bollinger_120",),
        ),
        Variant(
            "O",
            "L+トレンドラインからの位置",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            extra=("trendline",),
        ),
        Variant(
            "T",
            "L+終値の回帰直線",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            extra=("regression",),
        ),
        Variant(
            "U",
            "L+ボリンジャーバンドを25日(bb_pctb を置き換え)",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            replace=(("bb_pctb", "bb_pctb_25"),),
        ),  # fmt: skip
        Variant(
            "V",
            "L+業種の効き方0.5",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            contri=((SECTOR_FEATURE, SECTOR_CONTRI_HALF),),
        ),
        Variant(
            "W",
            "L+業種の効き方0.2",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            contri=((SECTOR_FEATURE, SECTOR_CONTRI_WEAK),),
        ),
        Variant(
            "X",
            "L+業種の効き方0.5+業種の勢い",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            extra=("sector_trend",),
            contri=((SECTOR_FEATURE, SECTOR_CONTRI_HALF),),
        ),
        Variant("GL", "業種比の順位+両方", COL_TARGET_SECTOR, "auc", True, filter=FILTER_BOTH),
        Variant("Y1", "L−営業利益の特徴量", COL_TARGET_REL, "auc", True, filter=FILTER_BOTH, drop=OP_FEATURES),
        Variant(
            "Y2",
            "L+営業利益の特徴量を経常利益版に置き換え",
            COL_TARGET_REL,
            "auc",
            True,
            filter=FILTER_BOTH,
            replace=extra_features.ODP_REPLACE,
        ),
        *sector_pick_variants(),
        *blend_variants(),
    ]
}
VARIANTS.update({v.key: v for v in stacked_variants(VARIANTS)})

# 絞り込みに使う補助のモデル(上がる確率は改善案 C と同じ設定。予測株価は本番と同じ回帰に、隙間をあけたもの)
UP_MODEL: Variant = Variant("UP", "補助: 上がる確率", COL_TARGET_UP, "auc", True)
PRICE_MODEL: Variant = Variant("PRICE", "補助: 予測株価", COL_TARGET_RATE_CLIPPED, "l2", True, objective="regression")


def helper_models(variant: Variant) -> tuple[Variant, Variant]:
    """絞り込みに使う補助のモデル(上がる確率、予測株価)。特徴量は、改善案と同じものを使う。"""
    if variant.calibrate_up_filter:
        return Variant("UP_CAL", "補助: 上がる確率(補正あり)", COL_TARGET_UP, "auc", True, calibrate=True), PRICE_MODEL
    if not variant.extra and not variant.replace and not variant.contri and not variant.drop:
        return UP_MODEL, PRICE_MODEL
    # 特徴量を足す・置き換える・効き方を変える・外す改善案は、補助のモデルも同じ設定で学習する
    # (本番では3種類のモデルが同じ特徴量を使うため)
    return (
        Variant(
            "UP+", "補助: 上がる確率(特徴量の候補あり)", COL_TARGET_UP, "auc", True,
            extra=variant.extra, replace=variant.replace, contri=variant.contri, drop=variant.drop,
        ),
        Variant(
            "PRICE+", "補助: 予測株価(特徴量の候補あり)", COL_TARGET_RATE_CLIPPED, "l2", True,
            objective="regression", extra=variant.extra, replace=variant.replace, contri=variant.contri,
            drop=variant.drop,
        ),
    )  # fmt: skip


# CSV の列(1行 = 改善案 × 予測日数 × 期間(月、または ALL))
# 学習に使う期間を指定しない(全期間で学習する)場合の、train_years の列の値
TRAIN_YEARS_ALL: str = "ALL"

CSV_COLUMNS: list[str] = [
    "variant", "title", "horizon", "train_years", "period", "days", "rows", "trees", "score_std",
    "top20_excess", "top20_beat", "top20_return", "top20_liquid_excess", "market_median",
    "rank_ic", "auc_daily", "auc", "hit_rate", "up_rate",
    "cand_avg", "zero_days", "top20_return_cash",
    "top20_bank_share", "top20_max_sector_share", "excluded_avg", "excluded_beat",
]  # fmt: skip


# =====================================================================
# 正解と分割
# =====================================================================


def add_relative_target(rows: pd.DataFrame) -> pd.DataFrame:
    """市場比の正解(同じ日の全銘柄の騰落率の中央値より上がったら 1)を足す。"""
    median = rows.groupby("trade_date")[COL_TARGET_RATE].transform("median")
    return rows.assign(**{COL_TARGET_REL: (rows[COL_TARGET_RATE] > median).astype(int)})


def add_comparison_targets(rows: pd.DataFrame) -> pd.DataFrame:
    """市場比のほかに、業種比・上位に入ったか・ランキング学習の等級の正解を足す。

    業種比は、33業種コードがない行は市場比と同じにする。
    """
    rate = rows[COL_TARGET_RATE]
    sector_median = rows.groupby(["trade_date", "sector33"], dropna=False)[COL_TARGET_RATE].transform("median")
    sector_target = (rate > sector_median).astype(int).where(rows["sector33"].notna(), rows[COL_TARGET_REL])
    pct = rows.groupby("trade_date")[COL_TARGET_RATE].rank(pct=True, method="first")
    grade = (np.ceil(pct * GRADE_COUNT) - 1).clip(lower=0, upper=GRADE_COUNT - 1)
    return rows.assign(
        **{
            COL_TARGET_SECTOR: sector_target,
            COL_TARGET_TOP: (pct > 1 - TOP_SHARE).astype(int),
            COL_TARGET_GRADE: grade.astype(int),
        }
    )


def split_train_valid(train_all: pd.DataFrame, valid_start: date, purge: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    """学習用と確認用に分ける。

    purge が True の場合、学習用は「正解の日が確認用の初日より前」の行だけにする(隙間をあける)。
    False の場合は本番と同じく、日付が確認用の初日より前の行を全て学習用にする。
    """
    start = pd.Timestamp(valid_start)
    valid = train_all.loc[train_all["trade_date"] >= start]
    if purge:
        train = train_all.loc[train_all[COL_TARGET_DATE] < start]
    else:
        train = train_all.loc[train_all["trade_date"] < start]
    return train, valid


def month_ranges(from_month: date, to_month: date) -> list[tuple[date, date]]:
    """評価する月の(初日, 翌月の初日)のリスト。"""
    result: list[tuple[date, date]] = []
    current = from_month.replace(day=1)
    while current <= to_month:
        nxt = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
        result.append((current, nxt))
        current = nxt
    return result


# =====================================================================
# 学習
# =====================================================================


def lgbm_params(variant: Variant) -> dict[str, Any]:
    """改善案の LightGBM の設定。本番の LGBM_PARAMS に、改善案の設定を上書きする。"""
    params: dict[str, Any] = dict(const.LGBM_PARAMS)
    params.update(variant.params)
    params.update({"objective": variant.objective, "metric": variant.metric, "verbose": -1, "force_col_wise": True})
    if variant.objective == "lambdarank":
        # 上位20銘柄の並びの正しさ(NDCG@20)で、学習を止める本数を決める
        params["eval_at"] = [TOP_N]
    if variant.contri:
        params["feature_contri"] = variant.feature_contri()
    return params


def _dataset(rows: pd.DataFrame, variant: Variant) -> lgb.Dataset:
    """学習用のデータ。ランキング学習の場合は、日付ごとの行の数(グループ)も渡す。

    rows は日付の順に並んでいること(ランキング学習では、同じ日の行が続いている必要があるため)。
    """
    group = rows.groupby("trade_date", sort=False).size().to_numpy() if variant.objective == "lambdarank" else None
    names = variant.feature_names()
    return lgb.Dataset(
        rows[names],
        label=rows[variant.target],
        group=group,
        # 外した特徴量(改善案 S0A2 の sector33)は、カテゴリとしても渡さない
        categorical_feature=[n for n in CATEGORICAL_FEATURES if n in names],
        free_raw_data=False,
        params={"verbose": -1},
    )


def fit_predict(
    train_all: pd.DataFrame, test: pd.DataFrame, variant: Variant, valid_start: date
) -> tuple[np.ndarray, int]:
    """本番と同じく、確認用の成績で木の本数を決めてから全ての行で学習し直し、test を予測する。

    Returns:
        (予測した値, 木の本数)
    """
    names = variant.feature_names()
    train_all = train_all.sort_values(["trade_date", "code"], kind="stable")
    if variant.target == COL_TARGET_RATE_CLIPPED:
        # 本番と同じく、学習に使う行の騰落率の上下1%を、境目の値に置き換える
        lower = float(train_all[COL_TARGET_RATE].quantile(const.PRICE_TARGET_CLIP_RATE))
        upper = float(train_all[COL_TARGET_RATE].quantile(1 - const.PRICE_TARGET_CLIP_RATE))
        train_all = train_all.assign(**{COL_TARGET_RATE_CLIPPED: train_all[COL_TARGET_RATE].clip(lower, upper)})
    train, valid = split_train_valid(train_all, valid_start, variant.purge)
    if train.empty or valid.empty:
        raise ValueError(f"学習用または確認用のデータがありません(確認用の初日: {valid_start})")
    params = lgbm_params(variant)
    first = lgb.train(
        params,
        _dataset(train, variant),
        num_boost_round=const.LGBM_MAX_ROUNDS,
        valid_sets=[_dataset(valid, variant)],
        callbacks=[lgb.early_stopping(const.LGBM_EARLY_STOPPING_ROUNDS, verbose=False)],
    )
    rounds = first.best_iteration if first.best_iteration > 0 else first.current_iteration()
    final = lgb.train(params, _dataset(train_all, variant), num_boost_round=rounds)
    predicted = np.asarray(final.predict(test[names]), dtype=float)
    if variant.calibrate:
        # 本番と同じく、1段階目のモデルで確認用の期間を予測した値と実際の結果から対応表を作る。
        # 組のまとめと基準率への縮小は fit_calibration の中で同じように効く。
        # 直近1年分の補正用データを貯める仕組み(同 A)は再現しない。ここでは今回の確認用の期間の行だけで作る
        on_valid = np.asarray(first.predict(valid[names], num_iteration=rounds), dtype=float)
        predicted = fit_calibration(on_valid, valid[variant.target].to_numpy()).apply(predicted)
    return predicted, int(rounds)


# 学習したモデルの予測の置き場所。キーは (モデルの設定, 確認用の初日)
PredictCache = dict[tuple[object, ...], tuple[np.ndarray, int]]


def cached_fit_predict(
    cache: PredictCache, variant: Variant, train_all: pd.DataFrame, test: pd.DataFrame, valid_start: date
) -> tuple[np.ndarray, int]:
    """fit_predict と同じ。同じ設定・同じ月のモデルは1回だけ学習し、2回目からは覚えておいた予測を返す。

    cache は予測日数ごとに作り直すこと(予測日数が違うと、正解も test も違うため)。
    """
    key = (*variant.model_key(), valid_start)
    if key not in cache:
        cache[key] = fit_predict(train_all, test, variant, valid_start)
    return cache[key]


# =====================================================================
# 指標
# =====================================================================


def auc_score(y: np.ndarray, score: np.ndarray) -> float:
    """AUC(上がる銘柄を上位に並べられているか。0.5 = でたらめ)。片方の値しかない場合は NaN。"""
    y = np.asarray(y, dtype=int)
    n_pos = int(y.sum())
    n_neg = len(y) - n_pos
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = pd.Series(score).rank(method="average").to_numpy()
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def candidate_pool(day: pd.DataFrame, filter_: str) -> pd.DataFrame:
    """買い候補になれる銘柄(絞り込み方 filter_ の条件を満たす銘柄)。"""
    if filter_ == FILTER_NONE:
        return day
    up_ok = day[COL_UP_PROB] >= const.UP_PROB_THRESHOLD
    price_ok = day[COL_PRED_RATE] > 0
    if filter_ == FILTER_UP:
        return day.loc[up_ok]
    if filter_ == FILTER_PRICE:
        return day.loc[price_ok]
    if filter_ == FILTER_BOTH:
        return day.loc[up_ok & price_ok]
    raise ValueError(f"絞り込み方が正しくありません({filter_})")


def blend_scores(l_score: pd.Series, gl_score: pd.Series, weight: float, day: pd.Series | None = None) -> pd.Series:
    """L と GL の点数をそれぞれ順位の割合にして、weight × L + (1 − weight) × GL で混ぜた点数。

    順位の割合は 0〜1(順位 ÷ 銘柄の数。大きいほど上位で、一番上は 1。同じ点数は平均の順位)。
    day(行ごとの日付)を渡すと日ごとに順位を付け、渡さない場合は全ての行が同じ日とする。
    """

    def share(score: pd.Series) -> pd.Series:
        return score.rank(pct=True) if day is None else score.groupby(day).rank(pct=True)

    return (weight * share(l_score) + (1 - weight) * share(gl_score)).round(BLEND_DECIMALS)


def blend_pool(pool: pd.DataFrame, weight: float) -> pd.DataFrame:
    """1日分の候補 pool を、候補の中の順位の割合を混ぜた点数の順(同じ場合は L の点数の大きい順)に並べる。

    混ぜた点数は列 COL_BLEND_SCORE に入れる。列 score は、この並びのとおりに大きい順の番号に置き換える
    (同じ値がなくなるので、後の select_top がこの順で選ぶ)。L の点数まで同じ銘柄は、元の並びのまま。
    業種の除外(select_top)はこの後なので、順位の割合は除外する前の候補で計算する。
    """
    mixed = blend_scores(pool[COL_L_SCORE], pool[COL_GL_SCORE], weight)
    ordered = pool.assign(**{COL_BLEND_SCORE: mixed}).sort_values(
        [COL_BLEND_SCORE, COL_L_SCORE], ascending=False, kind="stable"
    )
    return ordered.assign(score=np.arange(len(ordered), 0, -1, dtype=float))


def sector_shares(top: pd.DataFrame, bank_sectors: Collection[float]) -> dict[str, float]:
    """1日分の買い候補 top の、業種の偏り。top の列 sector33(33業種コード)で数える。割合の分母は候補の全銘柄。

    候補が0銘柄の日と、sector33 の列がない場合は NaN。bank_sectors(銀行業の33業種コード)が空の場合、
    銀行業の割合は NaN。業種がない銘柄は、分母には入れるが、一番多い業種には数えない。
    """
    nan = float("nan")
    if top.empty or "sector33" not in top.columns:
        return {"top20_bank_share": nan, "top20_max_sector_share": nan}
    counts = top["sector33"].value_counts()
    return {
        "top20_bank_share": float(top["sector33"].isin(list(bank_sectors)).mean()) if bank_sectors else nan,
        "top20_max_sector_share": float(counts.max()) / len(top) if len(counts) else nan,
    }


def select_top(pool: pd.DataFrame, pick: Pick, top_n: int = TOP_N) -> pd.DataFrame:
    """1日分の候補 pool から、選び方 pick で上位 top_n 銘柄を選ぶ。

    業種の強さ・銘柄の強さは、pool の列(sector_strength_col、stock_strength_col)を使う。業種の強さが空の銘柄
    (33業種がない銘柄など)は判定しない(外さない・点数を下げない)。業種の上限では、業種がない銘柄は数えない。
    """
    if pick.is_plain():
        return pool.nlargest(top_n, "score")
    if pick.exclude_days:
        # 比べる値が空(NaN)なら False になるので、業種の強さが空の銘柄は外さない
        drop = pool[sector_strength_col(pick.exclude_days)] < pick.exclude_rate
        if pick.keep_strong:
            drop &= ~(pool[stock_strength_col(pick.exclude_days)] > 0)
        pool = pool.loc[~drop]
    rank_score = pool["score"]
    if pick.penalty_days:
        sector = pool[sector_strength_col(pick.penalty_days)]
        rank_score = rank_score + pick.penalty_k * sector.clip(upper=0).fillna(0.0)
    ordered = pool.assign(_rank_score=rank_score).nlargest(len(pool), "_rank_score")
    if pick.sector_cap:
        nth = ordered.groupby("sector33", dropna=False, sort=False).cumcount()
        ordered = ordered.loc[(nth < pick.sector_cap) | ordered["sector33"].isna()]
    return ordered.head(top_n).drop(columns="_rank_score")


def base_top(day: pd.DataFrame, top_n: int = TOP_N) -> pd.DataFrame | None:
    """L の上位 top_n 銘柄(L の予測の列 _base_* で選ぶ)。L の予測の列がない場合は None。"""
    if COL_BASE_SCORE not in day.columns:
        return None
    base = day.assign(
        score=day[COL_BASE_SCORE], **{COL_UP_PROB: day[COL_BASE_UP_PROB], COL_PRED_RATE: day[COL_BASE_PRED_RATE]}
    )
    return candidate_pool(base, VARIANTS[BASE_VARIANT_KEY].filter).nlargest(top_n, "score")


def daily_metrics(
    day: pd.DataFrame,
    top_n: int = TOP_N,
    filter_: str = FILTER_NONE,
    bank_sectors: Collection[float] = (),
    pick: Pick = PICK_PLAIN,
    blend_weight: float | None = None,
) -> dict[str, float]:
    """1日分の指標。day の列: score、_target_rate、_target_up、turnover_20d_log(絞り込む場合は up_prob、pred_rate も)。

    業種の偏り(top20_bank_share、top20_max_sector_share)は、列 sector33 がある場合に計算する(sector_shares)。
    L の上位20から外れた銘柄の数(excluded_count)と、そのうち市場の中央値に勝った数(excluded_beat_count)は、
    L の予測の列(_base_*)がある場合に計算する。ない場合は NaN。

    買い候補の指標(top20_*)は、絞り込んだ銘柄の中から選び方 pick(既定は score の高い順)で top_n 銘柄を選んで計算する。
    候補が0銘柄の日は NaN にする(平均には入れない)。top20_return_cash は、0銘柄の日を「買わない = 0%」とした騰落率。
    ランクIC と AUC は、絞り込まない全銘柄で計算する(モデルの並べ方の力を測るため)。
    blend_weight を指定した場合(L と GL の順位を混ぜる案)は、列 _l_score、_gl_score も必要。買い候補は blend_pool の
    順で選び、ランクIC と AUC は列 score(全銘柄の中の順位の割合を混ぜた点数。predict_columns)で計算する。
    """
    rate = day[COL_TARGET_RATE]
    median = float(rate.median())
    pool = candidate_pool(day, filter_)
    if blend_weight is not None:
        pool = blend_pool(pool, blend_weight)
    top = select_top(pool, pick, top_n)
    liquid = select_top(pool.loc[pool["turnover_20d_log"] >= LIQUID_TURNOVER_LOG], pick, top_n)
    nan = float("nan")
    top_return = float(top[COL_TARGET_RATE].mean()) if len(top) else nan
    base = base_top(day, top_n)
    excluded = None if base is None else base.loc[~base.index.isin(top.index)]
    return {
        "top20_excess": top_return - median if len(top) else nan,
        "top20_beat": float((top[COL_TARGET_RATE] > median).mean()) if len(top) else nan,
        "top20_return": top_return,
        "top20_liquid_excess": float(liquid[COL_TARGET_RATE].mean()) - median if len(liquid) else nan,
        "market_median": median,
        "rank_ic": float(day["score"].rank().corr(rate.rank())),
        "auc_daily": auc_score(day[COL_TARGET_UP].to_numpy(), day["score"].to_numpy()),
        "cand_count": float(len(top)),
        "top20_return_cash": top_return if len(top) else 0.0,
        **sector_shares(top, bank_sectors),
        "excluded_count": nan if excluded is None else float(len(excluded)),
        "excluded_beat_count": nan if excluded is None else float((excluded[COL_TARGET_RATE] > median).sum()),
    }


def strength_columns(data: pd.DataFrame) -> pd.DataFrame:
    """業種の強さ(N)・銘柄の強さ(N)の列(N = STRENGTH_DAYS)。行と index は data と同じ。

    銘柄の強さ(N) = その銘柄の N営業日の騰落率 − 同じ日の市場全体の N営業日の騰落率の中央値。
    特徴量 rel_ret_{N}d がある N(5、20)はそれを使い、ない N(10)は特徴量 ret_{N}d と、同じ日の全ての行の ret_{N}d の
    中央値から同じ定義で作る(data の行は対象の市場の全銘柄なので、特徴量の市場全体の中央値と同じ銘柄で計算する)。
    業種の強さ(N) = 同じ日・同じ33業種(列 sector33)の銘柄の、銘柄の強さ(N)の中央値。33業種がない行は空。
    どちらも、その日の終値までの値動きだけから計算する(先のデータは使わない)。
    """
    day = data["trade_date"]
    out = pd.DataFrame(index=data.index)
    for n in STRENGTH_DAYS:
        rel_name = f"rel_ret_{n}d"
        if rel_name in data.columns:
            rel = data[rel_name].astype(float)
        else:
            ret = data[f"ret_{n}d"].astype(float)
            rel = ret - ret.groupby(day).transform("median")
        sector = rel.groupby([day, data["sector33"]]).transform("median")
        out[sector_strength_col(n)] = sector.where(data["sector33"].notna())
        out[stock_strength_col(n)] = rel
    return out


def summarize(
    pred: pd.DataFrame,
    filter_: str = FILTER_NONE,
    bank_sectors: Collection[float] = (),
    pick: Pick = PICK_PLAIN,
    blend_weight: float | None = None,
) -> dict[str, float]:
    """予測の表(複数日)から、日ごとの指標の平均と、全体の指標を求める。

    excluded_avg は L の上位20から外れた銘柄の数の1日あたりの平均。excluded_beat は、期間の外れた銘柄の全てのうち、
    市場の中央値に勝った割合(外れた銘柄が1つもない場合は NaN)。
    """
    per_day = daily_table(pred, filter_, bank_sectors, pick, blend_weight)
    return aggregate(
        per_day.drop(columns="trade_date"),
        pred["score"].to_numpy(),
        pred[COL_TARGET_UP].to_numpy(),
        score_is_prob=blend_weight is None,
    )


def daily_table(
    pred: pd.DataFrame,
    filter_: str = FILTER_NONE,
    bank_sectors: Collection[float] = (),
    pick: Pick = PICK_PLAIN,
    blend_weight: float | None = None,
) -> pd.DataFrame:
    """予測の表(複数日)の、日ごとの指標の表(列 trade_date と、daily_metrics の指標)。日付の順。"""
    return pd.DataFrame(
        [
            {
                "trade_date": day,
                **daily_metrics(d, filter_=filter_, bank_sectors=bank_sectors, pick=pick, blend_weight=blend_weight),
            }
            for day, d in pred.groupby("trade_date")
        ]
    )


def aggregate(
    daily: pd.DataFrame, score: np.ndarray, target_up: np.ndarray, score_is_prob: bool = True
) -> dict[str, float]:
    """日ごとの指標の表(trade_date の列はないもの)と、全ての行の予測・正解から、期間の指標を求める(summarize)。

    AUC などは、全ての行をまとめて計算するので、日ごとの指標だけからは求められない。
    score と target_up は同じ行の順番で渡す。score が確率でない場合(score_is_prob=False)は、hit_rate は NaN。
    """
    per_day = daily.copy()
    counts = per_day.pop("cand_count")
    excluded = per_day.pop("excluded_count")
    excluded_beat = per_day.pop("excluded_beat_count")
    result: dict[str, float] = {k: float(per_day[k].mean()) for k in per_day.columns}
    result["cand_avg"] = float(counts.mean())
    result["zero_days"] = float((counts == 0).sum())
    total = float(excluded.sum(min_count=1))
    result["excluded_avg"] = float(excluded.mean())
    result["excluded_beat"] = float(excluded_beat.sum()) / total if total > 0 else float("nan")
    scores = pd.Series(score)
    ups = pd.Series(target_up)
    result.update(
        {
            "days": float(len(per_day)),
            "rows": float(len(scores)),
            "score_std": float(scores.std()),
            "auc": auc_score(ups.to_numpy(), scores.to_numpy()),
            "hit_rate": float(((scores >= const.UP_PROB_THRESHOLD).astype(int) == ups).mean())
            if score_is_prob
            else float("nan"),
            "up_rate": float(ups.mean()),
        }
    )
    return result


# =====================================================================
# 途中保存と再開
# =====================================================================
#
# 区切りは「予測日数 × 学習に使う期間 × 月」で、その月の全ての改善案を計算し終わるたびにまとめて書き足す。
# L のモデルは、ほとんどの改善案が使う(補助のモデル、-A1 と業種の判定の比較の基準)ので、月を区切りにすると、
# 同じモデルを使う改善案が同じ区切りに入り、再開しても学習し直さない。
#
# --out が xxx.csv の場合に作るファイル:
#   xxx.csv             : 指標の表(月ごとの行を書き足し、最後に ALL の行を入れて並べ直す)
#   xxx_days.csv        : 日ごとの指標(ALL の行の、日ごとの指標の平均に使う)
#   xxx_rows\*.npz      : 区切りごとの、全ての行の予測と正解(ALL の行の AUC などは、全ての行がないと計算できない)
#   xxx_conditions.json : 条件(期間、改善案、予測日数、学習に使う期間)と、使った株価の期間

# 書き足す区切り(予測日数、学習に使う期間の表示、月(YYYY-MM))
Unit = tuple[int, str, str]
UNIT_COLUMNS: list[str] = ["horizon", "train_years", "variant", "period"]
PERIOD_ALL: str = "ALL"
CSV_ENCODING: str = "utf-8-sig"
FLOAT_FORMAT: str = "%.6f"
# 条件のうち、引数と合っていなければ再開できない項目
CONDITION_KEYS: tuple[str, ...] = ("from_month", "to_month", "variants", "horizons", "train_years")
# CSV を Excel などで開いていて置き換えられない場合に、やり直す回数と、待つ秒数
REPLACE_RETRY_COUNT: int = 60
REPLACE_RETRY_WAIT_SEC: float = 10.0
# 数でない列(それ以外の列は、float で書く。horizon は整数)
_TEXT_COLUMNS: tuple[str, ...] = ("variant", "title", "horizon", "train_years", "period")


def write_atomic(path: Path, content: bytes, logger: BatchLogger | None = None) -> None:
    """別の名前のファイルに全部書いてから置き換える。途中で止めても、書きかけのファイルは残らない。"""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(content)
        for attempt in range(REPLACE_RETRY_COUNT + 1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == REPLACE_RETRY_COUNT:
                    raise
                if logger is not None:
                    logger.warning("%s に書けません。Excel などで開いていれば閉じてください。やり直します", path.name)
                time.sleep(REPLACE_RETRY_WAIT_SEC)
    finally:
        tmp.unlink(missing_ok=True)


def _csv_text(frame: pd.DataFrame, header: bool, float_format: str | None = FLOAT_FORMAT) -> str:
    text: str = frame.to_csv(index=False, header=header, float_format=float_format)
    return text


def _result_frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    """指標の表。1か月分だけを書く場合も、まとめて書く場合も同じ書き方になるように、数の列を float にそろえる。"""
    frame = pd.DataFrame(records, columns=CSV_COLUMNS)
    return frame.astype({c: float for c in CSV_COLUMNS if c not in _TEXT_COLUMNS})


def _read_text_csv(path: Path) -> pd.DataFrame:
    """CSV を、書いてある文字のまま読む(書き直しても、値の書き方が変わらないようにする)。"""
    return pd.read_csv(path, encoding=CSV_ENCODING, dtype=str, keep_default_na=False)


class ResultStore:
    """評価の途中の結果を、区切り(Unit)ごとにファイルに書き足し、再開するときに読み戻す。"""

    def __init__(self, path: Path, resume: bool = False) -> None:
        self.path = path
        self.resume = resume
        self.days_path = path.with_name(f"{path.stem}_days.csv")
        self.rows_dir = path.with_name(f"{path.stem}_rows")
        self.conditions_path = path.with_name(f"{path.stem}_conditions.json")

    def rows_path(self, unit: Unit) -> Path:
        horizon, years, period = unit
        return self.rows_dir / f"h{horizon}_y{years}_{period}.npz"

    def prepare(
        self, conditions: dict[str, Any], data_days: tuple[date, date], logger: BatchLogger
    ) -> tuple[date, date, set[Unit]]:
        """書き始める準備をする。

        Args:
            conditions: 引数の条件(CONDITION_KEYS の項目)
            data_days: DB の株価の(最も古い日, 最も新しい日)

        Returns:
            (使う株価の最も古い日, 最も新しい日, 終わっている区切り)。
            再開する場合の株価の期間は、最初に実行したときと同じ(後から収集した日は使わない。通しの結果と同じにするため)
        """
        if self.path.exists():
            if not self.resume:
                raise ValueError(
                    f"出力するファイルが既にあります({self.path})。続きから実行する場合は --resume を指定してください"
                )
            return self._load(conditions, data_days, logger)
        if self.resume:
            logger.info("出力するファイルがないので、最初から実行します")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # 同じ名前の前の実行の残りがあれば消す
        self.days_path.unlink(missing_ok=True)
        for old in self.rows_dir.glob("h*_y*_*.npz"):
            old.unlink()
        saved = {**conditions, "data_first_day": data_days[0].isoformat(), "data_last_day": data_days[1].isoformat()}
        write_atomic(self.conditions_path, json.dumps(saved, ensure_ascii=False, indent=2).encode("utf-8"), logger)
        # 指標の表は最後に作る(このファイルがあれば、条件のファイルもある)
        header = _csv_text(pd.DataFrame(columns=CSV_COLUMNS), header=True)
        write_atomic(self.path, header.encode(CSV_ENCODING), logger)
        return data_days[0], data_days[1], set()

    def _load(
        self, conditions: dict[str, Any], data_days: tuple[date, date], logger: BatchLogger
    ) -> tuple[date, date, set[Unit]]:
        if not self.conditions_path.exists():
            raise ValueError(f"条件のファイルがないので再開できません({self.conditions_path})")
        saved = json.loads(self.conditions_path.read_text(encoding="utf-8"))
        wrong = [k for k in CONDITION_KEYS if saved.get(k) != conditions[k]]
        if wrong:
            detail = "、".join(f"{k}: 既存 {saved.get(k)} / 指定 {conditions[k]}" for k in wrong)
            raise ValueError(f"指定した条件が、既存のファイルと合わないので再開できません({detail})")
        table = _read_text_csv(self.path)
        if list(table.columns) != CSV_COLUMNS:
            raise ValueError(f"既存のファイルの列が違うので再開できません({self.path})")
        first_day = date.fromisoformat(saved["data_first_day"])
        last_day = date.fromisoformat(saved["data_last_day"])
        if data_days[1] < last_day:
            raise ValueError(f"DB の株価が、最初に実行したとき({last_day})より少ないので再開できません")
        if data_days[0] != first_day:
            logger.warning("DB の株価の最も古い日が、最初に実行したとき(%s)と違います(%s)", first_day, data_days[0])

        # 全ての改善案の行と、予測・正解のファイルがそろっている区切りだけを、終わったことにする
        monthly = table.loc[table["period"] != PERIOD_ALL]
        done: set[Unit] = set()
        for (horizon, years, period), group in monthly.groupby(["horizon", "train_years", "period"]):
            unit = (int(str(horizon)), str(years), str(period))
            if set(group["variant"]) == set(conditions["variants"]) and self.rows_path(unit).exists():
                done.add(unit)
        # 終わっていない区切りの行(書き足しの途中で止めた分)と、ALL の行は消す
        self._keep(self.path, table, done, logger)
        if self.days_path.exists():
            self._keep(self.days_path, _read_text_csv(self.days_path), done, logger)
        return first_day, last_day, done

    def _keep(self, path: Path, table: pd.DataFrame, done: set[Unit], logger: BatchLogger) -> None:
        keys = zip(table["horizon"], table["train_years"], table["period"], strict=True)
        mask = np.array([(int(h), y, p) in done for h, y, p in keys], dtype=bool)
        write_atomic(path, _csv_text(table.loc[mask], header=True).encode(CSV_ENCODING), logger)

    def append(
        self,
        unit: Unit,
        records: list[dict[str, Any]],
        daily: pd.DataFrame,
        arrays: dict[str, np.ndarray],
        logger: BatchLogger,
    ) -> None:
        """1つの区切りの結果を書き足す。指標の表を最後に書くので、途中で止めた区切りは、終わったことにならない。"""
        self.rows_dir.mkdir(parents=True, exist_ok=True)
        buffer = io.BytesIO()
        np.savez_compressed(buffer, allow_pickle=False, **arrays)
        write_atomic(self.rows_path(unit), buffer.getvalue(), logger)
        # 日ごとの指標は、丸めずに書く(ALL の行を、丸める前の値から計算するため)
        if self.days_path.exists():
            old = self.days_path.read_bytes().decode(CSV_ENCODING)
            text = old + _csv_text(daily, header=False, float_format=None)
        else:
            text = _csv_text(daily, header=True, float_format=None)
        write_atomic(self.days_path, text.encode(CSV_ENCODING), logger)
        old = self.path.read_bytes().decode(CSV_ENCODING)
        write_atomic(self.path, (old + _csv_text(_result_frame(records), header=False)).encode(CSV_ENCODING), logger)

    def finalize(
        self,
        months: list[str],
        variant_keys: Sequence[str],
        horizons: Sequence[int],
        years_labels: Sequence[str],
        logger: BatchLogger,
    ) -> pd.DataFrame:
        """ALL の行を計算し、指標の表を、予測日数・学習に使う期間・改善案の順(月の後に ALL)に並べて書き直す。

        Returns:
            書いた指標の表
        """
        table = _read_text_csv(self.path)
        table = table.loc[table["period"] != PERIOD_ALL]
        daily = (
            pd.read_csv(
                self.days_path,
                encoding=CSV_ENCODING,
                dtype={"variant": str, "train_years": str, "period": str, "trade_date": str},
                float_precision="round_trip",
            )
            if self.days_path.exists()
            else None
        )
        parts: list[str] = [_csv_text(pd.DataFrame(columns=CSV_COLUMNS), header=True)]
        for horizon in horizons:
            for years in years_labels:
                for key in variant_keys:
                    mine = table.loc[
                        (table["horizon"] == str(horizon)) & (table["train_years"] == years) & (table["variant"] == key)
                    ].set_index("period", drop=False)
                    periods = [m for m in months if m in mine.index]
                    if not periods or daily is None:
                        continue
                    mine = mine.loc[periods]
                    parts.append(_csv_text(mine[CSV_COLUMNS], header=False))
                    parts.append(_csv_text(self._all_row(daily, mine, horizon, years, key), header=False))
        write_atomic(self.path, "".join(parts).encode(CSV_ENCODING), logger)
        return pd.read_csv(self.path, encoding=CSV_ENCODING, dtype={"train_years": str})

    def _all_row(self, daily: pd.DataFrame, monthly: pd.DataFrame, horizon: int, years: str, key: str) -> pd.DataFrame:
        """1つの改善案の、全ての月をまとめた行。monthly はその改善案の月ごとの行(月の順)。"""
        periods = list(monthly["period"])
        scores: list[np.ndarray] = []
        ups: list[np.ndarray] = []
        days: list[pd.DataFrame] = []
        for period in periods:
            with np.load(self.rows_path((horizon, years, period))) as saved:
                scores.append(saved[f"score:{key}"])
                ups.append(saved["target_up"])
            days.append(
                daily.loc[
                    (daily["horizon"] == horizon)
                    & (daily["train_years"] == years)
                    & (daily["variant"] == key)
                    & (daily["period"] == period)
                ]
            )
        per_day = pd.concat(days, ignore_index=True).drop(columns=[*UNIT_COLUMNS, "trade_date"])
        score_is_prob = VARIANTS[key].blend_weight is None
        m = aggregate(per_day, np.concatenate(scores), np.concatenate(ups), score_is_prob)
        record = {
            "variant": key, "title": VARIANTS[key].title, "horizon": horizon, "train_years": years,
            "period": PERIOD_ALL, "trees": float(monthly["trees"].astype(float).mean()), **m,
        }  # fmt: skip
        return _result_frame([record])


# =====================================================================
# 全体の流れ
# =====================================================================


def data_range(conn: psycopg.Connection[DictRow]) -> tuple[date, date]:
    """株価がある最も古い日と、株価を取得済みの最も新しい日。"""
    row = conn.execute(
        """
        SELECT (SELECT min(trade_date) FROM daily_price) AS first_day,
               (SELECT max(target_date) FROM fetched_date WHERE data_type = %s AND status = %s) AS last_day
        """,
        (const.DATA_TYPE_PRICE, const.FETCH_STATUS_FETCHED),
    ).fetchone()
    if row is None or row["first_day"] is None or row["last_day"] is None:
        raise ValueError("株価がありません")
    return row["first_day"], row["last_day"]


def bank_sector_codes(conn: psycopg.Connection[DictRow]) -> set[float]:
    """銀行業の33業種コード。特徴量 sector33 と比べられるように、数にする。"""
    rows = conn.execute(
        "SELECT DISTINCT sector33_code FROM stock_master WHERE sector33_name = %s AND sector33_code IS NOT NULL",
        (BANK_SECTOR_NAME,),
    ).fetchall()
    return {float(r["sector33_code"]) for r in rows}


def train_years_label(train_years: int | None) -> str:
    """CSV とログに出す、学習に使う期間の表示(5、10、全期間は ALL)。"""
    return TRAIN_YEARS_ALL if train_years is None else str(train_years)


def train_years_text(label: str) -> str:
    """ログに出す、学習に使う期間(5年、10年、全期間)。label は train_years_label の値。"""
    return "全期間" if label == TRAIN_YEARS_ALL else f"{label}年"


def train_rows(rows: pd.DataFrame, month_start: date, train_years: int | None) -> pd.DataFrame:
    """その月の学習に使う行。正解の日がその月の初日より前の行で、train_years を指定した場合は直近N年の行だけ。

    直近N年は、本番の学習(TRAIN_PERIOD_YEARS)と同じく、日付がその月の初日のN年前以降の行とする。
    """
    start_ts = pd.Timestamp(month_start)
    mask = rows[COL_TARGET_DATE] < start_ts
    if train_years is not None:
        mask &= rows["trade_date"] >= pd.Timestamp(business_day.years_before(month_start, train_years))
    return rows.loc[mask]


def evaluate(
    conn: psycopg.Connection[DictRow],
    months: list[tuple[date, date]],
    variant_keys: Sequence[str],
    horizons: Sequence[int],
    logger: BatchLogger,
    train_years_list: Sequence[int | None],
    store: ResultStore,
) -> pd.DataFrame:
    """改善案 × 予測日数 × 学習に使う期間 × 月 の指標の表を計算して store に書き、書いた表を返す。

    train_years_list は学習に使う期間(直近N年)のリスト。None は全期間。
    区切り(予測日数 × 学習に使う期間 × 月)が終わるたびに書き足し、終わっている区切りは計算しない。
    """
    month_labels = [start.strftime("%Y-%m") for start, _ in months]
    years_labels = [train_years_label(y) for y in train_years_list]
    conditions: dict[str, Any] = {
        "from_month": month_labels[0],
        "to_month": month_labels[-1],
        "variants": list(variant_keys),
        "horizons": list(horizons),
        "train_years": years_labels,
    }
    first_day, last_day, done = store.prepare(conditions, data_range(conn), logger)
    total = len(horizons) * len(years_labels) * len(months)
    if done:
        logger.info("%d個の区切りのうち、%d個は終わっているので飛ばします", total, len(done))
    if len(done) == total:
        return store.finalize(month_labels, variant_keys, horizons, years_labels, logger)
    logger.info("株価の期間: %s 〜 %s", first_day, last_day)
    started = time.monotonic()
    # トレンドラインの線を引く計算は重いので、それを使う改善案(O)を選んだときだけ行う
    with_trendline = any("trendline" in VARIANTS[key].extra for key in variant_keys)
    data = features.build_features(conn, last_day, first_day, target_codes(conn), with_trendline=with_trendline)
    logger.info("特徴量を計算しました(%s行、%.0f秒)", f"{len(data):,}", time.monotonic() - started)
    odp_names = set(extra_features.ODP_FEATURES)
    if any(odp_names & set(VARIANTS[key].feature_names()) for key in variant_keys):
        # 経常利益版の特徴量を使う改善案(Y2)を選んだときだけ、列を足す
        data = data.join(extra_features.ordinary_profit_features(conn, data, last_day))
        logger.info("経常利益版の特徴量を足しました(開始から%.0f秒)", time.monotonic() - started)
    if any(not VARIANTS[key].pick.is_plain() for key in variant_keys):
        # 業種の判定の改善案を選んだときだけ、業種の強さ・銘柄の強さを計算する
        strengths = strength_columns(data)
        for column in strengths.columns:
            data[column] = strengths[column]
    bank_sectors = bank_sector_codes(conn)
    if not bank_sectors:
        logger.warning("銘柄マスタに%sがないので、銀行業の割合は出せません", BANK_SECTOR_NAME)

    for horizon in horizons:
        pending = [
            (train_years, month)
            for train_years in train_years_list
            for month in months
            if (horizon, train_years_label(train_years), month[0].strftime("%Y-%m")) not in done
        ]
        if not pending:
            continue
        rows = add_comparison_targets(add_relative_target(add_targets(data, horizon)))
        for train_years, month in pending:
            evaluate_unit(rows, month, variant_keys, horizon, train_years, logger, bank_sectors, store)
    return store.finalize(month_labels, variant_keys, horizons, years_labels, logger)


def needs_base(variant: Variant) -> bool:
    """L の上位20から外れた銘柄(excluded_avg、excluded_beat)を数える改善案か。L と、業種の判定の改善案。"""
    return variant.key == BASE_VARIANT_KEY or not variant.pick.is_plain() or bool(variant.drop)


def predict_columns(
    cache: PredictCache, variant: Variant, train_all: pd.DataFrame, test: pd.DataFrame, valid_start: date
) -> tuple[dict[str, np.ndarray], float]:
    """改善案のモデルの予測(score)と、絞り込む場合は補助のモデルの予測(up_prob、pred_rate)。

    L と GL の順位を混ぜる案は、L と GL のモデルの予測(_l_score、_gl_score)と、日ごとに全銘柄の中の順位の割合を
    混ぜた点数(score)を返す。木の本数は2つのモデルの平均。

    Returns:
        (列の名前 → 予測した値, 木の本数)
    """
    columns: dict[str, np.ndarray]
    rounds: float
    if variant.blend_weight is None:
        score, rounds = cached_fit_predict(cache, variant, train_all, test, valid_start)
        columns = {"score": score}
    else:
        (l_score, l_rounds), (gl_score, gl_rounds) = [
            cached_fit_predict(cache, VARIANTS[key], train_all, test, valid_start) for key in BLEND_KEYS
        ]
        mixed = blend_scores(
            pd.Series(l_score, index=test.index),
            pd.Series(gl_score, index=test.index),
            variant.blend_weight,
            test["trade_date"],
        )
        columns = {"score": mixed.to_numpy(), COL_L_SCORE: l_score, COL_GL_SCORE: gl_score}
        rounds = (l_rounds + gl_rounds) / 2
    if variant.filter != FILTER_NONE:
        up_model, price_model = helper_models(variant)
        columns[COL_UP_PROB] = cached_fit_predict(cache, up_model, train_all, test, valid_start)[0]
        columns[COL_PRED_RATE] = cached_fit_predict(cache, price_model, train_all, test, valid_start)[0]
    return columns, rounds


def evaluate_unit(
    rows: pd.DataFrame,
    month: tuple[date, date],
    variant_keys: Sequence[str],
    horizon: int,
    train_years: int | None,
    logger: BatchLogger,
    bank_sectors: Collection[float],
    store: ResultStore,
) -> None:
    """1つの区切り(予測日数 × 学習に使う期間 × 月)について、全ての改善案を計算して store に書き足す。"""
    years = train_years_label(train_years)
    month_start, month_end = month
    period = month_start.strftime("%Y-%m")
    start_ts, end_ts = pd.Timestamp(month_start), pd.Timestamp(month_end)
    test = rows.loc[(rows["trade_date"] >= start_ts) & (rows["trade_date"] < end_ts)]
    if test.empty:
        logger.warning("%d営業日後 %s: 正解の出ている行がないので飛ばします", horizon, month_start)
        return
    train_all = train_rows(rows, month_start, train_years)
    valid_start = business_day.months_before(month_start, const.VALID_PERIOD_MONTHS)
    # 学習したモデルの予測を、モデルの設定ごとに覚えておき、同じ設定の改善案で使い回す
    # (予測日数、学習に使う期間、月のどれかが違うとモデルも違うので、区切りごとに作り直す)
    cache: PredictCache = {}
    records: list[dict[str, Any]] = []
    days: list[pd.DataFrame] = []
    arrays: dict[str, np.ndarray] = {"target_up": test[COL_TARGET_UP].to_numpy()}
    for key in variant_keys:
        variant = VARIANTS[key]
        begin = time.monotonic()
        predicted, rounds = predict_columns(cache, variant, train_all, test, valid_start)
        columns = ["trade_date", "code", COL_TARGET_RATE, COL_TARGET_UP, "turnover_20d_log", "sector33"]
        columns += [c for c in STRENGTH_COLUMNS if c in test.columns]
        pred = test[columns].assign(**predicted)
        if needs_base(variant):
            # L の上位20と比べるため、L の予測も並べる(L と同じモデルなら、覚えておいた予測を使い回す)
            base, _ = predict_columns(cache, VARIANTS[BASE_VARIANT_KEY], train_all, test, valid_start)
            pred = pred.assign(
                **{
                    COL_BASE_SCORE: base["score"],
                    COL_BASE_UP_PROB: base[COL_UP_PROB],
                    COL_BASE_PRED_RATE: base[COL_PRED_RATE],
                }
            )
        per_day = daily_table(pred, variant.filter, bank_sectors, variant.pick, variant.blend_weight)
        score = pred["score"].to_numpy()
        score_is_prob = variant.blend_weight is None
        m = aggregate(per_day.drop(columns="trade_date"), score, arrays["target_up"], score_is_prob)
        records.append({"variant": key, "title": variant.title, "horizon": horizon, "train_years": years,
                        "period": period, "trees": rounds, **m})  # fmt: skip
        arrays[f"score:{key}"] = score
        per_day["trade_date"] = per_day["trade_date"].dt.strftime("%Y-%m-%d")
        labels = pd.DataFrame(
            {"horizon": horizon, "train_years": years, "variant": key, "period": period}, index=per_day.index
        )
        days.append(pd.concat([labels, per_day], axis=1))
        logger.info(
            "%d営業日後 %s(%s) 学習 %s %s: 上位20の超過 %+.2f%% 勝率 %.1f%% ランクIC %+.3f 候補 %.1f銘柄/日"
            " 0銘柄の日 %d日 銀行業の割合 %.1f%% 最多の業種の割合 %.1f%% 木 %d本(%.0f秒)",
            horizon, key, variant.title, train_years_text(years), period,
            m["top20_excess"] * 100, m["top20_beat"] * 100, m["rank_ic"], m["cand_avg"], m["zero_days"],
            m["top20_bank_share"] * 100, m["top20_max_sector_share"] * 100, rounds,
            time.monotonic() - begin,
        )  # fmt: skip
    store.append((horizon, years, period), records, pd.concat(days, ignore_index=True), arrays, logger)
    logger.info("%d営業日後 学習 %s %s: ここまでの結果を保存しました", horizon, train_years_text(years), period)


def log_summary(result: pd.DataFrame, logger: BatchLogger) -> None:
    """全期間(ALL)の結果を、予測日数ごとにログに出す。学習に使う期間(train_years)も出す。"""
    all_rows = result.loc[result["period"] == "ALL"]
    for horizon, group in all_rows.groupby("horizon"):
        logger.info("===== %d営業日後(全ての月)=====", horizon)
        for r in group.to_dict("records"):
            logger.info(
                "%s %-22s 学習 %s 上位20の超過 %+.2f%% 勝率 %.1f%% 流動性ありの超過 %+.2f%% ランクIC %+.3f AUC %.3f"
                " 木 %.0f本 候補 %.1f銘柄/日 0銘柄の日 %.0f日 騰落率(0銘柄の日は0%%) %+.2f%%"
                " 銀行業の割合 %.1f%% 最多の業種の割合 %.1f%% Lの上位20から外れた %.1f銘柄/日(勝ち %.1f%%)",
                r["variant"], r["title"], train_years_text(str(r["train_years"])),
                float(r["top20_excess"]) * 100, float(r["top20_beat"]) * 100,
                float(r["top20_liquid_excess"]) * 100, float(r["rank_ic"]), float(r["auc_daily"]), float(r["trees"]),
                float(r["cand_avg"]), float(r["zero_days"]), float(r["top20_return_cash"]) * 100,
                float(r["top20_bank_share"]) * 100, float(r["top20_max_sector_share"]) * 100,
                float(r["excluded_avg"]), float(r["excluded_beat"]) * 100,
            )  # fmt: skip


def parse_month(text: str) -> date:
    """YYYY-MM を、その月の1日にする。"""
    try:
        return datetime.strptime(text, "%Y-%m").date()
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"月の形式が正しくありません({text})。YYYY-MM で指定してください") from e


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="予測精度の改善案を比べる(読み取り専用)")
    parser.add_argument("--from-month", type=parse_month, required=True, help="評価する最初の月(YYYY-MM)")
    parser.add_argument("--to-month", type=parse_month, required=True, help="評価する最後の月(YYYY-MM)")
    parser.add_argument("--variants", default=",".join(VARIANTS), help="比べる改善案(例: A,B,C)")
    parser.add_argument("--horizons", default=",".join(map(str, const.PREDICT_HORIZONS)), help="予測日数(例: 5,10)")
    parser.add_argument(
        "--train-years",
        default="",
        help="学習に使う期間(直近N年)を比べる(例: 5,10)。省略した場合は全期間で学習する",
    )
    parser.add_argument(
        "--out",
        default="",
        help="結果の CSV のパス(相対パスは stock_prediction_batch が起点)。省略した場合は logs の evaluate_日時.csv",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="--out のファイルがあれば、終わっている区切り(月)を飛ばして、残りだけを計算する",
    )
    args = parser.parse_args(argv)
    if args.resume and not args.out:
        parser.error("--resume を指定する場合は、--out も指定してください")
    args.variant_keys = list(dict.fromkeys(v.strip() for v in args.variants.split(",") if v.strip()))
    unknown = [v for v in args.variant_keys if v not in VARIANTS]
    if unknown:
        parser.error(f"改善案の名前が正しくありません({','.join(unknown)})")
    args.horizon_list = list(dict.fromkeys(int(h) for h in args.horizons.split(",") if h.strip()))
    try:
        years = [int(y) for y in args.train_years.split(",") if y.strip()]
    except ValueError:
        parser.error(f"--train-years は 5,10 のように年数をカンマで区切って指定してください({args.train_years})")
    if any(y < 1 for y in years):
        parser.error(f"--train-years には1以上の年数を指定してください({args.train_years})")
    args.train_years_list = list(dict.fromkeys(years)) if years else [None]
    if args.from_month > args.to_month:
        parser.error("--from-month は --to-month 以前の月を指定してください")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logger = get_logger(LABEL, today_jst())
    path: Path = (
        resolve_path(args.out)
        if args.out
        else resolve_path(const.LOG_DIR) / f"evaluate_{datetime.now().strftime('%Y%m%d_%H%M')}.csv"
    )
    store = ResultStore(path, args.resume)
    logger.info(
        "処理を開始します(月: %s 〜 %s、改善案: %s、予測日数: %s、学習に使う期間: %s)",
        args.from_month.strftime("%Y-%m"), args.to_month.strftime("%Y-%m"), ",".join(args.variant_keys),
        ",".join(map(str, args.horizon_list)), ",".join(train_years_label(y) for y in args.train_years_list),
    )  # fmt: skip
    started = time.monotonic()
    try:
        with db.connect() as conn:
            # 読み取り専用にする。間違って書き込もうとしても、DB が拒否する
            conn.execute("SET default_transaction_read_only = on")
            result = evaluate(
                conn,
                month_ranges(args.from_month, args.to_month),
                args.variant_keys,
                args.horizon_list,
                logger,
                args.train_years_list,
                store,
            )
    except KeyboardInterrupt:
        logger.warning(
            "中断しました。終わった月の結果は %s にあります。"
            "同じ条件に --out と --resume を付けると、続きから実行します",
            path,
        )
        return 1
    except Exception:
        logger.exception("失敗しました")
        return 1
    log_summary(result, logger)
    logger.info("処理を終了します(結果: %s、%.0f分)", path, (time.monotonic() - started) / 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
