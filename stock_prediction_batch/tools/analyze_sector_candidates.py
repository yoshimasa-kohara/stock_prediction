"""特定の33業種(既定: 銀行業)が買い候補に多く出る理由を調べる評価用のツール。

本番のバッチからは呼ばない。DB は読み取り専用(接続後に read only にする)で使い、
モデルのファイルは読むだけで、書き換えない。

調べること:
  1. 業種の偏り(月ごと): 買い候補・買い候補(業種分散)で、指定した業種が占める件数と割合、偏り(割合 ÷ 全銘柄の割合)
  2. 指定した業種の買い候補の成績(検証済みの行だけ): 買い候補全体・指定した業種以外と並べて比べる
  3. 順位を押し上げた特徴量: 市場比のモデルの SHAP 値(LightGBM の predict(..., pred_contrib=True))で、
     指定した業種の買い候補の平均寄与が、それ以外の買い候補より大きい特徴量の上位

読むテーブル: stock_master、prediction、model、(特徴量の計算のために)daily_price などの収集のテーブル。

実行(stock_prediction_batch のフォルダで):
  python -m tools.analyze_sector_candidates
  python -m tools.analyze_sector_candidates --sector 銀行業 --months 6 --horizon 20
結果は logs/analyze_sector_YYYYMMDD_HHMM.md。
"""

# ruff: noqa: E501
import argparse
import calendar
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import DictRow

import const
from common import db
from common.args import today_jst
from common.env import resolve_path
from common.logger import BatchLogger, get_logger
from core import features
from core.features import COL_CLOSE
from core.train_core import load_booster
from tools.verify_full_run import md_table, num, pct1, pct2_diff

LABEL: str = "業種の買い候補の分析"

# 引数の既定値
DEFAULT_SECTOR: str = "銀行業"
DEFAULT_MONTHS: int = 6
DEFAULT_HORIZON: int = const.MAIN_HORIZON
# 順位を押し上げた特徴量: 調べる営業日の数、表に出す特徴量の数
SHAP_DAYS: int = 5
SHAP_TOP_FEATURES: int = 15
# 買い候補の種類(prediction のカラム名と、表の見出し)
RANK_KINDS: list[tuple[str, str]] = [("buy_rank", "買い候補"), ("buy_rank_sector", "買い候補(業種分散)")]
# 全期間の行の見出し
TOTAL_LABEL: str = "全期間"

# prediction から読むカラム
PREDICTION_COLUMNS: list[str] = [
    "code", "pred_date", "target_date", "sector33_code", "buy_rank", "buy_rank_sector",
    "change_rate", "verify_status", "model_version",
]  # fmt: skip


# ---------------------------------------------------------------------
# 読み込み
# ---------------------------------------------------------------------
def months_ago(d: date, months: int) -> date:
    """d の months か月前の日付(同じ日がない月は、その月の末日)。"""
    index = d.year * 12 + (d.month - 1) - months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def sector_codes_of(conn: psycopg.Connection[DictRow], sector_name: str) -> list[str]:
    """業種の名前から、銘柄マスタの33業種コードを引く。"""
    rows = conn.execute(
        "SELECT DISTINCT sector33_code FROM stock_master WHERE sector33_name = %s AND sector33_code IS NOT NULL",
        (sector_name,),
    ).fetchall()
    return sorted(str(r["sector33_code"]) for r in rows)


def load_predictions(conn: psycopg.Connection[DictRow], horizon: int, months: int) -> pd.DataFrame:
    """予測日数が horizon の予測を、最後の予測日から months か月さかのぼった期間で読む。"""
    last = conn.execute("SELECT max(pred_date) AS d FROM prediction WHERE horizon = %s", (horizon,)).fetchone()
    if last is None or last["d"] is None:
        return pd.DataFrame(columns=PREDICTION_COLUMNS)
    start = months_ago(last["d"], months)
    rows = conn.execute(
        f"SELECT {', '.join(PREDICTION_COLUMNS)} FROM prediction"  # noqa: S608 (カラム名は定数)
        " WHERE horizon = %s AND pred_date > %s AND pred_date <= %s",
        (horizon, start, last["d"]),
    ).fetchall()
    df = pd.DataFrame(rows, columns=PREDICTION_COLUMNS)
    df["change_rate"] = pd.to_numeric(df["change_rate"], errors="coerce").astype(float)
    return df


