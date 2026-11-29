// 業種の騰落。33業種 × 月の、実際の騰落率(タブ1)と予測の的中率・上乗せ(タブ2)を表で出す。
// 各タブには説明文(常に出す)と色の見本を、切り替えのボタンの上に置く。
// 表は両方のタブの分をまとめて Markdown でコピーできる(Claude に貼って確認してもらう用)
import { useState } from "react";

import type { SectorAccuracyTrendResponse, SectorChangesResponse } from "../api/types";
import { useApi } from "../api/useApi";
import ErrorMessage from "../components/ErrorMessage";
import { MarkdownCopyButton, MarkdownCopyFallback } from "../components/MarkdownCopy";
import Tabs from "../components/Tabs";
import { useSettings } from "../context/contexts";
import {
  ACCURACY_NOTE,
  CHANGE_NOTE,
  type ChangeView,
  DIRECTION_LABELS,
  type Direction,
  HEAT_LEVELS,
  type HeatScale,
  type NoteLine,
  SCALE_DIFF,
  SCALE_LIFT,
  SCALE_MEDIAN,
  SORT_LABELS,
  type SortKey,
  type TrendTable,
  VIEW_LABELS,
  accuracyTable,
  changeTable,
  conditionLines,
  legendLabel,
  levelColor,
  sectorTrendMarkdown,
} from "../lib/sectorTrendTables";
import { useMarkdownCopy } from "../lib/useMarkdownCopy";
import { usePageTitle } from "../lib/usePageTitle";

type Tab = "changes" | "accuracy";

const TAB_ITEMS: { value: Tab; label: string }[] = [
  { value: "changes", label: "実際の騰落率" },
  { value: "accuracy", label: "予測の的中率" },
];

function items<T extends string>(labels: Record<T, string>): { value: T; label: string }[] {
  return (Object.keys(labels) as T[]).map((value) => ({ value, label: labels[value] }));
}

