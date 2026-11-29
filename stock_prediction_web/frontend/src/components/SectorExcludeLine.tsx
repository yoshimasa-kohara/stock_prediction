// 業種の除外(評価の改善案 A1-10-4)の2行。メールの「買い候補」の見出しの下と同じ文言(lib/sectorExclusion.ts)。
// 1行目(本日除外の業種)は全体を青の文字(太字にしない)、2行目は相場の状態の※の注意書きと同じ見た目。
// 業種の強さの行がない日(excluded_sectors が null。機能を入れる前の予測)は何も出さない
import type { ExcludedSector } from "../api/types";
import { useSettings } from "../context/contexts";
import { excludedLine, exclusionNote } from "../lib/sectorExclusion";

export default function SectorExcludeLine({ sectors }: { sectors: ExcludedSector[] | null }) {
  const settings = useSettings();
  if (sectors === null) return null;
  return (
    <div className="mstate">
      <div className="bl">{excludedLine(sectors)}</div>
      <div className="sub">{exclusionNote(settings.batch)}</div>
    </div>
  );
}
