# 52_kouteisa（がけ条例 該当範囲確認ツール）

静岡県のがけ条例（がけ付近の建築制限）と造成コストの一次スクリーニングを行う、不動産購入判断の道具。
`index.html` ＋ `js/`（ビルド無し）・GitHub Pages で公開（https://neguracg.github.io/kouteisa/）。

正本: 仕様と設計は docs/DESIGN.md・時系列は docs/WORKLOG.md・不具合は docs/BUGLOG.md。

## 構成と試験

- `js/dem.js`（標高タイル）・`js/cliff-core.js`（断面の崖の検出）・`js/cliff-band-calc.js`（2H影響帯の計算）・`js/cliff-band.js`（帯の画面）を `index.html` が読み込む。
- **js を変えたら `index.html` の `?v=` もその中身の印に変える**（古い js と新しい画面が混ざらないように。`check_negura_cliff.py --part open` が確かめて、合う値を表示する）。
- 崖の検出の試験: `node --test`
- 標高タイルと標高APIの同値確認: `python tools/check_dem.py`
- 崖判定・帯・物件の受入検査（実アプリ・ヘッドレスChrome）: `python tools/check_negura_cliff.py`（全部を並列。観点は `--part`、物件は `--site`）
- 平坦度の標高キャッシュ: `python tools/check_flat_cache.py`
- `python` の検査は Python の Playwright と Chrome が要る。
