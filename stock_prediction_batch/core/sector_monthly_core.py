"""業種 × 月の集計(画面「業種の騰落」)。実際の騰落率と、予測の的中率。

(1) 実際の騰落率(業種 × 月)
  対象は const.TARGET_MARKET_CODES の銘柄。業種は stock_master の今の sector33_code
  (ない銘柄は業種から除き、市場全体には入れる)。
  月の最終営業日 = その月に daily_price がある最後の日(市場全体)。
  銘柄の月間騰落率 = 当月の最終営業日の調整済み終値 ÷ 前月の最終営業日の調整済み終値 − 1
  (どちらかの日に終値がない銘柄は、その月は除く)。
  業種ごと・市場全体で、騰落率の中央値、上がった銘柄の割合(> 0)、下がった割合(< 0)、銘柄数を出す。
  市場との差 = 業種の中央値 − 市場の中央値。最新の月が終わっていなければ「途中」とし、何日までかを返す。

(2) 予測の的中率(業種 × 予測日の月)
  prediction の検証済みの行。業種は prediction.sector33_code(予測した時点)。月は pred_date の月。
  的中は prediction.is_hit、上昇予測・下降予測は上昇確率が const.UP_PROB_THRESHOLD 以上か未満か
  (画面の「銘柄別・業種別の的中率」(stock_prediction_web/api/routers/accuracy.py)と同じ定義)。
  予測を見ずに当たる割合 = 同じ業種・月・予測日数の検証済みの全ての予測のうち、実際に上がった割合(上昇予測)・
  下がった割合(下降予測)。上乗せ = 的中率 − 予測を見ずに当たる割合。

評価・特徴量にも使えるよう、画面(web)には依存しない。計算の本体(compute_monthly_changes)は DB を読まない。
"""

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg
from psycopg.rows import DictRow, tuple_row

import const
from common import business_day
from common.business_day import CalendarMissingError
from common.price_adjust import adjust_prices

# 的中率の絞り込み(上昇予測・下降予測)
DIRECTION_UP: str = "up"
DIRECTION_DOWN: str = "down"
DIRECTIONS: tuple[str, ...] = (DIRECTION_UP, DIRECTION_DOWN)

# 絞り込みの条件(accuracy.py の _DIRECTION_CONDS と同じ基準)
_DIRECTION_CONDS: dict[str, str] = {
    DIRECTION_UP: "p.up_prob >= %(threshold)s",
    DIRECTION_DOWN: "p.up_prob < %(threshold)s",
}


@dataclass(frozen=True)
class MonthEnd:
    """1つの月の最終営業日。partial は月が終わっていない(途中)か。"""

    month: str  # YYYY-MM
    end_date: date
    partial: bool


@dataclass(frozen=True)
class ChangeStats:
    """1つの業種(または市場全体)・1つの月の騰落率の集計。銘柄数が0なら率は None。"""

    median: float | None
    up_rate: float | None
    down_rate: float | None
    count: int


@dataclass(frozen=True)
class MonthlyChanges:
    """実際の騰落率の結果。

    months は古い順。sectors は 33業種コード → 月 → 集計(銘柄がない月はキーがない)。market は市場全体。
    """

    months: list[MonthEnd]
    sectors: dict[str, dict[str, ChangeStats]]
    market: dict[str, ChangeStats]


@dataclass(frozen=True)
class HitStats:
    """1つの業種(または合計)・1つの月の的中率。

    count は件数(予測した日ごと)、codes は銘柄数(重なりを除く)。base_rate は予測を見ずに当たる割合、
    lift は上乗せ(的中率 − base_rate)。
    """

    hit_rate: float | None
    count: int
    codes: int
    base_rate: float | None
    lift: float | None


@dataclass(frozen=True)
class MonthlyAccuracy:
    """予測の的中率の結果。months は古い順。sectors は 33業種コード → 月 → 的中率。total は全業種の合計。"""

    months: list[str]
    sectors: dict[str, dict[str, HitStats]]
    total: dict[str, HitStats]


def month_key(d: date) -> str:
    """日付の月(YYYY-MM)。"""
    return f"{d.year:04d}-{d.month:02d}"


def month_start(month: str) -> date:
    """YYYY-MM の月の1日。"""
    year, mon = month.split("-")
    return date(int(year), int(mon), 1)


