"""毎日の通知メールの見本(メール見本_毎日の通知.html)を、架空の値で作る道具。

本番のバッチからは呼ばない。DB は使わず、メールも送らない。
本物のメールを作る関数(core.notify_core.build_html)に架空の値を渡して、HTML の全体を作る。
備考・保有銘柄の判定・平均買値の文言と値も、できるだけ本物の関数で作る(見本が古くならないように)。
値・銘柄名・銘柄コードは全て架空のもの(銘柄名は「サンプル○○」、銘柄コードは 11110 から)。

見本にメールの全てのブロックが出るように、条件があるときだけ出るもの(補完分の注記、上昇確率の条件を置き換えた日の注記、
上昇確率のずれの注意)も出す。実際のメールでは、条件に当てはまる日だけ出る。
「買い候補はありません」「保有銘柄はありません」「検証結果はまだありません」は、表がある見本と同時には出せないので出さない。

実行(stock_prediction_batch のフォルダで):
  python -m tools.make_mail_sample
結果は const.py の CANDIDATES_HTML_DIR の
メール見本_毎日の通知.html(--out で変えられる)。画像(同じ名前の .svg)は作らない。
"""

import argparse
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import const
from common.args import today_jst
from common.env import resolve_path
from common.logger import get_logger
from core import trendline
from core.market_state_core import STATE_WEAK, IndexTrend, MarketState, compute_index_trend
from core.notify_core import (
    NOTE_LOW_LIQUIDITY,
    NOTE_LOWER_LIMIT,
    NOTE_UPPER_LIMIT,
    Candidate,
    Holding,
    HoldingLot,
    HorizonValues,
    NotifyData,
    average_buy_price,
    build_html,
    cross_notes,
    hits_stop_loss,
    judge_holding,
    mail_subject,
    stale_close_note,
    stop_loss_note,
    valuation_notes,
)
from core.sector_strength import ExcludedSector, weak_sector_note

LABEL: str = "メールの見本"
OUTPUT_NAME: str = "メール見本_毎日の通知.html"

# 見本の対象日と、予測に使ったモデル、予測した銘柄数(全て架空)
TARGET_DATE: date = date(2026, 7, 8)
STALE_CLOSE_DATE: date = date(2026, 7, 6)
MODEL_VERSION: str = "20260704"
CODE_COUNT: int = 3790

# 見本は「補完した日の分」にする(補完分の注記と件名の【補完分】も見せるため)
IS_BACKFILL: bool = True

PRIME: str = "プライム"
STANDARD: str = "スタンダード"
GROWTH: str = "グロース"

# 除外の業種(架空の値。この業種の銘柄は買い候補に入れない)
EXCLUDED_SECTORS: list[ExcludedSector] = [
    ExcludedSector("3500", "非鉄金属", -0.116),
    ExcludedSector("7050", "銀行業", -0.074),
]

