"""本番の予測(prediction)に業種の判定(A1-10-4・A2-10-4)を当てはめたら、買い候補がどうなっていたかを調べるツール。

本番のバッチからは呼ばない。DB は読み取り専用(接続後に read only にする)で、何も書き換えない。

  L        本番と同じ選び方(predict_core.rank_candidates)の上位20。prediction.buy_rank と一致するかも確かめる
  A1-10-4  L の候補から、業種の強さ(10)が −4% 未満の業種の銘柄を外して上位20
  A2-10-4  A1-10-4 と同じ。ただし銘柄の強さ(10)がプラスの銘柄は外さない

業種の強さ・銘柄の強さ・A1・A2 の外し方は、tools.evaluate_model の関数(strength_columns、select_top、sector_shares)を
そのまま使う。市場全体の中央値は、対象の市場の全銘柄で取る。業種は、予測がある行は prediction.sector33_code
(予測した時点の33業種)、予測がない銘柄は銘柄マスタの今の値を使う。
L が上昇確率の足切りを置き換えた日は、A1・A2 も同じ候補から選ぶ。外したあとの置き換えはしない。

実際の成績(答え合わせ)は、予測日数 20(const.MAIN_HORIZON)の検証済みの行だけで集計する。市場と成績の指標の定義は
tools.analyze_sector_candidates と同じ(市場 = 同じ target_date の全銘柄の change_rate の中央値。
勝った = change_rate が市場より大きい)。予測日は、検証済みの行があり、結果待ち(PENDING)の行がなければ検証済みとする。

実行(stock_prediction_batch のフォルダで):
  python -m tools.simulate_sector_exclusion --from 2026-10-01
結果は logs/simulate_sector_YYYYMMDD_HHMM.md。
"""

import argparse
import sys
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg
from psycopg.rows import DictRow

import const
from common import db
from common.args import today_jst
from common.env import resolve_path
from common.logger import BatchLogger, get_logger
from common.stock_code import display_code
from core import features, predict_core
from core.train_core import target_codes
from tools import analyze_sector_candidates as an
from tools import evaluate_model as ev
from tools.verify_full_run import md_table, pct1

LABEL: str = "業種の判定の当てはめ"

DEFAULT_FROM: date = date(2026, 10, 1)
# 当てはめる改善案(業種の強さの日数とボーダーは、評価ツールの定義から取る)
A1_KEY: str = "A1-10-4"
A2_KEY: str = "A2-10-4"
A1_PICK: ev.Pick = ev.VARIANTS[A1_KEY].pick
A2_PICK: ev.Pick = ev.VARIANTS[A2_KEY].pick
DAYS: int = A1_PICK.exclude_days
SECTOR_COL: str = ev.sector_strength_col(DAYS)
STOCK_COL: str = ev.stock_strength_col(DAYS)
KEYS: tuple[str, ...] = ("L", "A1", "A2")

PREDICTION_COLUMNS: list[str] = [
    "code", "pred_date", "up_prob", "rel_prob", "pred_price", "base_price", "sector33_code", "buy_rank",
    "target_date", "change_rate", "verify_status",
]  # fmt: skip
# 成績が出ていない行の表示
UNVERIFIED_LABEL: str = "未検証"
UNVERIFIABLE_LABEL: str = "検証不能"


@dataclass(frozen=True)
class DayResult:
    """1日分の結果。tops の表は上から順位の順で、列 rank(順位)を持つ。"""

    pred_date: date
    tops: dict[str, pd.DataFrame]  # "L"、"A1"、"A2" → 上位の表
    fallback: bool  # L が上昇確率の足切りを置き換えたか
    mismatch: int  # 順位が prediction.buy_rank と違う銘柄の数(0 なら一致)
    verified: bool  # 検証済みの予測日か
    a2_ranks: dict[str, int]  # A2 の順の、全候補の順位(上位20より下も含む)


