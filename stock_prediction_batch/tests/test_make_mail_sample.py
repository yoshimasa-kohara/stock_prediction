"""通知メールの見本を作る道具(tools/make_mail_sample.py)のテスト。"""

from pathlib import Path

from tools import make_mail_sample


def test_見本のHTMLができる(tmp_path: Path) -> None:
    out = tmp_path / "sample.html"
    assert make_mail_sample.main(["--out", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert text.startswith("<!doctype html>")
    assert "予測日の株価" in text
    assert "現在の金額" in text
    assert "買い候補(業種分散" in text