# 買い候補の元の並び(順位の順): (銘柄名の「サンプル」の後ろ, 市場, 業種, 予測日の株価)
# 上から BUY_CANDIDATE_COUNT 銘柄を買い候補にし、同じ業種を SECTOR_CAP_PER_SECTOR 銘柄までにして
# 上から BUY_CANDIDATE_SECTOR_COUNT 銘柄を買い候補(業種分散)にする
_ORDERED: list[tuple[str, str, str, int]] = [
    ("電力", PRIME, "電気・ガス業", 1842),
    ("通信", PRIME, "情報・通信業", 3215),
    ("建設", PRIME, "建設業", 2480),
    ("ソフト", PRIME, "情報・通信業", 1568),
    ("食品", PRIME, "食料品", 4120),
    ("システムズ", PRIME, "情報・通信業", 2744),
    ("鉄道", PRIME, "陸運業", 2956),
    ("ネット", GROWTH, "情報・通信業", 812),
    ("工務店", STANDARD, "建設業", 1034),
    ("製薬", PRIME, "医薬品", 5380),
    ("ゲームス", GROWTH, "情報・通信業", 1127),
    ("センサー", GROWTH, "電気機器", 650),
    ("商事", PRIME, "卸売業", 3642),
    ("ドラッグ", PRIME, "小売業", 6210),
    ("ガス", PRIME, "電気・ガス業", 2214),
    ("化学", PRIME, "化学", 1976),
    ("クラウド", GROWTH, "情報・通信業", 1453),
    ("住宅", PRIME, "建設業", 1688),
    ("人材", PRIME, "サービス業", 2390),
    ("倉庫", STANDARD, "倉庫・運輸関連業", 1765),
    ("製菓", PRIME, "食料品", 3055),
    ("運輸", PRIME, "陸運業", 2108),
    ("住建", STANDARD, "建設業", 934),
    ("光学", PRIME, "精密機器", 4875),
    ("不動産", PRIME, "不動産業", 1522),
    ("保険", PRIME, "保険業", 3308),
    ("機械", PRIME, "機械", 4460),
    ("半導体", PRIME, "電気機器", 8730),
    ("リース", PRIME, "その他金融業", 1186),
    ("塗料", STANDARD, "化学", 1342),
    ("物産", PRIME, "卸売業", 2687),
    ("ストア", PRIME, "小売業", 2975),
    ("計器", STANDARD, "精密機器", 3120),
    ("乳業", STANDARD, "食料品", 2248),
    ("サービス", PRIME, "サービス業", 1894),
]

# 買い候補の予測株価の見込みに足す値(買い候補の条件は「見込みがプラス」なので、全ての銘柄がプラスになる大きさ)
CANDIDATE_EDGE: float = 0.022

# 買い候補の備考を出す銘柄(銘柄名の「サンプル」の後ろ → 備考)。備考の順は、本物の通知と同じ
# (ストップ高・安 → 流動性注意 → クロス → トレンドライン → 割安さ・稼ぐ力)


def _trend_note(base: str, touches: int, suffix: str, days_ago: int) -> str:
    """トレンドラインの抜けの備考(文言の部品は core/trendline.py の break_note と同じ)。"""
    parts = [suffix.strip("()"), trendline.days_ago_text(days_ago)] if suffix else [trendline.days_ago_text(days_ago)]
    return base.format(n=touches) + "(" + "・".join(parts) + ")"


def candidate_notes() -> dict[str, list[str]]:
    """買い候補の備考(全ての種類が出るようにする)。"""
    return {
        "電力": valuation_notes(0.46, 8.2, 224.0, 0.091, 12.4),
        "建設": cross_notes(1.0, None),
        "ソフト": [_trend_note(trendline.NOTE_RESIST_BREAK, 3, trendline.SUFFIX_FROM_DOWN, 2)],
        "工務店": [NOTE_LOW_LIQUIDITY, *cross_notes(None, 3.0)],
        "センサー": [NOTE_UPPER_LIMIT, *cross_notes(1.0, None)],
        "化学": cross_notes(-2.0, None),
        "クラウド": valuation_notes(3.8, None, -12.5, -0.04, 28.0),
        "倉庫": [NOTE_LOW_LIQUIDITY],
        "運輸": [_trend_note(trendline.NOTE_SUPPORT_BREAK, 4, trendline.SUFFIX_FROM_UP, 0)],
        "半導体": [NOTE_LOWER_LIMIT, *cross_notes(None, -4.0)],
    }