# ---------------------------------------------------------------------
# 読み込み
# ---------------------------------------------------------------------
def load_predictions(conn: psycopg.Connection[DictRow], date_from: date, date_to: date | None) -> pd.DataFrame:
    """主となる日数の予測を読む。date_to が None なら最新の予測日まで。"""
    rows = conn.execute(
        f"SELECT {', '.join(PREDICTION_COLUMNS)} FROM prediction"  # noqa: S608 (カラム名は定数)
        " WHERE horizon = %s AND pred_date >= %s AND (%s::date IS NULL OR pred_date <= %s::date)"
        " ORDER BY pred_date, code",
        (const.MAIN_HORIZON, date_from, date_to, date_to),
    ).fetchall()
    df = pd.DataFrame(rows, columns=PREDICTION_COLUMNS)
    for column in ("up_prob", "rel_prob", "pred_price", "base_price"):
        df[column] = df[column].astype(float)
    df["buy_rank"] = pd.to_numeric(df["buy_rank"], errors="coerce")
    df["change_rate"] = pd.to_numeric(df["change_rate"], errors="coerce").astype(float)
    return df


def load_names(conn: psycopg.Connection[DictRow]) -> tuple[dict[str, str], dict[str, str]]:
    """(銘柄コード → 会社名, 33業種コード → 33業種名)。"""
    rows = conn.execute("SELECT code, name, sector33_code, sector33_name FROM stock_master").fetchall()
    names = {str(r["code"]): str(r["name"]) for r in rows}
    sectors = {str(r["sector33_code"]): str(r["sector33_name"]) for r in rows if r["sector33_code"] is not None}
    return names, sectors


# ---------------------------------------------------------------------
# 計算(DB を読まない部分)
# ---------------------------------------------------------------------
def sector_number(codes: pd.Series) -> pd.Series:
    """33業種コード(文字列)を、特徴量 sector33 と同じく数にする。ない場合は NaN。"""
    return pd.to_numeric(codes, errors="coerce").astype(float)


def with_prediction_sector(data: pd.DataFrame, preds: pd.DataFrame) -> pd.DataFrame:
    """予測がある行の列 sector33 を、予測した時点の33業種(NULL も含む)に置き換える。行と index は data と同じ。"""
    keys = pd.MultiIndex.from_arrays([data["trade_date"], data["code"]])
    index = pd.MultiIndex.from_arrays([pd.to_datetime(preds["pred_date"]), preds["code"]])
    sector = pd.Series(sector_number(preds["sector33_code"]).to_numpy(), index=index)
    predicted = keys.isin(index)
    out = data.copy()
    out["sector33"] = out["sector33"].astype(float)
    out.loc[predicted, "sector33"] = sector.reindex(keys[predicted]).to_numpy()
    return out


def with_outcome(preds: pd.DataFrame) -> pd.DataFrame:
    """成績の列を整える。検証済みでない行の change_rate は空にし、市場の中央値の列 market_median を足す。

    preds は予測日数が1つだけで、予測日ごとに全銘柄の行があること。
    """
    out = preds.copy()
    out["change_rate"] = out["change_rate"].where(out["verify_status"] == const.VERIFY_STATUS_VERIFIED)
    out["market_median"] = an.prepare(out, [])["market_median"]
    return out


def is_verified_day(main: pd.DataFrame) -> bool:
    """1日分の予測が検証済みか(検証済みの行があり、結果待ちの行がない)。"""
    status = main["verify_status"]
    done = (status == const.VERIFY_STATUS_VERIFIED).any()
    return bool(done and not (status == const.VERIFY_STATUS_PENDING).any())


def candidates(main: pd.DataFrame) -> tuple[pd.DataFrame, bool]:
    """1日分の予測から、買い候補になれる銘柄を本番の順に並べて返す。2つ目は、足切りを置き換えたか。

    このツールは方式R(市場比の確率の順)の予測を調べたものなので、方式R で並べる(2026-11-27 から本番は方式B)。
    """
    pool = predict_core._sorted_pool(main, method="R")
    if len(pool) >= const.BUY_CANDIDATE_COUNT:
        return pool, False
    return predict_core._sorted_pool(main, predict_core._fallback_threshold(main), "R"), True


def pick_tops(pool: pd.DataFrame, top_n: int = const.BUY_CANDIDATE_COUNT) -> dict[str, pd.DataFrame]:
    """本番の順に並んだ候補 pool(列 SECTOR_COL、STOCK_COL を持つ)から、L・A1・A2 の上位を選ぶ。

    評価ツールの select_top は点数(score)の高い順に選ぶので、本番の順(市場比の確率、同じ値は銘柄コード順)が
    そのまま保たれるように、並び順から重ならない点数を作る。
    """
    scored = pool.assign(score=range(len(pool), 0, -1))
    tops = {
        "L": scored.head(top_n),
        "A1": ev.select_top(scored, A1_PICK, top_n),
        "A2": ev.select_top(scored, A2_PICK, top_n),
    }
    return {k: v.assign(rank=range(1, len(v) + 1)) for k, v in tops.items()}