# ---------------------------------------------------------------------
# 集計(DB を読まない部分)
# ---------------------------------------------------------------------
def prepare(df: pd.DataFrame, sector_codes: list[str]) -> pd.DataFrame:
    """月(month)、指定した業種か(is_sector)、市場の中央値(market_median)の列を足す。

    市場の中央値は、同じ target_date の全銘柄の change_rate の中央値(df は予測日数が1つだけ)。
    """
    out = df.copy()
    out["month"] = pd.to_datetime(out["pred_date"]).dt.strftime("%Y-%m")
    out["is_sector"] = out["sector33_code"].isin(sector_codes)
    out["market_median"] = out.groupby("target_date")["change_rate"].transform("median")
    return out


def _opt(v: Any) -> float | None:
    """NaN や None は None、それ以外は float にする。"""
    return None if v is None or pd.isna(v) else float(v)


def _share(n: int, total: int) -> float | None:
    return None if total == 0 else n / total


def sector_bias(df: pd.DataFrame, rank_col: str) -> pd.DataFrame:
    """月ごと(と全期間)に、買い候補の中で指定した業種が占める件数と割合を出す。

    列: label、all_n、all_sector_n、all_share、cand_n、cand_sector_n、cand_share、bias(偏り)。
    偏り = 買い候補の割合 ÷ 全銘柄の割合。
    """
    records: list[dict[str, object]] = []
    groups: list[tuple[str, pd.DataFrame]] = [(str(m), g) for m, g in df.groupby("month", sort=True)]
    groups.append((TOTAL_LABEL, df))
    for label, g in groups:
        cand = g.loc[g[rank_col].notna()]
        all_n, all_s = len(g), int(g["is_sector"].sum())
        cand_n, cand_s = len(cand), int(cand["is_sector"].sum())
        all_share, cand_share = _share(all_s, all_n), _share(cand_s, cand_n)
        bias = None if all_share is None or cand_share is None or all_share == 0 else cand_share / all_share
        records.append(
            {"label": label, "all_n": all_n, "all_sector_n": all_s, "all_share": all_share,
             "cand_n": cand_n, "cand_sector_n": cand_s, "cand_share": cand_share, "bias": bias}
        )  # fmt: skip
    return pd.DataFrame(records)


@dataclass(frozen=True)
class PerfStats:
    """成績の指標。"""

    n: int
    up_rate: float | None  # 上がった割合(change_rate > 0)
    mean_change: float | None  # 平均騰落率
    beat_rate: float | None  # 市場に勝った割合(change_rate > market_median)
    mean_diff: float | None  # 市場との差(change_rate - market_median)の平均


def perf_stats(rows: pd.DataFrame) -> PerfStats:
    """検証済みの行(列 change_rate、market_median)から成績の指標を出す。"""
    valid = rows.loc[rows["change_rate"].notna()]
    n = len(valid)
    if n == 0:
        return PerfStats(0, None, None, None, None)
    change = valid["change_rate"]
    market = valid["market_median"]
    has_market = market.notna()
    diff = (change - market)[has_market]
    return PerfStats(
        n=n,
        up_rate=float((change > 0).mean()),
        mean_change=float(change.mean()),
        beat_rate=float((change[has_market] > market[has_market]).mean()) if has_market.any() else None,
        mean_diff=float(diff.mean()) if has_market.any() else None,
    )


def verified_candidates(df: pd.DataFrame, rank_col: str) -> pd.DataFrame:
    """買い候補のうち、検証済み(答え合わせが済んでいる)の行。"""
    mask = df[rank_col].notna() & (df["verify_status"] == const.VERIFY_STATUS_VERIFIED) & df["change_rate"].notna()
    return df.loc[mask]