def _decimal(value: float, places: str) -> Decimal:
    return Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _horizons(base: int, rel_main: float, up_main: float, edge: float = 0.0) -> dict[int, HorizonValues]:
    """主となる日数の市場比の確率と上昇確率から、全ての予測日数の(市場比, 上昇確率, 予測株価)を作る。

    edge は、予測株価の見込みに足す値(買い候補は、上昇確率が低くても見込みがプラスになるようにする)。
    """
    shifts: dict[int, tuple[float, float, float]] = {
        # 予測日数 → (市場比のずれ, 上昇確率のずれ, 予測株価の見込みの倍率)
        5: (-0.04, -0.03, 0.35),
        10: (-0.02, -0.01, 0.60),
        20: (0.0, 0.0, 1.0),
        60: (0.01, 0.02, 1.9),
    }
    result: dict[int, HorizonValues] = {}
    for h in const.PREDICT_HORIZONS:
        rel_shift, up_shift, scale = shifts[h]
        rel = rel_main + rel_shift
        up = up_main + up_shift
        expected = ((up_main - 0.5) * 0.18 + edge) * scale
        result[h] = (_decimal(rel, "0.0001"), _decimal(up, "0.0001"), _decimal(base * (1 + expected), "0.0001"))
    return result


def _code(index: int) -> str:
    return str(11110 + index * 10)


def ordered_candidates() -> list[Candidate]:
    """順位の順に並べた、買い候補の元の一覧(順位はまだ付けない)。

    上昇確率は下の順位ほど低くし、17番目より下は 50% 未満にする(上昇確率の条件を置き換えた日の見本)。
    """
    notes = candidate_notes()
    result: list[Candidate] = []
    for i, (name, market, sector, base) in enumerate(_ORDERED):
        # 市場比の確率は大きい順を基本にし、業種比の確率も混ぜて並べる方式B らしく、少し前後させる
        rel = 0.668 - i * 0.0045 + (0.008 if i % 3 == 1 else 0.0)
        up = 0.556 - i * 0.0033 + (0.008 if i % 4 == 2 else 0.0)
        result.append(
            Candidate(
                rank=0,
                code=_code(i),
                name=f"サンプル{name}",
                base_price=Decimal(base),
                by_horizon=_horizons(base, rel, up, CANDIDATE_EDGE),
                notes=notes.get(name, []),
                market=market,
                sector=sector,
            )
        )
    return result


def _ranked(items: Sequence[Candidate]) -> list[Candidate]:
    return [
        Candidate(rank, c.code, c.name, c.base_price, c.by_horizon, list(c.notes), c.market, c.sector)
        for rank, c in enumerate(items, start=1)
    ]


def top_candidates() -> list[Candidate]:
    """買い候補。"""
    return _ranked(ordered_candidates()[: const.BUY_CANDIDATE_COUNT])


def sector_candidates() -> list[Candidate]:
    """買い候補(業種分散)。同じ業種は上から SECTOR_CAP_PER_SECTOR 銘柄まで。"""
    count: Counter[str] = Counter()
    picked: list[Candidate] = []
    for c in ordered_candidates():
        count[c.sector] += 1
        if count[c.sector] <= const.SECTOR_CAP_PER_SECTOR:
            picked.append(c)
    return _ranked(picked[: const.BUY_CANDIDATE_SECTOR_COUNT])


def _holding(
    code: str,
    name: str,
    market: str,
    lots: list[tuple[int, int, date]],
    current: int,
    probs: tuple[float, float] | None,
    notes: Sequence[str] = (),
    current_date: date = TARGET_DATE,
    edge: float = 0.0,
) -> Holding:
    """保有銘柄の1行。平均買値・判定・損切りラインの備考は、本物の通知と同じ関数で作る。

    Args:
        lots: 購入ごとの (買値, 株数, 購入日)。購入日の古い順
        probs: 主となる日数の (市場比の確率, 上昇確率)。予測がない銘柄は None
        notes: クロスから後の備考
    """
    quantity = sum(q for _, q, _ in lots)
    cost = sum((Decimal(price) * q for price, q, _ in lots), Decimal(0))
    buy_price = average_buy_price(cost, quantity)
    by_horizon = {} if probs is None else _horizons(current, *probs, edge=edge)
    main = by_horizon.get(const.MAIN_HORIZON)
    judgment = judge_holding(
        None if main is None else main[0], None if main is None else main[1], buy_price, Decimal(current)
    )
    all_notes: list[str] = []
    if current_date != TARGET_DATE:
        all_notes.append(stale_close_note(current_date))
    if hits_stop_loss(buy_price, Decimal(current)):
        all_notes.append(stop_loss_note())
    all_notes.extend(notes)
    return Holding(
        code=code,
        name=name,
        buy_price=buy_price,
        current=Decimal(current),
        by_horizon=by_horizon,
        judgment=judgment,
        notes=all_notes,
        market=market,
        quantity=quantity,
        current_date=current_date,
        lots=[HoldingLot(Decimal(price), q, d) for price, q, d in lots],
    )


