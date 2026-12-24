# 52_kouteisa（がけ条例 該当範囲確認ツール）

静岡県のがけ条例（がけ付近の建築制限）と造成コストの一次スクリーニングを行う、不動産購入判断の道具。
`index.html` ＋ `js/`（ビルド無し）・GitHub Pages で公開（https://neguracg.github.io/kouteisa/）。

正本: 仕様と設計は docs/DESIGN.md・時系列は docs/WORKLOG.md・不具合は docs/BUGLOG.md。

## 構成と試験

- `js/dem.js`（標高タイル）・`js/cliff-core.js`（断面の崖の検出）を `index.html` が読み込む。
- 崖の検出の試験: `node --test`
- 標高タイルと標高APIの同値確認: `python tools/check_dem.py`（Python の Playwright と Chrome が要る）