def rank_mismatch(main: pd.DataFrame) -> int:
    """本番の選び方(方式R)の順位と prediction.buy_rank が違う銘柄の数。"""
    mine = predict_core.rank_candidates(main, method="R")
    stored = main.loc[main["buy_rank"].notna()].set_index("code")["buy_rank"].astype(int)
    a = {str(c): int(r) for c, r in mine.items()}
    b = {str(c): int(r) for c, r in stored.items()}
    return sum(a.get(c) != b.get(c) for c in set(a) | set(b))


def simulate_day(pred_date: date, main: pd.DataFrame) -> DayResult:
    """1日分の予測(強さの列と sector33 を付けたもの)を当てはめる。"""
    pool, fallback = candidates(main)
    a2_all = pick_tops(pool, max(len(pool), 1))["A2"]
    a2_ranks = {str(c): int(r) for c, r in zip(a2_all["code"], a2_all["rank"], strict=True)}
    return DayResult(pred_date, pick_tops(pool), fallback, rank_mismatch(main), is_verified_day(main), a2_ranks)


def weak_sectors(strength: pd.DataFrame) -> list[tuple[float, float]]:
    """1日分の行から、業種の強さがボーダー未満の(33業種コード, 業種の強さ)を、弱い順に返す。"""
    weak = strength.loc[strength[SECTOR_COL] < A1_PICK.exclude_rate, ["sector33", SECTOR_COL]]
    unique = weak.drop_duplicates("sector33").sort_values([SECTOR_COL, "sector33"])
    return [(float(s), float(v)) for s, v in unique.itertuples(index=False, name=None)]


def monthly_shares(days: Sequence[DayResult], bank_sectors: Collection[float]) -> list[list[str]]:
    """月ごとの、銀行業の割合と最も多い業種の割合(評価ツールと同じく、日ごとの割合の平均)。"""
    records = [
        {"month": d.pred_date.strftime("%Y-%m"), "key": k, **ev.sector_shares(d.tops[k], bank_sectors)}
        for d in days
        for k in KEYS
    ]
    mean = pd.DataFrame(records).groupby(["month", "key"]).mean()
    counts = pd.Series([d.pred_date.strftime("%Y-%m") for d in days]).value_counts()
    return [
        [month, str(counts[month])]
        + [pct1(float(mean.loc[(month, k), "top20_bank_share"])) for k in KEYS]
        + [pct1(float(mean.loc[(month, k), "top20_max_sector_share"])) for k in KEYS]
        for month in sorted(counts.index)
    ]


# ---------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------
class Names:
    """出力に使う名前。"""

    def __init__(self, stocks: dict[str, str], sectors: dict[str, str]) -> None:
        self.stocks = stocks
        self.sectors = {float(k): v for k, v in sectors.items()}

    def stock(self, code: str) -> str:
        return self.stocks.get(code, "-").replace("|", "\\|")

    def sector(self, number: float) -> str:
        return "-" if pd.isna(number) else self.sectors.get(float(number), str(int(number)))


def pct_signed(value: float) -> str:
    """強さを、符号付きの % で小数1桁にする。空は -。"""
    return "-" if pd.isna(value) else f"{value * 100:+.1f}%"