def holdings() -> list[Holding]:
    """保有銘柄(判定の全ての種類と、買い増しの銘柄)。"""
    return [
        _holding(
            "11110", "サンプル電力", PRIME, [(1620, 100, date(2026, 2, 12)), (1790, 200, date(2026, 5, 19))], 1842,
            (0.668, 0.556), valuation_notes(0.46, 8.2, 224.0, 0.091, 12.4),
            edge=CANDIDATE_EDGE,  # 買い候補の1位と同じ銘柄なので、同じ値にする
        ),
        _holding("11500", "サンプル製鋼", PRIME, [(2150, 100, date(2026, 6, 1))], 2046, (0.552, 0.531)),
        _holding("11510", "サンプル重工", PRIME, [(3980, 100, date(2026, 3, 24))], 4215, (0.541, 0.463)),
        _holding(
            "11520", "サンプル繊維", PRIME, [(905, 200, date(2026, 4, 8))], 938, (0.452, 0.527),
            cross_notes(-1.0, None),
        ),
        _holding(
            "11530", "サンプル銀行", PRIME, [(1480, 100, date(2026, 4, 20))], 1296, (0.384, 0.412),
            [
                _trend_note(trendline.NOTE_SUPPORT_BREAK, 3, trendline.SUFFIX_DOWN_ACCEL, 1),
                weak_sector_note(EXCLUDED_SECTORS[1].strength),
            ],
        ),
        _holding(
            "11540", "サンプル地所", STANDARD, [(1105, 100, date(2026, 1, 15))], 1122, None,
            current_date=STALE_CLOSE_DATE,
        ),
    ]  # fmt: skip


def accuracy_rows() -> list[dict[str, Any]]:
    """的中率の表の行(verify_period_summary と同じ列。値は架空)。"""
    # 対象区分 → (全期間の的中率, 全期間の件数)
    segments: dict[str, tuple[float, int]] = {
        const.SEGMENT_ALL: (0.534, 912_480),
        const.SEGMENT_TOP: (0.581, 4_860),
        const.SEGMENT_TOP_SECTOR: (0.573, 7_290),
        const.SEGMENT_HIGH_PROB: (0.622, 1_934),
    }
    # 期間 → (的中率のずれ, 全期間に対する件数の割合)
    periods: dict[str, tuple[float, float]] = {
        const.PERIOD_1M: (-0.026, 0.08),
        const.PERIOD_3M: (-0.011, 0.25),
        const.PERIOD_ALL: (0.0, 1.0),
    }
    rows: list[dict[str, Any]] = []
    for i, h in enumerate(const.PREDICT_HORIZONS):
        for segment, (rate, total) in segments.items():
            for period, (shift, share) in periods.items():
                hit = rate + shift + (i - 2) * 0.006
                candidate = segment in (const.SEGMENT_TOP, const.SEGMENT_TOP_SECTOR)
                rows.append(
                    {
                        "period_type": period,
                        "horizon": h,
                        "segment": segment,
                        "verified_count": int(total * share),
                        "hit_rate": _decimal(hit, "0.0001"),
                        "up_rate": _decimal(0.512 + shift + (i - 2) * 0.008, "0.0001"),
                        "beat_rate": _decimal(hit - 0.021, "0.0001") if candidate else None,
                        "avg_excess_rate": _decimal(0.0042 * (i + 1) + shift / 5, "0.0001") if candidate else None,
                        "sector_beat_rate": _decimal(hit - 0.034, "0.0001") if candidate else None,
                        "avg_sector_excess_rate": (
                            _decimal(0.0031 * (i + 1) + shift / 5, "0.0001") if candidate else None
                        ),
                    }
                )
    return rows