def add_months(first: date, months: int) -> date:
    """月の1日から、months か月後(負なら前)の月の1日。"""
    total = first.year * 12 + first.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def count_months(from_month: str, to_month: str) -> int:
    """from_month から to_month までの月の数(両端を含む)。"""
    a, b = month_start(from_month), month_start(to_month)
    return (b.year - a.year) * 12 + b.month - a.month + 1


# =====================================================================
# (1) 実際の騰落率
# =====================================================================


def _has_business_day_after(conn: psycopg.Connection[DictRow], last: date) -> bool:
    """last の翌日から月末までに営業日があるか。取引カレンダーにない日は、決まり(土日・祝日)で判断する。"""
    month_end = add_months(last.replace(day=1), 1) - timedelta(days=1)
    if last >= month_end:
        return False
    try:
        return any(
            business_day.is_business_day(last + timedelta(days=i), conn) for i in range(1, (month_end - last).days + 1)
        )
    except CalendarMissingError:
        return bool(business_day.list_business_days_by_rule(last + timedelta(days=1), month_end))


def load_month_ends(conn: psycopg.Connection[DictRow], from_month: str, to_month: str) -> list[MonthEnd]:
    """from_month の前の月から to_month までの、月の最終営業日(daily_price がある最後の日。古い順)。

    株価がない月は入れない。データの最新の日の月は、その日より後(同じ月)に営業日があれば途中にする。
    月ごとに主キー(trade_date, code)の索引で max を引くので、daily_price を全て読まない。
    """
    rows = conn.execute(
        """
        SELECT (SELECT max(trade_date) FROM daily_price
                WHERE trade_date >= m.first AND trade_date < (m.first + interval '1 month')::date) AS end_date
        FROM generate_series(%s::date, %s::date, interval '1 month') AS g(t)
        CROSS JOIN LATERAL (SELECT g.t::date AS first) AS m
        ORDER BY m.first
        """,
        (add_months(month_start(from_month), -1), month_start(to_month)),
    ).fetchall()
    ends = [r["end_date"] for r in rows if r["end_date"] is not None]
    if not ends:
        return []
    latest_row = conn.execute("SELECT max(trade_date) AS d FROM daily_price").fetchone()
    latest = None if latest_row is None else latest_row["d"]
    out: list[MonthEnd] = []
    for d in ends:
        partial = d == latest and _has_business_day_after(conn, d)
        out.append(MonthEnd(month_key(d), d, partial))
    return out


def load_target_sectors(conn: psycopg.Connection[DictRow]) -> dict[str, str | None]:
    """対象の市場の銘柄の、銘柄コード → 今の33業種コード(ない銘柄は None)。"""
    rows = conn.execute(
        "SELECT code, sector33_code FROM stock_master WHERE market_code = ANY(%s)", (const.TARGET_MARKET_CODES,)
    ).fetchall()
    return {str(r["code"]): None if r["sector33_code"] is None else str(r["sector33_code"]) for r in rows}


def load_month_end_closes(
    conn: psycopg.Connection[DictRow], codes: list[str], month_ends: list[MonthEnd]
) -> pd.DataFrame:
    """月の最終営業日の調整済み終値(列 code、trade_date、adj_close)。

    調整には、その間の調整係数が要るので、最終営業日の行と、調整係数が1でない行だけを読んで adjust_prices に渡す
    (係数が1の日は積を変えないので、読まなくても結果は同じ)。基準日は一番新しい最終営業日。
    """
    columns = ["code", "trade_date", "close", "adj_factor"]
    if not month_ends or not codes:
        return pd.DataFrame(columns=["code", "trade_date", "adj_close"])
    days = [m.end_date for m in month_ends]
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute(
            """
            SELECT code, trade_date, close::float8, adj_factor::float8 FROM daily_price
            WHERE code = ANY(%s) AND trade_date BETWEEN %s AND %s
              AND (trade_date = ANY(%s) OR (adj_factor IS NOT NULL AND adj_factor <> 1))
            """,
            (codes, days[0], days[-1], days),
        )
        df = pd.DataFrame(cur.fetchall(), columns=columns)
    if df.empty:
        return pd.DataFrame(columns=["code", "trade_date", "adj_close"])
    for c in ("open", "high", "low", "volume"):
        df[c] = np.nan
    adj = adjust_prices(df, days[-1])
    adj = adj.loc[pd.to_datetime(adj["trade_date"]).dt.date.isin(set(days))]
    return adj[["code", "trade_date", "adj_close"]].reset_index(drop=True)