def section_daily(
    days: Sequence[DayResult], strength: pd.DataFrame, names: Names, bank_sectors: Collection[float]
) -> list[str]:
    by_date = dict(iter(strength.groupby("trade_date")))
    rows: list[list[str]] = []
    for d in days:
        weak = weak_sectors(by_date[pd.Timestamp(d.pred_date)])
        base = set(d.tops["L"]["code"])
        row = [
            d.pred_date.isoformat() + ("(置換)" if d.fallback else ""),
            "、".join(f"{names.sector(s)} {pct_signed(v)}" for s, v in weak) or "なし",
        ]
        row += [str(int(d.tops[k]["sector33"].isin(list(bank_sectors)).sum())) for k in KEYS]
        row += [str(len(base - set(d.tops[k]["code"]))) for k in ("A1", "A2")]
        row += [str(len(d.tops[k])) for k in KEYS]
        rows.append(row)
    headers = [
        "予測日", f"外れた業種(業種の強さ({DAYS}))", "銀行業 L", "銀行業 A1", "銀行業 A2",
        "L から入替 A1", "L から入替 A2", "候補数 L", "候補数 A1", "候補数 A2",
    ]  # fmt: skip
    return [
        "## 2 日ごとの結果",
        "",
        "「外れた業種」は、その日に業種の強さがボーダー未満だった全ての業種(候補がいない業種も含む)。"
        "「L から入替」は、L の上位20のうち、その案の上位に入らなかった銘柄の数。"
        "(置換)は、上昇確率の足切りを置き換えた日。",
        "",
        *md_table(headers, rows),
    ]


def exception_rows(days: Sequence[DayResult], bank_sectors: Collection[float]) -> pd.DataFrame:
    """A2 の上位のうち、弱い業種だが銘柄の強さがプラスで残った銘柄。銀行業を先頭に、業種・予測日・順位の順。"""
    parts = []
    for d in days:
        top = d.tops["A2"]
        kept = top.loc[(top[SECTOR_COL] < A2_PICK.exclude_rate) & (top[STOCK_COL] > 0)]
        parts.append(kept.assign(pred_date=d.pred_date))
    out = pd.concat(parts, ignore_index=True)
    out["_not_bank"] = ~out["sector33"].isin(list(bank_sectors))
    return out.sort_values(["_not_bank", "sector33", "pred_date", "rank"]).drop(columns="_not_bank")


def section_exceptions(days: Sequence[DayResult], names: Names, bank_sectors: Collection[float]) -> list[str]:
    kept = exception_rows(days, bank_sectors)
    bank = kept.loc[kept["sector33"].isin(list(bank_sectors))]
    lines = [
        "## 3 A2 の例外で残った銘柄",
        "",
        f"業種の強さ({DAYS})が {pct_signed(A2_PICK.exclude_rate)} 未満の業種だが、銘柄の強さ({DAYS})がプラスなので "
        "A2 の上位20に入った銘柄(条件を満たしても上位20に入らなかった銘柄は含まない)。銀行業が先頭。",
        "",
        f"- 全業種: のべ {len(kept)}件、{kept['code'].nunique()}銘柄",
        f"- 銀行業: のべ {len(bank)}件、{bank['code'].nunique()}銘柄",
        "",
    ]
    if kept.empty:
        return [*lines, "該当なし。", ""]
    if not bank.empty:
        summary = bank.groupby("code", sort=True).agg(
            n=("rank", "size"), first=("pred_date", "min"), last=("pred_date", "max"), best=("rank", "min")
        )
        lines += ["### 銀行業の銘柄ごとのまとめ", ""]
        lines += md_table(
            ["コード", "名称", "日数", "最初の予測日", "最後の予測日", "A2 での最高順位"],
            [
                [display_code(str(c)), names.stock(str(c)), str(r["n"]), str(r["first"]), str(r["last"]),
                 str(r["best"])]
                for c, r in summary.sort_values("n", ascending=False, kind="stable").iterrows()
            ],
        )  # fmt: skip
        lines += ["### 一覧", ""]
    rows = [
        [str(r["pred_date"]), display_code(str(r["code"])), names.stock(str(r["code"])),
         names.sector(r["sector33"]), pct_signed(r[STOCK_COL]), pct_signed(r[SECTOR_COL]), str(r["rank"])]
        for r in kept.to_dict("records")
    ]  # fmt: skip
    headers = ["予測日", "コード", "名称", "業種名", f"銘柄の強さ({DAYS})", f"業種の強さ({DAYS})", "A2 での順位"]
    return lines + md_table(headers, rows)


def section_latest(day: DayResult, names: Names) -> list[str]:
    lines = [f"## 4 一番最近の予測日({day.pred_date})の上位20", ""]
    for key, title in (("L", "L(本番)"), ("A1", A1_KEY), ("A2", A2_KEY)):
        rows = [
            [str(r["rank"]), display_code(str(r["code"])), names.stock(str(r["code"])), names.sector(r["sector33"]),
             pct_signed(r[STOCK_COL]), pct_signed(r[SECTOR_COL])]
            for r in day.tops[key].to_dict("records")
        ]  # fmt: skip
        headers = ["順位", "コード", "名称", "業種名", f"銘柄の強さ({DAYS})", f"業種の強さ({DAYS})"]
        lines += [f"### {title}", "", *md_table(headers, rows)]
    return lines


