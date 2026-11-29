"""GET /api/settings: 画面の設定値。

画面を開いたときに1回だけ読む。画面の設定値(api/web_const.py)と、画面で使うバッチの設定値(const.py)を返す。
"""

from fastapi import APIRouter
from pydantic import BaseModel

import const
from api import web_const
from api.logger import log_api

router = APIRouter()


class WebSettings(BaseModel):
    """画面の設定値(api/web_const.py)。"""

    status_refresh_sec: int
    stock_search_limit: int
    top_candidate_count: int
    results_default_end_offset_days: int
    results_default_span_days: int
    results_max_months: int
    candidates_default_days: int
    candidates_range_max_months: int
    chart_default_period: str
    accuracy_daily_default_months: int
    compare_sector_top_n: int
    runs_default_days: int
    runs_page_size: int
    screen_page_size: int
    watch_stock_memo_max_length: int
    accuracy_periods: list[str]
    accuracy_breakdown_default_period: str
    accuracy_stock_min_count_all: int
    accuracy_stock_min_count_top: int
    accuracy_stock_page_size: int
    accuracy_directions: dict[str, str]
    accuracy_direction_default: str
    ranking_page_size: int
    ranking_regular_days: int
    run_status_labels: dict[str, str]
    batch_type_labels: dict[str, str]


class BatchSettings(BaseModel):
    """画面で使うバッチの設定値(stock_prediction_batch の const.py)。"""

    predict_horizons: list[int]
    main_horizon: int
    buy_candidate_count: int
    buy_candidate_sector_count: int
    sector_cap_per_sector: int
    # 買い候補の並べ方の方式(B: 市場比と業種比の順位を混ぜる、R: 市場比の確率が高い順)と、方式B の市場比の重み。
    # 買い候補の説明に使う(2026-11-27)
    ranking_method: str
    blend_weight_rel: float
    # 業種の除外(評価の改善案 A1-10-4)の日数とボーダー(−0.04 = −4%)。買い候補の見出しの下の説明に使う
    sector_exclude_days: int
    sector_exclude_threshold: float
    bb_days: int
    up_prob_threshold: float
    rel_prob_threshold: float
    high_prob_threshold: float
    calibration_min_count: int
    calibration_warn_gap: float
    process_labels: dict[str, str]


class SettingsResponse(BaseModel):
    """/api/settings の返り値。"""

    web: WebSettings
    batch: BatchSettings


def build_settings() -> SettingsResponse:
    """設定値を集める(テストから直接呼べるように、関数に分けている)。"""
    return SettingsResponse(
        web=WebSettings(
            status_refresh_sec=web_const.STATUS_REFRESH_SEC,
            stock_search_limit=web_const.STOCK_SEARCH_LIMIT,
            top_candidate_count=web_const.TOP_CANDIDATE_COUNT,
            results_default_end_offset_days=web_const.RESULTS_DEFAULT_END_OFFSET_DAYS,
            results_default_span_days=web_const.RESULTS_DEFAULT_SPAN_DAYS,
            results_max_months=web_const.RESULTS_MAX_MONTHS,
            candidates_default_days=web_const.CANDIDATES_DEFAULT_DAYS,
            candidates_range_max_months=web_const.CANDIDATES_RANGE_MAX_MONTHS,
            chart_default_period=web_const.CHART_DEFAULT_PERIOD,
            accuracy_daily_default_months=web_const.ACCURACY_DAILY_DEFAULT_MONTHS,
            compare_sector_top_n=web_const.COMPARE_SECTOR_TOP_N,
            runs_default_days=web_const.RUNS_DEFAULT_DAYS,
            runs_page_size=web_const.RUNS_PAGE_SIZE,
            screen_page_size=web_const.SCREEN_PAGE_SIZE,
            watch_stock_memo_max_length=web_const.WATCH_STOCK_MEMO_MAX_LENGTH,
            accuracy_periods=list(web_const.ACCURACY_RANK_PERIODS),
            accuracy_breakdown_default_period=web_const.ACCURACY_BREAKDOWN_DEFAULT_PERIOD,
            accuracy_stock_min_count_all=web_const.ACCURACY_STOCK_MIN_COUNT_ALL,
            accuracy_stock_min_count_top=web_const.ACCURACY_STOCK_MIN_COUNT_TOP,
            accuracy_stock_page_size=web_const.ACCURACY_STOCK_PAGE_SIZE,
            accuracy_directions=dict(web_const.ACCURACY_DIRECTIONS),
            accuracy_direction_default=web_const.ACCURACY_DIRECTION_DEFAULT,
            ranking_page_size=web_const.RANKING_PAGE_SIZE,
            ranking_regular_days=web_const.RANKING_REGULAR_DAYS,
            run_status_labels=dict(web_const.RUN_STATUS_LABELS),
            batch_type_labels=dict(web_const.BATCH_TYPE_LABELS),
        ),
        batch=BatchSettings(
            predict_horizons=list(const.PREDICT_HORIZONS),
            main_horizon=const.MAIN_HORIZON,
            buy_candidate_count=const.BUY_CANDIDATE_COUNT,
            buy_candidate_sector_count=const.BUY_CANDIDATE_SECTOR_COUNT,
            sector_cap_per_sector=const.SECTOR_CAP_PER_SECTOR,
            ranking_method=const.RANKING_METHOD,
            blend_weight_rel=const.BLEND_WEIGHT_REL,
            sector_exclude_days=const.SECTOR_EXCLUDE_DAYS,
            sector_exclude_threshold=const.SECTOR_EXCLUDE_THRESHOLD,
            bb_days=const.BB_DAYS,
            up_prob_threshold=const.UP_PROB_THRESHOLD,
            rel_prob_threshold=const.REL_PROB_THRESHOLD,
            high_prob_threshold=const.HIGH_PROB_THRESHOLD,
            calibration_min_count=const.CALIBRATION_MIN_COUNT,
            calibration_warn_gap=const.CALIBRATION_WARN_GAP,
            process_labels=dict(const.PROCESS_LABELS),
        ),
    )


@router.get("/api/settings", response_model=SettingsResponse)
@log_api
def get_settings() -> SettingsResponse:
    """画面の設定値を返す。"""
    return build_settings()
