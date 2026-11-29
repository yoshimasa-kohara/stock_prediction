// 「Markdown でコピー(Claude で確認用)」のボタンと、コピーできなかったときの枠(精度の比較、業種の騰落)
import { COPY_BUTTON_LABEL, COPY_HINT } from "../lib/markdownCopy";
import type { CopyResult } from "../lib/useMarkdownCopy";

interface ButtonProps {
  disabled: boolean;
  onClick: () => void;
  result: CopyResult | null;
}

/** ボタンと、横の小さな説明、コピーできたことの表示(条件の枠の中に置く) */
export function MarkdownCopyButton({ disabled, onClick, result }: ButtonProps) {
  return (
    <span className="mdcopybtn">
      <button type="button" className="btn" disabled={disabled} onClick={onClick}>
        {COPY_BUTTON_LABEL}
      </button>
      <small className="mdhint">{COPY_HINT}</small>
      {result?.ok && <span className="mdhint">コピーしました</span>}
    </span>
  );
}

/** コピーできなかったときに、手で選べるように Markdown を出す枠 */
export function MarkdownCopyFallback({ result }: { result: CopyResult | null }) {
  if (!result || result.ok) return null;
  return (
    <div className="panel">
      <p className="info">コピーできませんでした(ブラウザーが許可していません)。下の枠の中を全て選んでコピーしてください</p>
      <textarea aria-label="コピーする Markdown" className="mdcopy" readOnly value={result.text} rows={12} />
    </div>
  );
}
