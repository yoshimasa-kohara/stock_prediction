// 「Markdown でコピー(Claude で確認用)」のコピーの状態(精度の比較、業種の騰落)
import { useState } from "react";

import { copyText } from "./clipboard";

/** コピーの結果(コピーできなかったときは、手で選べるように Markdown を出す) */
export interface CopyResult {
  ok: boolean;
  text: string;
}

/** コピーの状態。条件を変えたら reset で結果を消す */
export function useMarkdownCopy() {
  const [result, setResult] = useState<CopyResult | null>(null);
  const copy = async (text: string) => setResult({ ok: await copyText(text), text });
  return { result, copy, reset: () => setResult(null) };
}