def performance_table(df: pd.DataFrame, rank_col: str, sector_name: str) -> list[list[str]]:
    """月ごと(と全期間)に、指定した業種・買い候補全体・指定した業種以外の成績を並べた表の行を返す。"""
    cand = verified_candidates(df, rank_col)
    out: list[list[str]] = []
    parts: list[tuple[str, pd.DataFrame]] = [(str(m), g) for m, g in cand.groupby("month", sort=True)]
    parts.append((TOTAL_LABEL, cand))
    for label, g in parts:
        for name, sub in (
            (sector_name, g[g["is_sector"]]),
            ("買い候補全体", g),
            (f"{sector_name}以外", g[~g["is_sector"]]),
        ):
            s = perf_stats(sub)
            out.append([label, name, f"{s.n:,}", pct1(s.up_rate), pct2_diff(s.mean_change), pct1(s.beat_rate), pct2_diff(s.mean_diff)])  # fmt: skip
    return out


def contribution_table(
    sector_contrib: pd.DataFrame, other_contrib: pd.DataFrame, sector_values: pd.DataFrame, top: int
) -> pd.DataFrame:
    """指定した業種の方で寄与が大きい特徴量の上位を返す。

    sector_contrib、other_contrib は行ごとの寄与(列は特徴量)、sector_values は指定した業種の特徴量の値(同じ列)。
    列: feature、sector_mean(指定した業種の平均寄与)、other_mean(それ以外)、diff(差)、value_mean(特徴量の平均値)
    """
    sector_mean = sector_contrib.mean()
    other_mean = other_contrib.mean() if len(other_contrib) else pd.Series(0.0, index=sector_mean.index)
    table = pd.DataFrame(
        {
            "feature": sector_mean.index,
            "sector_mean": sector_mean.to_numpy(),
            "other_mean": other_mean.reindex(sector_mean.index).to_numpy(),
            "value_mean": sector_values.mean().reindex(sector_mean.index).to_numpy(),
        }
    )
    table["diff"] = table["sector_mean"] - table["other_mean"]
    return table.sort_values(["diff", "feature"], ascending=[False, True]).head(top).reset_index(drop=True)


# ---------------------------------------------------------------------
# SHAP 値(寄与)
# ---------------------------------------------------------------------
def load_rel_model(
    conn: psycopg.Connection[DictRow], version: str, horizon: int
) -> tuple[lgb.Booster, list[str]] | None:
    """市場比のモデルを、予測と同じ読み込み方(model テーブルの file_path → load_booster)で読む。ファイルがなければ None。"""
    row = conn.execute(
        "SELECT feature_names, file_path FROM model WHERE model_version = %s AND horizon = %s AND model_type = %s",
        (version, horizon, const.MODEL_TYPE_REL_PROB),
    ).fetchone()
    if row is None:
        return None
    path = resolve_path(const.MODEL_DIR) / str(row["file_path"])
    if not path.is_file():
        return None
    return load_booster(path), list(row["feature_names"])


@dataclass
class ContribResult:
    """寄与の集計材料。"""

    sector_contrib: pd.DataFrame
    other_contrib: pd.DataFrame
    sector_values: pd.DataFrame
    used_dates: list[date]
    notes: list[str]


def latest_sector_dates(df: pd.DataFrame, days: int) -> list[date]:
    """指定した業種の買い候補(buy_rank)が出た予測日のうち、最新の days 日(新しい順)。"""
    hit = df.loc[df["is_sector"] & df["buy_rank"].notna(), "pred_date"]
    return sorted(set(hit), reverse=True)[:days]