# ---------------------------------------------------------------------
# 実際の成績(答え合わせ)
# ---------------------------------------------------------------------
STAT_HEADERS: list[str] = ["件数", "上がった割合", "平均騰落率", "市場に勝った割合", "市場との差の平均"]
SWAP_HEADERS: list[str] = ["件数", "平均騰落率", "市場に勝った割合", "市場との差の平均"]


def opt_signed(value: float | None) -> str:
    """成績の騰落率・市場との差を、符号付きの % で小数1桁にする。None は -。"""
    return "-" if value is None else pct_signed(value)


def stat_cells(rows: pd.DataFrame) -> list[str]:
    """STAT_HEADERS の順の値。"""
    s = an.perf_stats(rows)
    return [f"{s.n:,}", pct1(s.up_rate), opt_signed(s.mean_change), pct1(s.beat_rate), opt_signed(s.mean_diff)]


def swap_cells(rows: pd.DataFrame) -> list[str]:
    """SWAP_HEADERS の順の値(上がった割合を除く)。"""
    cells = stat_cells(rows)
    return [cells[0], *cells[2:]]


def only_in(day: DayResult, a: str, b: str) -> pd.DataFrame:
    """案 a の上位にあって、案 b の上位にない銘柄。"""
    top = day.tops[a]
    return top.loc[~top["code"].isin(day.tops[b]["code"])].assign(pred_date=day.pred_date, verified=day.verified)


def gather(days: Sequence[DayResult], a: str, b: str) -> pd.DataFrame:
    """全ての日の only_in をまとめる。"""
    return pd.concat([only_in(d, a, b) for d in days], ignore_index=True)


def verified_only(rows: pd.DataFrame) -> pd.DataFrame:
    """検証済みの日の行だけにする(検証不能の行は change_rate が空なので、perf_stats が除く)。"""
    return rows.loc[rows["verified"].astype(bool)]


def changed_days(days: Sequence[DayResult]) -> list[DayResult]:
    """業種が外れて上位20が変わった日(A2 が L と違う日は、必ず A1 も違う)。"""
    return [d for d in days if set(d.tops["L"]["code"]) != set(d.tops["A1"]["code"])]


def section_performance(days: Sequence[DayResult]) -> list[str]:
    done = [d for d in days if d.verified]
    lines = [
        "## 5 案ごとの成績(検証済みの日だけ)",
        "",
        f"市場 = 同じ target_date・予測日数 {const.MAIN_HORIZON} の全銘柄の change_rate の中央値。"
        "「勝った」は change_rate が市場より大きいこと。件数と平均は、銘柄と日ののべで数える"
        "(検証不能の行は含まない)。",
        "",
    ]
    for title, target in (("期間全体", done), ("業種が外れて上位20が変わった日だけ", changed_days(done))):
        lines += [f"### {title}({len(target)}日)", ""]
        if not target:
            lines += ["該当なし。", ""]
            continue
        rows = [[k, *stat_cells(pd.concat([d.tops[k] for d in target], ignore_index=True))] for k in KEYS]
        lines += md_table(["案", *STAT_HEADERS], rows)
    return lines


def section_swapped(days: Sequence[DayResult], bank_sectors: Collection[float]) -> list[str]:
    rows: list[list[str]] = []
    for key in ("A1", "A2"):
        out = verified_only(gather(days, "L", key))
        entered = verified_only(gather(days, key, "L"))
        bank = out.loc[out["sector33"].isin(list(bank_sectors))]
        for name, sub in (
            ("L から外れた銘柄", out),
            ("外れた銘柄のうち銀行業だけ", bank),
            ("代わりに入った銘柄", entered),
        ):
            rows.append([key, name, *swap_cells(sub)])
    return [
        "## 6 入れ替わった銘柄の成績(検証済みの日だけ)",
        "",
        "L の上位20と、その案の上位20を日ごとに比べた、のべの成績。",
        "",
        *md_table(["案", "区分", *SWAP_HEADERS], rows),
    ]


