"""評価ツール(tools/evaluate_model.py)だけで使う特徴量の候補。本番のバッチからは呼ばない。

経常利益版の特徴量(改善案 Y2)。特徴量 op_yoy・op_progress・op_forecast_revision と同じ計算を、
営業利益(fin_summary の op、f_op)の代わりに経常利益(odp、f_odp)で行う。銀行業は営業利益がないため。

計算の違いが出ないように、core.features の部品(決算短信の表、訂正の差し替え、予想の表、日付の結合)をそのまま使い、
読み込むときに経常利益の列を、営業利益の列の名前(op、f_op)にして渡す。
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import DictRow, tuple_row

from core import features

# 経常利益版の特徴量の名前。(営業利益の特徴量の名前, 経常利益版の名前)
ODP_REPLACE: tuple[tuple[str, str], ...] = (
    ("op_yoy", "odp_yoy"),
    ("op_progress", "odp_progress"),
    ("op_forecast_revision", "odp_forecast_revision"),
)
ODP_FEATURES: list[str] = [new for _, new in ODP_REPLACE]


def load_fin_ordinary(conn: psycopg.Connection[DictRow], end: date, codes: list[str]) -> pd.DataFrame:
    """開示日が end 以前の財務情報。列 op、f_op には、経常利益(odp)と経常利益の予想(f_odp)を入れる。

    ほかの列と行の並べ方は、本番の特徴量の読み込み(core.features)と同じ。
    """
    columns = ["code", "disc_date", "disc_time", "doc_type", "cur_per_type", "cur_per_en", "cur_fy_en",
               "sales", "op", "equity_ratio", "f_op", "f_div_ann"]  # fmt: skip
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            """
            SELECT code, disc_date, disc_time, doc_type, cur_per_type, cur_per_en, cur_fy_en,
                   sales::float8, odp::float8, equity_ratio::float8, f_odp::float8, f_div_ann::float8
            FROM fin_summary WHERE disc_date <= %s AND code = ANY(%s)
            """,
            (end, codes),
        )
        df = pd.DataFrame(cur.fetchall(), columns=columns)
    for col in ("disc_date", "cur_per_en", "cur_fy_en"):
        df[col] = pd.to_datetime(df[col]).astype("datetime64[ns]")
    # 同じ日の開示は、開示時刻の順に並べる(時刻がない開示は先にする)
    df["_time_key"] = df["disc_time"].map(lambda t: "" if t is None else t.isoformat())
    return df.sort_values(["code", "disc_date", "_time_key"]).reset_index(drop=True)


def _empty_prices() -> pd.DataFrame:
    """空の株価の表。決算短信の表を作る関数は株価も受け取るが、ここで使う列の計算には使わないため。"""
    return pd.DataFrame(
        {
            "code": pd.Series(dtype=object),
            "trade_date": pd.Series(dtype="datetime64[ns]"),
            "adj_close": pd.Series(dtype=float),
        }
    )


def profit_features(keys: pd.DataFrame, fin: pd.DataFrame) -> pd.DataFrame:
    """keys(列 code、trade_date)の行ごとに、fin の列 op、f_op から経常利益版の特徴量を計算する。

    fin の op、f_op に営業利益を入れると、本番の op_yoy、op_progress、op_forecast_revision と同じ値になる。
    本番と同じく、開示日がその日の前日以前の財務情報だけを使う。

    Returns:
        列 ODP_FEATURES の表。行の順番と index は keys と同じ
    """
    rows = keys[["code", "trade_date"]].reset_index(drop=True)
    rows["trade_date"] = rows["trade_date"].astype("datetime64[ns]")
    rows["_fin_key"] = rows["trade_date"] - pd.Timedelta(days=1)
    st, corr = features._statement_tables(fin, _empty_prices())
    rows = features._asof(rows, st.rename(columns={"disc_date": "stmt_disc_date"}), "_fin_key", "stmt_disc_date")
    rows = features._apply_corrections(rows, corr)
    fc = features._forecast_table(fin).rename(columns={"disc_date": "fc_disc_date"})
    rows = features._asof(rows, fc, "_fin_key", "fc_disc_date")

    same_year = rows["fc_cur_fy_en"] == rows["stmt_cur_fy_en"]
    not_fy = rows["stmt_cur_per_type"].astype(str) != "FY"
    progress = features._safe_div(rows["stmt_op"].astype(float), rows["fc_f_op"].astype(float))
    out = pd.DataFrame(
        {
            "odp_yoy": rows["stmt_op_yoy"],
            "odp_progress": progress.where(same_year & not_fy),
            "odp_forecast_revision": rows["fc_revision"],
        }
    )
    out = out.astype(float).replace([np.inf, -np.inf], np.nan)[ODP_FEATURES]
    out.index = keys.index
    return out


def ordinary_profit_features(conn: psycopg.Connection[DictRow], data: pd.DataFrame, base_date: date) -> pd.DataFrame:
    """core.features.build_features の結果 data の行ごとに、経常利益版の特徴量(ODP_FEATURES)を計算する。

    Args:
        conn: DBの接続
        data: build_features の結果(列 code、trade_date)
        base_date: build_features に渡した指定日。開示日がその前日以前の財務情報だけを読む

    Returns:
        列 ODP_FEATURES の表。行の順番と index は data と同じ
    """
    codes = sorted(data["code"].unique().tolist())
    fin = load_fin_ordinary(conn, base_date - timedelta(days=1), codes)
    return profit_features(data, fin)