def collect_contrib(
    conn: psycopg.Connection[DictRow], df: pd.DataFrame, dates: list[date], horizon: int, logger: BatchLogger
) -> ContribResult:
    """予測日ごとに、その日に使ったモデルで買い候補の SHAP 値を出して集める。"""
    sector_parts: list[pd.DataFrame] = []
    other_parts: list[pd.DataFrame] = []
    value_parts: list[pd.DataFrame] = []
    used: list[date] = []
    notes: list[str] = []
    for d in dates:
        day = df.loc[(df["pred_date"] == d) & df["buy_rank"].notna()]
        version = str(day["model_version"].iloc[0])
        loaded = load_rel_model(conn, version, horizon)
        if loaded is None:
            notes.append(f"{d}: モデルのファイルが残っていない版({version})のため、とばしました")
            logger.warning("%s: モデルのファイルがありません(版 %s)。とばします", d, version)
            continue
        booster, names = loaded
        codes = sorted(str(c) for c in day["code"])
        feats = features.build_features(conn, d, d, codes)
        feats = feats.loc[feats[COL_CLOSE].notna()].reset_index(drop=True)
        if feats.empty:
            notes.append(f"{d}: 特徴量を作れなかったため、とばしました")
            continue
        x = feats[names]
        # 最後の列は基準値(全体の平均的な出力)なので除く
        contrib = pd.DataFrame(np.asarray(booster.predict(x, pred_contrib=True))[:, :-1], columns=names)
        is_sector = feats["code"].map(day.set_index("code")["is_sector"]).astype(bool).to_numpy()
        sector_parts.append(contrib[is_sector])
        other_parts.append(contrib[~is_sector])
        value_parts.append(x[is_sector].reset_index(drop=True))
        used.append(d)
        logger.info("%s: 寄与を計算しました(版 %s、%d銘柄)", d, version, len(feats))
    empty = pd.DataFrame()
    return ContribResult(
        sector_contrib=pd.concat(sector_parts, ignore_index=True) if sector_parts else empty,
        other_contrib=pd.concat(other_parts, ignore_index=True) if other_parts else empty,
        sector_values=pd.concat(value_parts, ignore_index=True) if value_parts else empty,
        used_dates=used,
        notes=notes,
    )


# ---------------------------------------------------------------------
# 出力
# ---------------------------------------------------------------------
def section_bias(df: pd.DataFrame, sector_name: str) -> list[str]:
    lines = ["## 1 業種の偏り(月ごと)", ""]
    lines += [
        f"偏り = 買い候補での{sector_name}の割合 ÷ 全銘柄での{sector_name}の割合(1より大きいほど多く出ている)。",
        "",
    ]
    for rank_col, title in RANK_KINDS:
        t = sector_bias(df, rank_col)
        rows = [
            [str(r["label"]), f"{r['cand_sector_n']:,} / {r['cand_n']:,}", pct1(_opt(r["cand_share"])),
             f"{r['all_sector_n']:,} / {r['all_n']:,}", pct1(_opt(r["all_share"])),
             "-" if _opt(r["bias"]) is None else f"{r['bias']:.2f}"]
            for r in t.to_dict("records")
        ]  # fmt: skip
        lines += [f"### {title}", ""]
        lines += md_table(
            ["月", f"{sector_name}の件数 / 候補の件数", "割合", "全銘柄での件数 / 全件数", "全銘柄での割合", "偏り"],
            rows,
        )
    return lines


def section_performance(df: pd.DataFrame, sector_name: str) -> list[str]:
    lines = ["## 2 指定した業種の買い候補の成績(検証済みの行だけ)", ""]
    lines += [
        "市場 = 同じ target_date・予測日数の全銘柄の change_rate の中央値。「勝った」は change_rate が市場より大きいこと。",
        "",
    ]
    for rank_col, title in RANK_KINDS:
        lines += [f"### {title}", ""]
        lines += md_table(
            ["月", "区分", "件数", "上がった割合", "平均騰落率", "市場に勝った割合", "市場との差の平均"],
            performance_table(df, rank_col, sector_name),
        )
    return lines


