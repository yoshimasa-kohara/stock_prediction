// 保有銘柄のグラフ。「保有中」は営業日ごとの評価額と損益、「売却済み」は売却日ごとの売値の合計と損益の合計(累計)。
// 見た目と作りは、的中率の画面の「予測日ごとの推移」に合わせる(左が金額の目盛り、右が損益の目盛り)
import { useId } from "react";
import {
  CartesianGrid,
  DefaultTooltipContent,
  type ActiveDotProps,
  Legend,
  type LegendPayload,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import type { HoldingsHistoryResponse, SoldHistoryResponse } from "../api/types";
import { useApi } from "../api/useApi";
import { CHART_COLORS } from "../lib/chart";
import { formatInteger, formatSignedNumber } from "../lib/format";
import ErrorMessage from "./ErrorMessage";

/** 線の色(赤は的中率のグラフと同じ。青は画面の表やカードのマイナスと同じ) */
const BLACK = "#000000";
const RED = "#c00000";
const BLUE = CHART_COLORS.down;

/** 損益の色。0以上は赤、0未満は青 */
const pnlColor = (value: number) => (value < 0 ? BLUE : RED);

/**
 * 損益の線の色。0以上と0未満が混ざるときは、gradientId の縦のグラデーションで、0 の位置(offset)から下を青にする。
 * 混ざらないとき(点が1つの場合を含む)は単色で、offset は null
 */
function pnlStroke(values: number[], gradientId: string): { stroke: string; offset: number | null } {
  const max = Math.max(...values);
  const min = Math.min(...values);
  if (min >= 0) return { stroke: RED, offset: null };
  if (max < 0) return { stroke: BLUE, offset: null };
  // ここは min < 0 <= max なので、max - min は 0 にならない
  return { stroke: `url(#${gradientId})`, offset: max / (max - min) };
}

/** 凡例の印の大きさ(px)。長さは黒の線と損益の印で同じにする。高さと線の太さは Recharts の標準の印に合わせる */
const LEGEND_ICON_LENGTH = 42;
const LEGEND_ICON_HEIGHT = 14;
const LEGEND_LINE_WIDTH = 1.75;

/** 凡例の印。colors の色の線を、同じ長さに分けて左から並べる */
function LegendIcon({ colors, label }: { colors: string[]; label: string }) {
  const part = LEGEND_ICON_LENGTH / colors.length;
  const y = LEGEND_ICON_HEIGHT / 2;
  return (
    <svg
      className="recharts-surface"
      width={LEGEND_ICON_LENGTH}
      height={LEGEND_ICON_HEIGHT}
      style={{ display: "inline-block", verticalAlign: "middle", marginRight: 4 }}
      aria-label={`${label} legend icon`}
    >
      <g className="recharts-legend-icon" strokeWidth={LEGEND_LINE_WIDTH}>
        {colors.map((color, i) => (
          <line key={color} x1={part * i} y1={y} x2={part * (i + 1)} y2={y} stroke={color} />
        ))}
      </g>
    </svg>
  );
}

/**
 * 凡例。Recharts の標準の凡例は印の枠が正方形で、横にだけ長くできないので、自分で描く(余白とクラス名は標準と同じ)。
 * 損益の項目は、文字を赤、印を赤と青の2色にする(線の色がグラデーションだと、そのままでは色が付かない)
 */
function ChartLegend({ payload = [] }: { payload?: readonly LegendPayload[] }) {
  return (
    <ul className="recharts-default-legend" style={{ padding: 0, margin: 0, textAlign: "center" }}>
      {payload.map((item) => {
        const isPnl = item.dataKey === "pnl";
        return (
          <li
            key={item.value}
            className="recharts-legend-item"
            style={{ display: "inline-block", marginRight: 10, whiteSpace: "nowrap" }}
          >
            <LegendIcon colors={isPnl ? [RED, BLUE] : [BLACK]} label={String(item.value)} />
            <span className="recharts-legend-item-text" style={{ color: isPnl ? RED : BLACK }}>
              {item.value}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** 損益の線の、マウスを重ねた位置の点。色はその値の符号に合わせる */
function pnlActiveDot({ cx, cy, payload }: ActiveDotProps) {
  const color = pnlColor((payload as { pnl: number }).pnl);
  return <circle key="pnl-active-dot" cx={cx} cy={cy} r={4} fill={color} stroke="#ffffff" strokeWidth={2} />;
}

const SETTINGS = {
  open: {
    path: "/api/holdings/history",
    amountKey: "value",
    amountName: "評価額(左の目盛り)",
    pnlName: "損益(右の目盛り)",
    lineType: "linear",
    testId: "holdings-open-chart",
  },
  sold: {
    path: "/api/holdings/sold-history",
    amountKey: "sell_amount",
    amountName: "売値の合計(左の目盛り)",
    pnlName: "損益の合計(右の目盛り)",
    lineType: "stepAfter",
    testId: "holdings-sold-chart",
  },
} as const;

/** 凡例と Tooltip の並び順: 黒の線(金額)を先、赤の線(損益)を後にする(指定しないと Recharts は名前順に並べる) */
const seriesOrder = (item: { dataKey?: unknown }) => (item.dataKey === "pnl" ? 1 : 0);

/** グラフの見出し。year は HoldingsChart と同じ */
function chartTitle(kind: "open" | "sold", year: string | undefined): string {
  if (kind === "open") return "保有中の評価額と損益の推移";
  return `売却済みの累計の推移(${year === undefined ? "全期間" : `${year}年`})`;
}

/** year は売却済みの売却年(省略すると全て)。点が0件のときは何も出さない */
export default function HoldingsChart({ kind, year }: { kind: "open" | "sold"; year?: string }) {
  const s = SETTINGS[kind];
  const gradientId = `pnl-gradient-${useId()}`;
  const res = useApi<HoldingsHistoryResponse | SoldHistoryResponse>(s.path, year === undefined ? undefined : { year });
  if (res.error) return <ErrorMessage message={res.error} />;
  // 2つの API で点の項目が違うので、グラフには項目名(dataKey)で読む点の配列として渡す
  const points: readonly object[] = res.data?.points ?? [];
  if (points.length === 0) return null;
  // 点が1つだけのときは線が引けないので、点を出す
  const dot = points.length === 1;
  const pnl = pnlStroke(
    (points as readonly { pnl: number }[]).map((p) => p.pnl),
    gradientId,
  );
  return (
    <div className="panel">
      <h2>{chartTitle(kind, year)}</h2>
      <div className="linechart" data-testid={s.testId}>
        <ResponsiveContainer width="100%" height={280}>
          <LineChart data={points} margin={{ top: 8, right: 8, bottom: 8, left: 0 }}>
            {pnl.offset !== null && (
              <defs>
                <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                  {/* 同じ位置に2つ置いて、色をぼかさずに切り替える */}
                  <stop offset={pnl.offset} stopColor={RED} />
                  <stop offset={pnl.offset} stopColor={BLUE} />
                </linearGradient>
              </defs>
            )}
            <CartesianGrid stroke="#eeeeee" />
            <XAxis dataKey="date" tick={{ fontSize: 11 }} minTickGap={24} />
            {/* 評価額の動きが見えるように、0 から始めず値の範囲に合わせる。padding は線が上下の端に付かないための余白 */}
            <YAxis
              yAxisId="left"
              width={80}
              tick={{ fontSize: 11 }}
              tickFormatter={(v: number) => formatInteger(v)}
              domain={["auto", "auto"]}
              niceTicks="snap125"
              padding={{ top: 12, bottom: 12 }}
            />
            <YAxis
              yAxisId="right"
              orientation="right"
              width={80}
              tick={{ fontSize: 11 }}
              tickFormatter={(v: number) => formatSignedNumber(v)}
            />
            <Tooltip
              itemSorter={seriesOrder}
              formatter={(value, name) => [
                name === s.pnlName ? formatSignedNumber(Number(value)) : formatInteger(Number(value)),
                name,
              ]}
              content={(props) => (
                <DefaultTooltipContent
                  {...props}
                  payload={props.payload?.map((item) =>
                    item.dataKey === "pnl" ? { ...item, color: pnlColor(Number(item.value)) } : item,
                  )}
                />
              )}
            />
            <Legend itemSorter={seriesOrder} content={(props) => <ChartLegend payload={props.payload} />} />
            <ReferenceLine yAxisId="right" y={0} stroke={RED} strokeDasharray="2 3" ifOverflow="extendDomain" />
            <Line
              yAxisId="left"
              type={s.lineType}
              dataKey={s.amountKey}
              name={s.amountName}
              stroke={BLACK}
              dot={dot}
              strokeWidth={2}
            />
            <Line
              yAxisId="right"
              type={s.lineType}
              dataKey="pnl"
              name={s.pnlName}
              stroke={pnl.stroke}
              dot={dot}
              activeDot={pnlActiveDot}
              strokeWidth={2}
            />
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