def _stats(values: pd.Series) -> ChangeStats:
    """騰落率の集計(値がない銘柄は除いてから渡す)。"""
    n = int(values.size)
    if n == 0:
        return ChangeStats(None, None, None, 0)
    return ChangeStats(
        median=float(values.median()),
        up_rate=float((values > 0).mean()),
        down_rate=float((values < 0).mean()),
        count=n,
    )


def compute_monthly_changes(
    closes: pd.DataFrame, month_ends: list[MonthEnd], sectors: dict[str, str | None]
) -> MonthlyChanges:
    """月の最終営業日の調整済み終値から、業種 × 月の騰落率を計算する(DB を読まない)。

    Args:
        closes: 列 code、trade_date、adj_close(月の最終営業日の行。終値がない行は NaN でもよい)
        month_ends: 月の最終営業日(古い順)。最初の月は、次の月の騰落率の「前月」にだけ使う
        sectors: 銘柄コード → 33業種コード(None は業種がない銘柄。市場全体にだけ入れる)。ここにない銘柄は使わない

    Returns:
        2つ目以降の月の集計(months も2つ目以降。前の月に株価がない月は、集計のキーを作らない)
    """
    months = month_ends[1:]
    out_sectors: dict[str, dict[str, ChangeStats]] = {}
    market: dict[str, ChangeStats] = {}
    if not months or closes.empty:
        return MonthlyChanges(months, out_sectors, market)
    df = closes.loc[closes["code"].astype(str).isin(sectors.keys())].copy()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    wide = df.pivot_table(index="trade_date", columns="code", values="adj_close", aggfunc="last")
    wide = wide.reindex([pd.Timestamp(m.end_date) for m in month_ends])
    # 前月の最終営業日の終値との比(どちらかがない銘柄は NaN になる)
    change = (wide / wide.shift(1) - 1).iloc[1:]
    sector_of = pd.Series({c: sectors.get(str(c)) for c in change.columns}, dtype=object)
    for prev, m, (_, row) in zip(month_ends, months, change.iterrows(), strict=False):
        # 前の月に株価がない(月がとんでいる)月は、前月の終値がないので出さない
        if add_months(month_start(prev.month), 1) != month_start(m.month):
            continue
        values = row.dropna()
        market[m.month] = _stats(values)
        groups = sector_of.reindex(values.index)
        for code, part in values.groupby(groups.where(groups.notna())):
            out_sectors.setdefault(str(code), {})[m.month] = _stats(part)
    return MonthlyChanges(months, out_sectors, market)


def load_monthly_changes(conn: psycopg.Connection[DictRow], from_month: str, to_month: str) -> MonthlyChanges:
    """from_month〜to_month の、業種 × 月の実際の騰落率(DB から読んで compute_monthly_changes で計算する)。"""
    month_ends = load_month_ends(conn, from_month, to_month)
    sectors = load_target_sectors(conn)
    closes = load_month_end_closes(conn, list(sectors.keys()), month_ends)
    return compute_monthly_changes(closes, month_ends, sectors)


def market_diff(changes: MonthlyChanges, sector: str, month: str) -> float | None:
    """市場との差(業種の中央値 − 市場の中央値)。どちらかがなければ None。"""
    s = changes.sectors.get(sector, {}).get(month)
    m = changes.market.get(month)
    if s is None or m is None or s.median is None or m.median is None:
        return None
    return s.median - m.median


# =====================================================================
# (2) 予測の的中率
# =====================================================================


def _base_rate(direction: str, n_all: int, ups: int) -> float | None:
    """予測を見ずに当たる割合(上昇予測は実際に上がった割合、下降予測は上がらなかった割合)。"""
    if n_all == 0:
        return None
    return ups / n_all if direction == DIRECTION_UP else (n_all - ups) / n_all


def _hit_stats(direction: str, n: int, hits: int, codes: int, n_all: int, ups: int) -> HitStats:
    """的中率と、予測を見ずに当たる割合、上乗せ。"""
    hit_rate = hits / n
    base = _base_rate(direction, n_all, ups)
    return HitStats(hit_rate, n, codes, base, None if base is None else hit_rate - base)


