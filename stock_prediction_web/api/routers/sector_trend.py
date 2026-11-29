"""業種の騰落の API(業種 × 月の、実際の騰落率と予測の的中率)。

GET /api/sector-trend/changes: 実際の騰落率(業種ごとの中央値、上がった・下がった割合、銘柄数、市場との差)
GET /api/sector-trend/accuracy: 予測の的中率(業種ごとの的中率・件数・銘柄数・予測を見ずに当たる割合・上乗せ。
    予測日数と絞り込み(上昇予測・下降予測)を指定できる)

計算はバッチの core/sector_monthly_core.py(評価・特徴量にも使えるよう、画面に依存しない関数)。
期間は開始月・終了月(YYYY-MM)。省略すると直近 web_const.SECTOR_TREND_DEFAULT_MONTHS か月。
"""

import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

import const
from api import web_const
from api.common import check_horizon, today
from api.deps import Conn
from api.errors import ApiError
from api.logger import log_api
from core import sector_monthly_core as smc

router = APIRouter()

# 月の書式(YYYY-MM)
_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class ChangeCell(BaseModel):
    """実際の騰落率の1セル。diff は市場との差(業種の中央値 − 市場の中央値。市場全体の行は None)。"""

    median: float | None
    up_rate: float | None
    down_rate: float | None
    count: int
    diff: float | None


class MonthHeader(BaseModel):
    """実際の騰落率の列(月)。end_date は月の最終営業日(途中の月は、データがある最後の日)。"""

    month: str
    end_date: date
    partial: bool


class ChangeRow(BaseModel):
    """実際の騰落率の1業種。cells は 月 → セル(銘柄がない月はキーがない)。"""

    sector33_code: str
    sector33: str
    cells: dict[str, ChangeCell]


class ChangesResponse(BaseModel):
    """/api/sector-trend/changes の返り値。months は古い順、sectors は業種コードの順。"""

    from_month: str
    to_month: str
    max_months: int
    min_count: int
    months: list[MonthHeader]
    sectors: list[ChangeRow]
    market: dict[str, ChangeCell]


class HitCell(BaseModel):
    """予測の的中率の1セル。codes は銘柄数(重なりを除く)、base_rate は予測を見ずに当たる割合、
    lift は上乗せ(hit_rate − base_rate)。"""

    hit_rate: float | None
    count: int
    codes: int
    base_rate: float | None
    lift: float | None


class HitRow(BaseModel):
    """予測の的中率の1業種(予測した時点の33業種)。cells は 予測日の月 → セル。"""

    sector33_code: str
    sector33: str
    cells: dict[str, HitCell]


class AccuracyResponse(BaseModel):
    """/api/sector-trend/accuracy の返り値。months は古い順、sectors は業種コードの順。total は全業種の合計。"""

    from_month: str
    to_month: str
    horizon: int
    direction: str
    max_months: int
    min_count: int
    months: list[str]
    sectors: list[HitRow]
    total: dict[str, HitCell]


def resolve_months(from_month: str | None, to_month: str | None) -> tuple[str, str]:
    """期間の開始月・終了月を決める。省略すると、終了月は今月、開始月は終了月を含む直近
    SECTOR_TREND_DEFAULT_MONTHS か月。書式が違う・開始月が終了月より後・上限の月数を超えるなら 400。"""
    for value in (from_month, to_month):
        if value is not None and not _MONTH_RE.match(value):
            raise ApiError(400, f"月は YYYY-MM の形で指定してください({value})")
    end = to_month or smc.month_key(today())
    start = from_month or smc.month_key(smc.add_months(smc.month_start(end), 1 - web_const.SECTOR_TREND_DEFAULT_MONTHS))
    if start > end:
        raise ApiError(400, "開始月が終了月より後になっています")
    if smc.count_months(start, end) > web_const.SECTOR_TREND_MAX_MONTHS:
        raise ApiError(400, f"期間は {web_const.SECTOR_TREND_MAX_MONTHS} か月以内で指定してください")
    return start, end


@router.get("/api/sector-trend/changes", response_model=ChangesResponse)
@log_api
def get_sector_changes(
    conn: Conn,
    from_month: Annotated[str | None, Query(alias="from")] = None,
    to_month: Annotated[str | None, Query(alias="to")] = None,
) -> ChangesResponse:
    """業種 × 月の実際の騰落率(対象の市場の銘柄。業種は今の33業種)と、市場全体。"""
    start, end = resolve_months(from_month, to_month)
    result = smc.load_monthly_changes(conn, start, end)
    names = smc.load_sector_names(conn)
    market = result.market

    def cell(s: smc.ChangeStats, diff: float | None) -> ChangeCell:
        return ChangeCell(median=s.median, up_rate=s.up_rate, down_rate=s.down_rate, count=s.count, diff=diff)

    return ChangesResponse(
        from_month=start,
        to_month=end,
        max_months=web_const.SECTOR_TREND_MAX_MONTHS,
        min_count=web_const.SECTOR_TREND_MIN_COUNT,
        months=[MonthHeader(month=m.month, end_date=m.end_date, partial=m.partial) for m in result.months],
        sectors=[
            ChangeRow(
                sector33_code=code,
                sector33=names.get(code, code),
                cells={month: cell(s, smc.market_diff(result, code, month)) for month, s in cells.items()},
            )
            for code, cells in sorted(result.sectors.items())
        ],
        market={month: cell(s, None) for month, s in market.items()},
    )


@router.get("/api/sector-trend/accuracy", response_model=AccuracyResponse)
@log_api
def get_sector_accuracy(
    conn: Conn,
    from_month: Annotated[str | None, Query(alias="from")] = None,
    to_month: Annotated[str | None, Query(alias="to")] = None,
    horizon: int = const.MAIN_HORIZON,
    direction: str = smc.DIRECTION_UP,
) -> AccuracyResponse:
    """業種 × 予測日の月の、予測の的中率(検証済みの予測。的中の定義は的中率の画面の業種別と同じ)。

    Args:
        horizon: 予測日数
        direction: up(上昇予測。初期値)・down(下降予測)
    """
    start, end = resolve_months(from_month, to_month)
    check_horizon(horizon)
    if direction not in smc.DIRECTIONS:
        raise ApiError(400, "絞り込みが正しくありません")
    result = smc.load_monthly_accuracy(conn, start, end, horizon, direction)
    names = smc.load_sector_names(conn)

    def cell(s: smc.HitStats) -> HitCell:
        return HitCell(hit_rate=s.hit_rate, count=s.count, codes=s.codes, base_rate=s.base_rate, lift=s.lift)

    return AccuracyResponse(
        from_month=start,
        to_month=end,
        horizon=horizon,
        direction=direction,
        max_months=web_const.SECTOR_TREND_MAX_MONTHS,
        min_count=web_const.SECTOR_TREND_MIN_COUNT,
        months=result.months,
        sectors=[
            HitRow(
                sector33_code=code,
                sector33=names.get(code, code),
                cells={m: cell(s) for m, s in cells.items()},
            )
            for code, cells in sorted(result.sectors.items())
        ],
        total={m: cell(s) for m, s in result.total.items()},
    )