def calibration_warnings() -> list[dict[str, Any]]:
    """上昇確率のずれの注意の行(値は架空)。"""
    return [
        {
            "horizon": const.MAIN_HORIZON,
            "prob_band": 60,
            "avg_up_prob": Decimal("0.6310"),
            "up_rate": Decimal("0.5620"),
            "verified_count": 2184,
        }
    ]


def index_trend() -> IndexTrend:
    """日経平均の向き(架空の終値から、本物の関数で計算する)。上げた後に下げている形にする。"""
    count = max(const.INDEX_TREND_DAYS)
    closes = [40_000 - 38.0 * i for i in range(count - 20)]
    closes += [closes[-1] + 4.0 * i for i in range(1, 11)]
    closes += [closes[-1] + 92.0 * i for i in range(1, 11)]
    return compute_index_trend(closes)


def sample_data() -> NotifyData:
    """見本のメールに載せる内容。"""
    candidates = top_candidates()
    return NotifyData(
        target_date=TARGET_DATE,
        model_version=MODEL_VERSION,
        code_count=CODE_COUNT,
        candidates=candidates,
        holdings=holdings(),
        accuracy=accuracy_rows(),
        calibration_warnings=calibration_warnings(),
        candidates_sector=sector_candidates(),
        market_state=MarketState(STATE_WEAK, 0.321, -0.021),
        index_trend=index_trend(),
        excluded_sectors=EXCLUDED_SECTORS,
        ranking_method=const.RANKING_METHOD,
    )


def make_html() -> str:
    """見本の HTML の全体。本物の本文の前に、説明のコメントと件名の行を足す。"""
    subject = mail_subject(TARGET_DATE, IS_BACKFILL)
    body = build_html(sample_data(), subject, IS_BACKFILL)
    comment = (
        "<!-- 毎日の通知メールの見本。tools/make_mail_sample.py で、core/notify_core.py の build_html に"
        "架空の値を渡して作成した(手で直さない)。補完分の注記・上昇確率の条件を置き換えた日の注記・"
        "上昇確率のずれの注意は、実際のメールでは当てはまる日だけ出る -->"
    )
    subject_block = (
        "<!-- 件名(メールソフトでは件名欄に表示される。見本として本文の上に表示している) -->\n"
        '<div style="font-size:13px;color:#666666;border-bottom:1px solid #dddddd;padding-bottom:8px;'
        'margin-bottom:12px;">\n'
        f"件名: {subject}\n"
        "</div>"
    )
    lines = body.split("\n")
    # build_html の3行目が body の開始タグ。その次に件名の行を入れる
    body_index = next(i for i, line in enumerate(lines) if line.startswith("<body"))
    lines.insert(body_index + 1, subject_block)
    lines[0] = lines[0].replace("<!doctype html>", f"<!doctype html>\n{comment}", 1)
    return "\n".join(lines) + "\n"


def default_output() -> Path:
    # CANDIDATES_HTML_DIR は資料の image フォルダ(見本の置き場所と同じ)
    return resolve_path(const.CANDIDATES_HTML_DIR) / OUTPUT_NAME


def main(argv: list[str]) -> int:
    """見本の HTML を書き出す。終了コードを返す。"""
    parser = argparse.ArgumentParser(prog="tools.make_mail_sample", description="通知メールの見本の HTML を作る")
    parser.add_argument("--out", default=None, help="出力するファイル")
    args = parser.parse_args(argv)
    path = Path(args.out) if args.out else default_output()
    path.write_text(make_html(), encoding="utf-8", newline="\n")
    get_logger(LABEL, today_jst()).info("見本を作りました: %s", path)
    return 0


if __name__ == "__main__":  # pragma: no cover - コマンドで実行するだけ
    sys.exit(main(sys.argv[1:]))