def load_monthly_accuracy(
    conn: psycopg.Connection[DictRow], from_month: str, to_month: str, horizon: int, direction: str = DIRECTION_UP
) -> MonthlyAccuracy:
    """業種 × 予測日の月の、予測の的中率と上乗せ(検証済みの行)。

    的中率・件数・銘柄数は、選んだ向き(上昇予測・下降予測)の予測だけで数える。
    予測を見ずに当たる割合は、同じ業種・月・予測日数の検証済みの全ての予測(向きに関係なく)で数える。
    実際に上がったかは、的中の判定(core/verify_core.py)と同じ定義(上昇予測で的中、または下降予測で外れ
    = 実際の株価 > 予測日の株価)。下がった = 上がらなかった(下降予測の的中と同じ)。

    Args:
        horizon: 予測日数(const.PREDICT_HORIZONS のどれか)
        direction: up(上昇予測)・down(下降予測)

    Returns:
        33業種がない予測は、業種の行には入れず、合計にだけ入れる。選んだ向きの予測がない月・業種は入れない
    """
    if direction not in DIRECTIONS:
        raise ValueError(f"絞り込みが正しくありません({direction})")
    cond = _DIRECTION_CONDS[direction]
    # 業種 × 月で1回だけ集計し、合計は Python で足す(GROUPING SETS で2回集計すると、60か月で約2.5倍かかった)。
    # 合計の銘柄数は重なりを除くため、業種ごとの銘柄コードを返して Python で合わせる
    rows = conn.execute(
        f"""
        SELECT p.sector33_code, date_trunc('month', p.pred_date)::date AS first,
               count(*) AS n_all,
               count(*) FILTER (WHERE p.is_hit = (p.up_prob >= %(threshold)s)) AS ups,
               count(*) FILTER (WHERE {cond}) AS n,
               count(*) FILTER (WHERE {cond} AND p.is_hit) AS hits,
               array_agg(DISTINCT p.code) FILTER (WHERE {cond}) AS codes
        FROM prediction p
        WHERE p.horizon = %(horizon)s AND p.verify_status = %(verified)s
          AND p.pred_date >= %(start)s AND p.pred_date < %(end)s
        GROUP BY 1, 2
        """,
        {
            "horizon": horizon,
            "verified": const.VERIFY_STATUS_VERIFIED,
            "start": month_start(from_month),
            "end": add_months(month_start(to_month), 1),
            "threshold": const.UP_PROB_THRESHOLD,
        },
    ).fetchall()
    sectors: dict[str, dict[str, HitStats]] = {}
    # 月 → (件数, 的中, 全ての件数, 上がった件数) と、月 → 銘柄コード
    sums: dict[str, tuple[int, int, int, int]] = {}
    codes_of: dict[str, set[str]] = {}
    for r in rows:
        month = month_key(r["first"])
        n, hits, n_all, ups = int(r["n"]), int(r["hits"]), int(r["n_all"]), int(r["ups"])
        codes = {str(c) for c in (r["codes"] or [])}
        t = sums.get(month, (0, 0, 0, 0))
        sums[month] = (t[0] + n, t[1] + hits, t[2] + n_all, t[3] + ups)
        codes_of.setdefault(month, set()).update(codes)
        if n > 0 and r["sector33_code"] is not None:
            sectors.setdefault(str(r["sector33_code"]), {})[month] = _hit_stats(
                direction, n, hits, len(codes), n_all, ups
            )
    total = {
        m: _hit_stats(direction, n, h, len(codes_of[m]), n_all, ups)
        for m, (n, h, n_all, ups) in sorted(sums.items())
        if n > 0
    }
    return MonthlyAccuracy(list(total.keys()), sectors, total)


def load_sector_names(conn: psycopg.Connection[DictRow]) -> dict[str, str]:
    """33業種コード → 33業種名(stock_master の今の値)。"""
    rows = conn.execute(
        "SELECT sector33_code, min(sector33_name) AS name FROM stock_master"
        " WHERE sector33_code IS NOT NULL GROUP BY sector33_code"
    ).fetchall()
    return {str(r["sector33_code"]): str(r["name"] or r["sector33_code"]) for r in rows}