def section_contrib(result: ContribResult, sector_name: str, horizon: int) -> list[str]:
    lines = ["## 3 順位を押し上げた特徴量", ""]
    lines += [
        f"{sector_name}の買い候補(buy_rank)が出た最新の{SHAP_DAYS}営業日について、市場比のモデル({horizon}営業日後)の"
        "寄与(SHAP 値。モデルの出力の対数オッズへの足し分)を出した。",
        "差 = 指定した業種の平均寄与 − 買い候補のうち指定した業種以外の平均寄与(大きいほど、その特徴量が指定した業種の順位を押し上げている)。",
        "",
    ]
    lines += [f"- 使った予測日: {', '.join(d.isoformat() for d in result.used_dates) or 'なし'}"]
    lines += [f"- {n}" for n in result.notes]
    lines += [""]
    if result.sector_contrib.empty:
        lines += ["寄与を出せた日がないため、表は出しません。", ""]
        return lines
    t = contribution_table(result.sector_contrib, result.other_contrib, result.sector_values, SHAP_TOP_FEATURES)
    lines += [
        f"- 平均に使った件数: {sector_name} {len(result.sector_contrib):,}件、それ以外 {len(result.other_contrib):,}件",
        "",
    ]
    rows = [
        [str(r["feature"]), f"{r['sector_mean']:+.4f}", f"{r['other_mean']:+.4f}", f"{r['diff']:+.4f}",
         num(_opt(r["value_mean"]), 4)]
        for r in t.to_dict("records")
    ]  # fmt: skip
    lines += md_table(
        ["特徴量", f"{sector_name}の平均寄与", "以外の平均寄与", "差", f"{sector_name}の特徴量の平均値"], rows
    )
    return lines


# ---------------------------------------------------------------------
# 実行
# ---------------------------------------------------------------------
def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="特定の33業種の買い候補の分析(読み取り専用)")
    parser.add_argument("--sector", default=DEFAULT_SECTOR, help="33業種の名前(既定: 銀行業)")
    parser.add_argument("--months", type=int, default=DEFAULT_MONTHS, help="さかのぼる月数(既定: 6)")
    parser.add_argument("--horizon", type=int, default=DEFAULT_HORIZON, help="予測日数(既定: const.MAIN_HORIZON)")
    return parser.parse_args(argv)


def build_report(conn: psycopg.Connection[DictRow], args: argparse.Namespace, logger: BatchLogger) -> list[str] | None:
    """レポートの行を作る。業種コードか予測が見つからなければ None。"""
    codes = sector_codes_of(conn, args.sector)
    if not codes:
        logger.error("業種が見つかりません: %s", args.sector)
        return None
    raw = load_predictions(conn, args.horizon, args.months)
    if raw.empty:
        logger.error("予測がありません(予測日数 %d)", args.horizon)
        return None
    df = prepare(raw, codes)
    logger.info("予測 %s件(%s〜%s)を読みました", f"{len(df):,}", df["pred_date"].min(), df["pred_date"].max())
    head = [
        f"# 業種の買い候補の分析: {args.sector}",
        "",
        f"- 作成日時: {datetime.now().strftime('%Y-%m-%d %H:%M')}(tools/analyze_sector_candidates.py。DB は読み取り専用)",
        f"- 業種コード: {', '.join(codes)}",
        f"- 期間: 予測日 {df['pred_date'].min()} 〜 {df['pred_date'].max()}({args.months}か月)、予測日数 {args.horizon}",
        "",
    ]
    contrib = collect_contrib(conn, df, latest_sector_dates(df, SHAP_DAYS), args.horizon, logger)
    return (
        head
        + section_bias(df, args.sector)
        + section_performance(df, args.sector)
        + section_contrib(contrib, args.sector, args.horizon)
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logger = get_logger(LABEL, today_jst())
    path: Path = resolve_path(const.LOG_DIR) / f"analyze_sector_{datetime.now().strftime('%Y%m%d_%H%M')}.md"
    logger.info("処理を開始します(業種: %s、%dか月、予測日数 %d)", args.sector, args.months, args.horizon)
    try:
        with db.connect() as conn:
            # 読み取り専用にする。間違って書き込もうとしても、DB が拒否する
            conn.execute("SET default_transaction_read_only = on")
            lines = build_report(conn, args, logger)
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
