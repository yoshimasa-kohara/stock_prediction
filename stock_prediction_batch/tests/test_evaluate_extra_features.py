"""tools/evaluate_extra_features.py(経常利益版の特徴量。改善案 Y2)のテスト。"""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg
import pytest
from psycopg.rows import DictRow

from core import features
from tests.sample_data import SAMPLE_CODES, insert_sample_data
from tools import evaluate_extra_features as ex

END: date = date(2025, 8, 29)
START: date = date(2025, 3, 3)


def _fin(rows: list[tuple[str, str, str, str, float, float]]) -> pd.DataFrame:
    """(開示日, 会計期間の種類, 会計期間の終了日, 事業年度の終了日, 利益, 利益の予想)の財務情報(1銘柄分)。"""
    fin = pd.DataFrame(rows, columns=["disc_date", "cur_per_type", "cur_per_en", "cur_fy_en", "op", "f_op"])
    for col in ("disc_date", "cur_per_en", "cur_fy_en"):
        fin[col] = pd.to_datetime(fin[col]).astype("datetime64[ns]")
    return fin.assign(code="10000", doc_type="1QFinancialStatements", sales=1000.0, equity_ratio=0.5, f_div_ann=np.nan)


def test_経常利益版の計算() -> None:
    fin = _fin(
        [
            ("2024-08-01", "1Q", "2024-06-30", "2025-03-31", 100.0, 500.0),
            ("2025-08-01", "1Q", "2025-06-30", "2026-03-31", 150.0, 600.0),
        ]
    )
    # 開示日の当日はまだ使わない。翌日から使う。index は keys と同じになる
    keys = pd.DataFrame(
        {"code": ["10000", "10000"], "trade_date": pd.to_datetime(["2025-08-01", "2025-08-04"])}, index=[7, 3]
    )
    out = ex.profit_features(keys, fin)
    assert list(out.columns) == ex.ODP_FEATURES and list(out.index) == [7, 3]
    assert out["odp_yoy"].isna().tolist() == [True, False]
    assert out.loc[7, "odp_progress"] == pytest.approx(100 / 500)
    assert out.loc[3, "odp_yoy"] == pytest.approx(0.5)
    assert out.loc[3, "odp_progress"] == pytest.approx(150 / 600)
    # 今期(2026年3月期)の最初の予想なので、修正率は 0
    assert out.loc[3, "odp_forecast_revision"] == 0.0


def test_営業利益を渡すと本番の特徴量と同じになる(conn: psycopg.Connection[DictRow]) -> None:
    insert_sample_data(conn, date(2024, 1, 4), END)
    codes = sorted({c for c, _, _ in SAMPLE_CODES})
    data = features.build_features(conn, END, START, codes)
    fin = features._load_fin(conn, END - timedelta(days=1), codes)
    out = ex.profit_features(data, fin)
    for op_name, odp_name in ex.ODP_REPLACE:
        assert data[op_name].notna().any()
        pd.testing.assert_series_equal(out[odp_name], data[op_name], check_names=False)


def test_経常利益の列から計算し_営業利益がない銘柄も値が出る(conn: psycopg.Connection[DictRow]) -> None:
    insert_sample_data(conn, date(2024, 1, 4), END)
    codes = sorted({c for c, _, _ in SAMPLE_CODES})
    before = features.build_features(conn, END, START, codes)
    # 経常利益は営業利益の2倍にする(前年比・進捗率・修正率は、比なので同じ値になる)。
    # そのうえで、1銘柄は銀行業のように営業利益を空にする
    conn.execute("UPDATE fin_summary SET odp = op * 2, f_odp = f_op * 2")
    bank = codes[0]
    conn.execute("UPDATE fin_summary SET op = NULL, f_op = NULL WHERE code = %s", (bank,))
    data = features.build_features(conn, END, START, codes)
    out = ex.ordinary_profit_features(conn, data, END)
    assert list(out.index) == list(data.index)
    mine = data["code"] == bank
    for op_name, odp_name in ex.ODP_REPLACE:
        assert data.loc[mine, op_name].isna().all()
        assert out.loc[mine, odp_name].notna().any()
        pd.testing.assert_series_equal(out[odp_name], before[op_name], check_names=False)
