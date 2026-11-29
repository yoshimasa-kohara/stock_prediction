"""業種の強さと、買い候補から外す業種(除外の業種。評価の改善案 A1-10-4)。

  銘柄の強さ(N) = 銘柄の ret_Nd − 同じ予測日の対象の市場の全銘柄の ret_Nd の中央値
  業種の強さ(N) = 同じ予測日・同じ33業種の銘柄の、銘柄の強さ(N)の中央値
  業種の強さが const.SECTOR_EXCLUDE_THRESHOLD 未満の業種を「除外の業種」にする(N = const.SECTOR_EXCLUDE_DAYS)

計算は tools/simulate_sector_exclusion.py(tools.evaluate_model の strength_columns・select_top)と同じ。
予測のバッチ(core/predict_core.py)が計算して sector_strength に登録し、メール(core/notify_core.py)と画面が読む。
sector_strength に行がない予測日は、この機能を入れる前の予測として扱う(除外の業種も備考も出さない)。
予測のバッチ以外からも読むので、lightgbm などの重いライブラリは読み込まない。
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
import psycopg
from psycopg.rows import DictRow

import const

# 業種の強さの表の列
COL_SECTOR: str = "sector33_code"
COL_STRENGTH: str = "strength"
COL_EXCLUDED: str = "is_excluded"
# 備考「業種が弱い(業種の強さ -7.4%)」の先頭(色は青。悪い材料)
NOTE_WEAK_SECTOR_PREFIX: str = "業種が弱い"


def ret_column(days: int | None = None) -> str:
    """業種の強さに使う特徴量の列の名前(例: ret_10d)。days を省略すると const.SECTOR_EXCLUDE_DAYS。"""
    return f"ret_{const.SECTOR_EXCLUDE_DAYS if days is None else days}d"


def compute_sector_strength(
    day: pd.DataFrame,
    days: int | None = None,
    threshold: float | None = None,
) -> pd.DataFrame:
    """1日分の行から、33業種ごとの業種の強さと、除外の業種かを計算する。

    Args:
        day: 1つの予測日の、対象の市場の全銘柄の行(特徴量の表)。列 sector33_code(文字列。ない銘柄は None)と
            ret_{days}d(値がない銘柄は NaN。中央値に入れない)
        days: 業種の強さの日数(N)。省略すると const.SECTOR_EXCLUDE_DAYS
        threshold: このボーダー未満の業種を除外の業種にする。省略すると const.SECTOR_EXCLUDE_THRESHOLD

    Returns:
        列 sector33_code、strength(計算できない業種は NaN)、is_excluded。33業種コードの順。
        33業種がない銘柄の行は、業種の行を作らない(市場の中央値には入れる)
    """
    ret = day[ret_column(days)].astype(float)
    rel = ret - ret.median()
    sector = day[COL_SECTOR]
    strength = rel.groupby(sector.where(sector.notna())).median()
    out = pd.DataFrame({COL_SECTOR: strength.index.astype(str), COL_STRENGTH: strength.to_numpy(dtype=float)})
    # 業種の強さが空(NaN)の業種は、比べると False になるので除外しない
    border = const.SECTOR_EXCLUDE_THRESHOLD if threshold is None else threshold
    out[COL_EXCLUDED] = out[COL_STRENGTH] < border
    return out.sort_values(COL_SECTOR).reset_index(drop=True)


def excluded_codes(strength: pd.DataFrame) -> set[str]:
    """compute_sector_strength の結果から、除外の業種の33業種コード。"""
    return set(strength.loc[strength[COL_EXCLUDED], COL_SECTOR].astype(str))


def strength_rows(pred_date: date, strength: pd.DataFrame) -> list[tuple[Any, ...]]:
    """sector_strength に登録する行(pred_date, sector33_code, strength, is_excluded)。"""
    return [
        (pred_date, str(code), None if pd.isna(value) else round(float(value), 6), bool(excluded))
        for code, value, excluded in strength[[COL_SECTOR, COL_STRENGTH, COL_EXCLUDED]].itertuples(index=False)
    ]


def save_sector_strength(cur: psycopg.Cursor[DictRow], pred_date: date, strength: pd.DataFrame) -> None:
    """指定日の業種の強さを消して作り直す(呼び出し側のトランザクションの中で行う)。"""
    cur.execute("DELETE FROM sector_strength WHERE pred_date = %s", (pred_date,))
    rows = strength_rows(pred_date, strength)
    if rows:
        cur.executemany(
            "INSERT INTO sector_strength (pred_date, sector33_code, strength, is_excluded) VALUES (%s, %s, %s, %s)",
            rows,
        )


# =====================================================================
# メール・画面
# =====================================================================


@dataclass(frozen=True)
class ExcludedSector:
    """除外の業種の1業種。"""

    code: str  # 33業種コード
    name: str  # 33業種名
    strength: float  # 業種の強さ(−0.074 = −7.4%)


def load_excluded_sectors(conn: psycopg.Connection[DictRow], pred_date: date) -> list[ExcludedSector] | None:
    """その予測日の除外の業種(業種の強さの低い順)。除外がない日は空のリスト、sector_strength に行がない日は None。"""
    rows = conn.execute(
        """
        SELECT s.sector33_code, s.strength, s.is_excluded, n.sector33_name
        FROM sector_strength s
        LEFT JOIN (
            SELECT sector33_code, min(sector33_name) AS sector33_name FROM stock_master GROUP BY sector33_code
        ) n ON n.sector33_code = s.sector33_code
        WHERE s.pred_date = %s
        ORDER BY s.strength, s.sector33_code
        """,
        (pred_date,),
    ).fetchall()
    if not rows:
        return None
    return [
        ExcludedSector(str(r["sector33_code"]), str(r["sector33_name"] or r["sector33_code"]), float(r["strength"]))
        for r in rows
        if r["is_excluded"] and r["strength"] is not None
    ]


def fmt_strength(value: float) -> str:
    """業種の強さを、% の小数1桁にする(マイナスは「-」を付ける。例: -7.4%)。"""
    return f"{value * 100:.1f}%"


def excluded_line(sectors: Sequence[ExcludedSector]) -> str:
    """1行目: 本日除外の業種(例: 本日除外の業種: 非鉄金属 -11.6%、銀行業 -7.4%)。除外がない日は「なし」。"""
    items = "、".join(f"{s.name} {fmt_strength(s.strength)}" for s in sectors)
    return f"本日除外の業種: {items or 'なし'}"


def exclusion_note() -> str:
    """2行目: 業種の強さの説明と、除外の条件(日数とボーダーは const.py から作る)。"""
    return (
        f"※業種の強さ = 業種の銘柄の直近{const.SECTOR_EXCLUDE_DAYS}営業日の騰落率(市場比)の中央値。"
        f"{fmt_strength(const.SECTOR_EXCLUDE_THRESHOLD)} 未満の業種の銘柄は、買い候補・業種分散に出しません"
    )


def weak_sector_note(strength: float) -> str:
    """除外の業種の銘柄の備考(例: 業種が弱い(業種の強さ -7.4%))。"""
    return f"{NOTE_WEAK_SECTOR_PREFIX}(業種の強さ {fmt_strength(strength)})"


def is_weak_sector_note(note: str) -> bool:
    return note.startswith(NOTE_WEAK_SECTOR_PREFIX)


def weak_sector_notes_on(
    conn: psycopg.Connection[DictRow], pred_date: date, codes: Collection[str]
) -> dict[str, list[str]]:
    """その予測日に除外の業種に入っている銘柄の備考。除外の業種でない銘柄・行がない日は含まない。

    銘柄の業種は、その予測日の予測がある銘柄は予測した時点の33業種(prediction.sector33_code)、
    予測がない銘柄は銘柄マスタの今の値。
    """
    if not codes:
        return {}
    rows = conn.execute(
        """
        SELECT c.code, s.strength
        FROM unnest(%s::varchar[]) AS c(code)
        LEFT JOIN prediction p ON p.code = c.code AND p.pred_date = %s AND p.horizon = %s
        LEFT JOIN stock_master m ON m.code = c.code
        JOIN sector_strength s
          ON s.pred_date = %s AND s.is_excluded
         AND s.sector33_code = CASE WHEN p.code IS NOT NULL THEN p.sector33_code ELSE m.sector33_code END
        """,
        (sorted(set(codes)), pred_date, const.MAIN_HORIZON, pred_date),
    ).fetchall()
    return {str(r["code"]): [weak_sector_note(float(r["strength"]))] for r in rows if r["strength"] is not None}