def outcome_cells(row: dict[Any, Any], verified: bool) -> list[str]:
    """1銘柄の 騰落率、市場との差、勝ったか。"""
    if not verified:
        return [UNVERIFIED_LABEL] * 3
    if pd.isna(row["change_rate"]):
        return [UNVERIFIABLE_LABEL] * 3
    change, market = float(row["change_rate"]), float(row["market_median"])
    return [pct_signed(change), pct_signed(change - market), "勝ち" if change > market else "負け"]


def section_difference(days: Sequence[DayResult], names: Names) -> list[str]:
    a2_ranks = {d.pred_date: d.a2_ranks for d in days}
    lines = [
        "## 7 A1 と A2 の差の銘柄",
        "",
        "「例外で残った銘柄」は A2 の上位20にあって A1 の上位20にない銘柄。「押し出された銘柄」はその逆"
        "(「A2 での順位」は、A2 の順で全候補に付けた順位)。",
        "",
    ]
    totals: list[list[str]] = []
    for title, a, b in (("A2 の例外で残った銘柄", "A2", "A1"), ("A2 で押し出された銘柄", "A1", "A2")):
        part = gather(days, a, b)
        part["a2_rank"] = [a2_ranks[d][str(c)] for d, c in zip(part["pred_date"], part["code"], strict=True)]
        part = part.sort_values(["pred_date", "a2_rank"])
        cells = swap_cells(verified_only(part))
        totals.append([title, f"{len(part):,}", *cells])
        lines += [f"### {title}", ""]
        if part.empty:
            lines += ["該当なし。", ""]
            continue
        rows = [
            [str(r["pred_date"]), display_code(str(r["code"])), names.stock(str(r["code"])),
             names.sector(r["sector33"]), pct_signed(r[STOCK_COL]), str(r["a2_rank"]),
             *outcome_cells(r, bool(r["verified"]))]
            for r in part.to_dict("records")
        ]  # fmt: skip
        headers = [
            "予測日", "コード", "名称", "業種名", f"銘柄の強さ({DAYS})", "A2 での順位",
            "騰落率", "市場との差", "勝ったか",
        ]  # fmt: skip
        lines += md_table(headers, rows)
    lines += [
        "### 合計",
        "",
        "「のべの件数」は未検証・検証不能を含む。「検証済みの件数」から右は、検証済みの行だけの集計。",
        "",
    ]
    return lines + md_table(["区分", "のべの件数", "検証済みの件数", *SWAP_HEADERS[1:]], totals)


def section_daily_performance(days: Sequence[DayResult]) -> list[str]:
    rows = [
        [d.pred_date.isoformat(), "済" if d.verified else UNVERIFIED_LABEL]
        + [opt_signed(an.perf_stats(d.tops[k]).mean_diff) if d.verified else UNVERIFIED_LABEL for k in KEYS]
        for d in days
    ]
    return [
        "## 8 日ごとの成績(上位20の市場との差の平均)",
        "",
        *md_table(["予測日", "検証済みか", *KEYS], rows),
    ]


def verified_range(days: Sequence[DayResult]) -> str:
    """検証済みの予測日の範囲と日数。"""
    done = [d.pred_date for d in days if d.verified]
    if not done:
        return "検証済みの予測日: なし"
    return f"検証済みの予測日: {min(done)} 〜 {max(done)}({len(done)}日)、未検証 {len(days) - len(done)}日"