/** 色の見本(凡例)。プラス・マイナスの5段階を、薄い順に小さく並べる */
function HeatLegend({ scale }: { scale: HeatScale }) {
  const levels = Array.from({ length: HEAT_LEVELS }, (_, i) => i + 1);
  return (
    <div className="heatlegend" aria-label="色の見本">
      {([1, -1] as const).map((sign) => (
        <div key={sign}>
          <span className="hl">{sign > 0 ? scale.plusLabel : scale.minusLabel}</span>
          {levels.map((lv) => (
            <span key={lv} className="chip" style={{ background: levelColor(sign > 0 ? scale.plus : scale.minus, lv) }}>
              {legendLabel(scale, lv, sign)}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

/** タブの説明文(白地の枠。開閉はしない)と、右に色の見本 */
function TrendNote({ note, scale, label }: { note: NoteLine[]; scale: HeatScale; label: string }) {
  return (
    <div className="trendnote" aria-label={label}>
      <div className="txt">
        {note.map((l) => (
          <p key={l.text}>
            {l.text}
            {l.sub && (
              <>
                <br />
                <span className="subline">{l.sub}</span>
              </>
            )}
          </p>
        ))}
      </div>
      <HeatLegend scale={scale} />
    </div>
  );
}

/** 業種 × 月の表(業種名の列は左に固定し、横にスクロールする) */
function TrendTableView({ table }: { table: TrendTable }) {
  return (
    <div className="wrap">
      <table aria-label={table.title} className="trend">
        <thead>
          <tr>
            {table.headers.map((h, j) => (
              <th key={h} className={j === 0 ? "fix fixsec" : undefined}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row) => (
            <tr key={row.label} className={row.total ? "total" : undefined}>
              <td className="fix fixsec">{row.label}</td>
              {row.cells.map((c, j) => (
                <td
                  key={j}
                  className={["n", c.few ? "few" : ""].filter(Boolean).join(" ")}
                  style={c.bg ? { background: c.bg } : undefined}
                >
                  {c.parts
                    ? c.parts.map((p, k) => (
                        <span key={k} className={p.cls}>
                          {p.text}
                        </span>
                      ))
                    : c.text}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function SectorTrendPage() {
  usePageTitle("業種の騰落");
  const settings = useSettings();
  const [tab, setTab] = useState<Tab>("changes");
  // 期間(省略すると API が直近12か月にする)
  const [from, setFrom] = useState<string | undefined>(undefined);
  const [to, setTo] = useState<string | undefined>(undefined);
  const [view, setView] = useState<ChangeView>("median");
  const [sort, setSort] = useState<SortKey>("latest");
  const [horizon, setHorizon] = useState<number>(settings.batch.main_horizon);
  const [direction, setDirection] = useState<Direction>("up");
  const changes = useApi<SectorChangesResponse>("/api/sector-trend/changes", { from, to });
  const accuracy = useApi<SectorAccuracyTrendResponse>("/api/sector-trend/accuracy", { from, to, horizon, direction });
  const copy = useMarkdownCopy();
  const ch = changes.data;
  const acc = accuracy.data;

  // 条件を変えたら、コピーの結果を消す
  const update = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    copy.reset();
  };

  const onCopy = () => {
    if (ch && acc) {
      void copy.copy(sectorTrendMarkdown(ch, acc, sort, settings.batch.main_horizon, settings.batch.up_prob_threshold));
    }
  };

  const horizonItems = settings.batch.predict_horizons.map((h) => ({
    value: String(h),
    label: `${h}日後${h === settings.batch.main_horizon ? "(主)" : ""}`,
  }));

  return (
    <>
      <h1>業種の騰落</h1>
      <div className="cond">
        期間
        <input
          type="month"
          aria-label="開始月"
          value={from ?? ch?.from_month ?? ""}
          onChange={(e) => update(setFrom)(e.target.value || undefined)}
        />
        〜
        <input
          type="month"
          aria-label="終了月"
          value={to ?? ch?.to_month ?? ""}
          onChange={(e) => update(setTo)(e.target.value || undefined)}
        />
        <small className="mdhint">最長 {ch?.max_months ?? 60} か月</small>
        <Tabs label="並び" items={items(SORT_LABELS)} value={sort} onChange={update(setSort)} />
        <MarkdownCopyButton disabled={!ch || !acc} onClick={onCopy} result={copy.result} />
      </div>
      <MarkdownCopyFallback result={copy.result} />
      <Tabs label="表" items={TAB_ITEMS} value={tab} onChange={setTab} />
      {tab === "changes" && (
        <div className="panel">
          <TrendNote note={CHANGE_NOTE} scale={view === "diff" ? SCALE_DIFF : SCALE_MEDIAN} label="実際の騰落率の説明" />
          <div className="cond flat">
            <Tabs label="表示" items={items(VIEW_LABELS)} value={view} onChange={setView} />
          </div>
          {changes.error && <ErrorMessage message={changes.error} />}
          {changes.loading && <p className="loading">読み込み中…</p>}
          {ch && ch.months.length === 0 && <p className="info">この期間の株価はありません</p>}
          {ch && ch.months.length > 0 && <TrendTableView table={changeTable(ch, view, sort)} />}
        </div>
      )}
      {tab === "accuracy" && (
        <div className="panel">
          <TrendNote note={ACCURACY_NOTE} scale={SCALE_LIFT} label="予測の的中率の説明" />
          <div className="cond flat">
            予測日数
            <Tabs
              label="予測日数"
              items={horizonItems}
              value={String(horizon)}
              onChange={(v) => update(setHorizon)(Number(v))}
            />
            絞り込み
            <Tabs label="絞り込み" items={items(DIRECTION_LABELS)} value={direction} onChange={update(setDirection)} />
          </div>
          {accuracy.error && <ErrorMessage message={accuracy.error} />}
          {accuracy.loading && <p className="loading">読み込み中…</p>}
          {acc && acc.months.length === 0 && <p className="info">この期間の検証済みの予測はありません</p>}
          {acc && acc.months.length > 0 && (
            <TrendTableView table={accuracyTable(acc, sort, settings.batch.main_horizon)} />
          )}
        </div>
      )}
      {ch && acc && (
        <ul className="info">
          {conditionLines(ch, acc, sort, settings.batch.up_prob_threshold).map((l) => (
            <li key={l}>{l}</li>
          ))}
        </ul>
      )}
    </>
  );
}