def build_report(
    conn: psycopg.Connection[DictRow], date_from: date, date_to: date | None, logger: BatchLogger
) -> list[str] | None:
    """レポートの行を作る。予測がなければ None。"""
    preds = load_predictions(conn, date_from, date_to)
    if preds.empty:
        logger.error("予測がありません")
        return None
    first, last = preds["pred_date"].min(), preds["pred_date"].max()
    logger.info("予測 %s件(%s〜%s)を読みました", f"{len(preds):,}", first, last)
    data = features.build_features(conn, last, first, target_codes(conn))
    master_sector = data["sector33"].astype(float)
    data = with_prediction_sector(data, preds)
    changed = int((~((data["sector33"] == master_sector) | (data["sector33"].isna() & master_sector.isna()))).sum())
    data = data[["code", "trade_date", "sector33"]].join(ev.strength_columns(data)[[SECTOR_COL, STOCK_COL]])
    logger.info("業種の強さ・銘柄の強さを計算しました(%s行)", f"{len(data):,}")

    preds = with_outcome(preds)
    preds = preds.assign(trade_date=pd.to_datetime(preds["pred_date"]).astype("datetime64[ns]"))
    merged = preds.drop(columns="sector33_code").merge(data, on=["code", "trade_date"], how="left", indicator=True)
    missing = merged["_merge"] != "both"
    # 特徴量の表にない銘柄(今の銘柄マスタで対象の市場でない銘柄)は、強さは空(判定しない)で、業種は予測の値を使う
    if missing.any():
        sector_of_pred = sector_number(preds["sector33_code"]).to_numpy()
        merged.loc[missing, "sector33"] = sector_of_pred[missing.to_numpy()]
    merged = merged.drop(columns="_merge")
    days = [simulate_day(d, merged.loc[merged["pred_date"] == d]) for d in sorted(merged["pred_date"].unique())]

    stocks, sectors = load_names(conn)
    names = Names(stocks, sectors)
    bank_sectors = ev.bank_sector_codes(conn)
    bad = [d for d in days if d.mismatch]
    lines = [
        f"# 本番の予測への業種の判定({A1_KEY}・{A2_KEY})の当てはめ",
        "",
        f"- 作成日時: {datetime.now():%Y-%m-%d %H:%M}(tools/simulate_sector_exclusion.py。DB は読み取り専用)",
        f"- 期間: 予測日 {first} 〜 {last}({len(days)}日)、予測日数 {const.MAIN_HORIZON}",
        f"- L と prediction.buy_rank: {'全ての日で一致' if not bad else f'{len(bad)}日で不一致'}",
        f"- {verified_range(days)}",
    ]
    lines += [f"  - {d.pred_date}: 順位が違う銘柄 {d.mismatch}件" for d in bad]
    lines += [
        f"- 上昇確率の足切りを置き換えた日: {sum(d.fallback for d in days)}日(A1・A2 も同じ候補から選ぶ)",
        f"- 予測のうち、強さを計算できず判定していない行(特徴量の表にない銘柄): {int(missing.sum())}件",
        f"- 予測した時点の33業種が、銘柄マスタの今の値と違う行: {changed}件",
        "",
        "## 1 月ごとの業種の割合",
        "",
        "上位20の中の割合を日ごとに数えて、月の中で平均した値。",
        "",
        *md_table(
            ["月", "日数", "銀行業 L", "銀行業 A1", "銀行業 A2", "最多の業種 L", "最多の業種 A1", "最多の業種 A2"],
            monthly_shares(days, bank_sectors),
        ),
    ]
    return (
        lines
        + section_daily(days, data, names, bank_sectors)
        + section_exceptions(days, names, bank_sectors)
        + section_latest(days[-1], names)
        + section_performance(days)
        + section_swapped(days, bank_sectors)
        + section_difference(days, names)
        + section_daily_performance(days)
    )


# ---------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------
def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="本番の予測に業種の判定を当てはめる(読み取り専用)")
    parser.add_argument(
        "--from", dest="date_from", type=date.fromisoformat, default=DEFAULT_FROM, help="最初の予測日(YYYY-MM-DD)"
    )
    parser.add_argument(
        "--to", dest="date_to", type=date.fromisoformat, default=None, help="最後の予測日(省略すると最新)"
    )
    args = parser.parse_args(argv)
    if args.date_to is not None and args.date_from > args.date_to:
        parser.error("--from は --to 以前の日付を指定してください")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logger = get_logger(LABEL, today_jst())
    path: Path = resolve_path(const.LOG_DIR) / f"simulate_sector_{datetime.now().strftime('%Y%m%d_%H%M')}.md"
    logger.info("処理を開始します(予測日: %s 〜 %s)", args.date_from, args.date_to or "最新")
    try:
        with db.connect() as conn:
            # 読み取り専用にする。間違って書き込もうとしても、DB が拒否する
            conn.execute("SET default_transaction_read_only = on")
            lines = build_report(conn, args.date_from, args.date_to, logger)
    except Exception:
        logger.exception("失敗しました")
        return 1
    if lines is None:
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    logger.info("処理を終了します(結果: %s)", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
