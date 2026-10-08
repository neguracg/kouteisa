# -*- coding: utf-8 -*-
# @owns 断面図チャートと2H影響帯の整合性の実機回帰確認
"""ヘッドレスChrome(Playwright)で index.html を開き、2H影響帯を生成して、
「帯の断面を開いたチャートが、帯が使った崖をそのまま見せているか」を全断面で突合する回帰確認。

検査の単位（docs/task_20261008_section_audit.md の受入条件と1対1）:
  単位0 B4  帯の2H起点は、赤(崖上=敷地が崖下)でもシアン(敷地が崖上)でも「崖下端」。
            reach が「崖下端から土地側へ 2H」の理論点と 0.5m 以内。base(崖ヘリ線)も崖下端。
            --baseline-dir を渡すと、修正前の dump と比べて「赤は不変・シアンは 2H ベクトル不変で外側へ平行移動」を確かめる。
  単位1 B2  チャート側の崖(picks)が帯の崖(foot/crest)と 0.1m 未満で一致し、H差 0。
            B3  その崖が isCliffPair() で「がけ該当」になり、地図に2H到達点が出る。
            保存呼び出し(loadBandAuto＝共有URL復元と同じ buildSharedBand 経路)でも同じ。
            旧4要素の共有URL(#d=)でも帯が従来どおり描かれる（互換）。
  単位2 B1  （未実装・後続の作業単位で check_b1_two_h_side を足す。dump には chart.end2H / d2 を既に入れてある）

使い方:
  python tools/check_section_consistency.py                       # 函南(hannan)を全検査
  python tools/check_section_consistency.py --site hannan --site hirai
  python tools/check_section_consistency.py --dump-dir D          # 計測値を D/<site>.json に保存
  python tools/check_section_consistency.py --baseline-dir D      # 修正前の dump と比べる(単位0)
  python tools/check_section_consistency.py --from-dump-dir D     # ブラウザを使わず保存済み dump を再検査

1件でも落ちたら exit 1 で、検査名・件数・断面番号を出す。
ブラウザ: playwright(channel="chrome")。HTTPサーバーは python -m http.server をサブプロセスで起動し終了時に必ず kill。
標高は国土地理院の標高API(ライブ)。函南の帯生成は約90秒。"""
import argparse, json, math, os, socket, subprocess, sys, time
from urllib.parse import quote

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ROOT = os.path.dirname(HERE)

# ---- 受入条件のしきい値（指示書 docs/task_20261008_section_audit.md §2 と同じ） ----
TOL_REACH_M = 0.5        # 単位0: reach と理論点の距離
TOL_BASE_FOOT_M = 0.01   # 単位0: base は foot そのもの
TOL_PICK_M = 0.1         # 単位1: picks と帯の foot/crest の距離（同一サンプルなら 0）
TOL_H = 1e-6             # 単位1: H差 0
TOL_RESTORE_POS_M = 0.6  # 復元: 最近傍サンプルへの吸着で許される位置ずれ（間隔0.5m/2 + 座標丸め0.1m）。復元の本体検査はこちら
# 復元: 生成時の H との差の上限。再サンプリングで点がずれると DEM(1m格子)の隣のセルに落ちて標高が段差分(急斜面で最大0.7m/セル)
# 変わるので、H は生成時と一致しない（函南で最大0.7m・平井シアンで0.6m）。粗い誤吸着(数m)を見つけるための緩い上限で、位置の検査が本体
TOL_RESTORE_H = 1.5
TOL_VEC_M = 0.01         # 修正前後の比較: 2Hベクトル／赤の reach の不変性


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


# ======================================================================
# ブラウザ側の計測（値を集めるだけ。合否の判定は Python 側に置く）
# ======================================================================
JS_COLLECT = r"""
async (site) => {
  const ll = s => s ? {lat:s.lat, lon:s.lon, elev:(s.elev==null?null:s.elev), dist:(s.dist==null?null:s.dist)} : null;
  const out = {site};
  switchSite(site);
  await new Promise(r=>setTimeout(r,300));
  out.mul = parseFloat(document.getElementById('pMul').value)||2;
  out.params = {};
  ['pH','pAng','pMul','pWin','pExcl','p10','pStep'].forEach(id=>{ out.params[id]=document.getElementById(id).value; });
  out.siteAdj = {lat:siteAdj.lat, lon:siteAdj.lon, rot:siteAdj.rot, scale:siteAdj.scale};
  out.siteCentroid = {lat:siteLatLngs.reduce((s,p)=>s+p.lat,0)/siteLatLngs.length, lon:siteLatLngs.reduce((s,p)=>s+p.lon,0)/siteLatLngs.length};

  const t0 = performance.now();
  await generateBand();
  out.genSec = (performance.now()-t0)/1000;
  out.bandProg = document.getElementById('bandProg').textContent;
  out.bandResultText = document.getElementById('bandResult').innerText;
  out.bandResultHTML = document.getElementById('bandResult').innerHTML;

  // 帯の側(赤/シアン)ごとの記録。foot/crest は B2 以降の実装でだけ存在する（無ければ null）
  const side = (o) => o ? {base:{lat:o.base.lat,lon:o.base.lon}, reach:{lat:o.reach.lat,lon:o.reach.lon},
                           H:(o.H==null?null:o.H), twoH:(o.twoH==null?null:o.twoH), foot:ll(o.foot), crest:ll(o.crest)} : null;
  const snap = (st,i) => ({i, red: st.base ? side({base:st.base,reach:st.reach,H:st.H,twoH:st.twoH,foot:st.foot,crest:st.crest}) : null,
                              cyan: st.cyan ? side(st.cyan) : null,
                              startLL:{lat:st.startLL.lat,lon:st.startLL.lon}, endLL:{lat:st.endLL.lat,lon:st.endLL.lon},
                              nSamples: st.samples ? st.samples.length : null});
  out.strips = BAND_STRIPS.map(snap);

  const chartState = () => {
    const c = getCliff();
    const prog = document.getElementById('secProg').textContent;
    const verdict = document.getElementById('verdict');
    const hasTwoHMarker = cliffLayer.getLayers().some(l => (typeof L.CircleMarker!=='undefined') && (l instanceof L.CircleMarker));
    const base = {status: autoDet && autoDet.status, fromBand: !!(autoDet && autoDet.fromBand), cliffMode, nPicks: picks.length,
                  secProg: prog, verdictClass: verdict.className, verdictHead: verdict.innerText.slice(0,40), hasTwoHMarker,
                  shortWarnBand: verdict.innerText.indexOf('崖が敷地の内側へさらに続く可能性')>=0,
                  shortWarnLine: verdict.innerText.indexOf('測線不足の可能性')>=0};
    if(!c) return Object.assign({ok:false}, base);
    const ang = angleOf(c);
    // 2H点（単位2が使う。いまの実装＝twoHSign/twoHDir 経由の点）
    const twoH = out.mul*c.H, brng = twoHDir(c), endP = destination(c.bottom,brng,twoH);
    return Object.assign({ok:true, H:c.H, foot:ll(c.bottom), crest:ll(c.top), ang, isCliff:isCliffPair(c,ang),
                          end2H:{lat:endP.lat,lon:endP.lon}, d2:c.bottom.dist+twoHSign(c.bottom,c.top)*twoH,
                          n:SAMPLES.length, curStrip}, base);
  };

  const idx = BAND_STRIPS.map((s,i)=>i).filter(i=>BAND_STRIPS[i].base||BAND_STRIPS[i].cyan);
  out.fresh = [];
  for(const i of idx){
    await showStripSection(i);
    out.fresh.push({i, chart: chartState(), strip: snap(BAND_STRIPS[i], i)});
  }

  // ---- 復元経路（保存呼び出し＝共有URLの復元と同じ buildSharedBand → 再サンプリング） ----
  const savedRaw = localStorage.getItem(bandAutoKey());
  const saved = savedRaw ? JSON.parse(savedRaw) : null;
  out.saved = saved ? {nL:(saved.L||[]).length, nL2:(saved.L2||[]).length,
                       elemLensL:[...new Set((saved.L||[]).map(a=>a.length))], elemLensL2:[...new Set((saved.L2||[]).map(a=>a.length))],
                       L:saved.L, L2:saved.L2} : null;
  if(saved){
    clearBand();
    out.restored_ok = loadBandAuto();
    out.restoredBandResultText = document.getElementById('bandResult').innerText;
    out.restored = [];
    if(out.restored_ok){
      for(let j=0;j<BAND_STRIPS.length;j++){
        await showStripSection(j);
        const st = BAND_STRIPS[j];
        out.restored.push({j, kind: st.base ? 'red' : 'cyan', chart: chartState(), strip: snap(st, j)});
      }
    }
  }
  return out;
}
"""

# 共有URL互換の確認用（新しいページで #d= を開いた直後の状態を取る）
JS_SHARED_STATE = r"""
async () => {
  const t0 = performance.now();
  while(performance.now()-t0 < 60000){
    if(BAND_STRIPS.length>0 && curStrip>=0 && SAMPLES.length>2 && picks.length>=0 && document.getElementById('secProg').textContent.indexOf('断面 #')>=0) break;
    await new Promise(r=>setTimeout(r,300));
  }
  await new Promise(r=>setTimeout(r,800));
  const c = getCliff();
  const nPoly = bandLayer.getLayers().filter(l => (typeof L.Polygon!=='undefined') && (l instanceof L.Polygon) && !(l instanceof L.Rectangle)).length;
  return {nStrips: BAND_STRIPS.length, nRed: BAND_STRIPS.filter(s=>s.base).length, nCyan: BAND_STRIPS.filter(s=>s.cyan).length,
          nPoly, curStrip, nPicks: picks.length, fromBand: !!(autoDet && autoDet.fromBand), status: autoDet && autoDet.status,
          H: c ? c.H : null, foot: c ? {lat:c.bottom.lat, lon:c.bottom.lon, elev:c.bottom.elev} : null,
          crest: c ? {lat:c.top.lat, lon:c.top.lon, elev:c.top.elev} : null,
          secProg: document.getElementById('secProg').textContent,
          bandResultText: document.getElementById('bandResult').innerText,
          view: !!VIEW};
}
"""

# 純関数の自己テスト（単位1で足した関数。無いコード＝単位1より前では null を返してスキップ）
JS_UNIT_TESTS = r"""
() => {
  if(typeof stripCliff!=='function' || typeof bandLine!=='function' || typeof parseBandLine!=='function') return null;
  const S = e => ({elev:e, lat:0, lon:0, dist:0});
  const out = {};
  out.redOnly = stripCliff({base:{}, foot:S(1), crest:S(3)});
  out.cyanOnly = stripCliff({cyan:{foot:S(1), crest:S(3)}});
  out.both = stripCliff({base:{}, foot:S(1), crest:S(3), cyan:{foot:S(0), crest:S(5)}});
  out.none = stripCliff({cyan:{base:{}}});
  out.restoredUnresolved = stripCliff({base:{}, footLL:{lat:0,lon:0}, crestLL:{lat:0,lon:0}});
  out.line8 = bandLine({base:{lat:1.1234567,lon:2.1234567}, reach:{lat:3.1234567,lon:4.1234567}, footLL:{lat:5.1234567,lon:6.1234567}, crestLL:{lat:7.1234567,lon:8.1234567}});
  out.line8FromSamples = bandLine({base:{lat:1,lon:2}, reach:{lat:3,lon:4}, foot:{lat:5,lon:6,elev:1}, crest:{lat:7,lon:8,elev:2}});
  out.line4 = bandLine({base:{lat:1,lon:2}, reach:{lat:3,lon:4}});
  out.parse8 = parseBandLine(out.line8);
  out.parse4 = parseBandLine([1,2,3,4]);
  // 復元した断面を共有し直す時は URL から読んだ座標(footLL/crestLL)を優先（吸着したサンプルの座標だと受け渡しのたびにずれる）
  out.linePrecedence = bandLine({base:{lat:1,lon:2}, reach:{lat:3,lon:4}, footLL:{lat:5,lon:6}, crestLL:{lat:7,lon:8},
                                 foot:{lat:50,lon:60,elev:1}, crest:{lat:70,lon:80,elev:2}});
  // 座標→最近傍サンプルへの吸着（resolveStripCliffSamples）。点間隔0.5mの合成断面で、近い座標は吸着・遠い座標／逆転は不採用
  const lonStep = 0.5/(111320*Math.cos(35*Math.PI/180));
  const samples = [...Array(10).keys()].map(i => ({dist:i*0.5, lat:35, lon:139+i*lonStep, elev:i}));
  const near = {samples, footLL:{lat:35,lon:139+1*lonStep+0.0000005}, crestLL:{lat:35,lon:139+8*lonStep}};
  resolveStripCliffSamples(near);
  out.resolveNear = {foot: near.foot ? near.foot.elev : null, crest: near.crest ? near.crest.elev : null};
  const far = {samples, footLL:{lat:35.001,lon:139+lonStep}, crestLL:{lat:35,lon:139+8*lonStep}};   // 約111m離れた崖下端
  resolveStripCliffSamples(far);
  out.resolveFar = {foot: far.foot ? 1 : 0, crest: far.crest ? 1 : 0};
  const inv = {samples, footLL:{lat:35,lon:139+8*lonStep}, crestLL:{lat:35,lon:139+1*lonStep}};     // 上端が下端より低い
  resolveStripCliffSamples(inv);
  out.resolveInverted = {foot: inv.foot ? 1 : 0, crest: inv.crest ? 1 : 0};
  const cy = {samples, cyan:{footLL:{lat:35,lon:139+1*lonStep}, crestLL:{lat:35,lon:139+8*lonStep}}};   // シアンは strip.cyan に書き戻す
  resolveStripCliffSamples(cy);
  out.resolveCyan = {foot: cy.cyan.foot ? cy.cyan.foot.elev : null, crest: cy.cyan.crest ? cy.cyan.crest.elev : null, stripLevel: cy.foot ? 1 : 0};
  // B3: 『がけ該当』の判定式 isCliffPair（自動判定＝H>閾値だけ／手動＝Hと平均勾配の両方）
  const keep = {cm: cliffMode, ad: autoDet};
  const c = {H:22.8};
  cliffMode='auto';   autoDet={status:'ok'};    out.pairAutoLowAng = isCliffPair(c, 29.9);
  autoDet={status:'short'};                     out.pairAutoShort = isCliffPair(c, 29.9);
  autoDet={status:'none'};                      out.pairAutoNone = isCliffPair(c, 29.9);
  autoDet=null;                                 out.pairAutoNull = isCliffPair(c, 29.9);
  autoDet={status:'ok'};                        out.pairAutoSmallH = isCliffPair({H:1.5}, 45);
  cliffMode='manual'; autoDet={status:'ok'};    out.pairManualLow = isCliffPair(c, 29.9);
                                                out.pairManualHigh = isCliffPair(c, 30.5);
  cliffMode = keep.cm; autoDet = keep.ad;
  return out;
}
"""


# 帯の断面を開いた状態での操作（共有URLで開いたページ上で実行）。「自動判定に戻す」＝resetToAuto()・判定パラメータの変更・断面の連続切替
JS_UI_FLOWS = r"""
async () => {
  const sleep = ms => new Promise(r=>setTimeout(r,ms));
  const t0 = performance.now();
  while(performance.now()-t0 < 60000){
    if(BAND_STRIPS.length>0 && curStrip>=0 && SAMPLES.length>2 && document.getElementById('secProg').textContent.indexOf('断面 #')>=0) break;
    await sleep(300);
  }
  await sleep(800);
  const st = () => { const c=getCliff();
    return {curStrip, fromBand: !!(autoDet&&autoDet.fromBand), cliffMode, nPicks: picks.length,
            foot: c?{elev:c.bottom.elev, dist:c.bottom.dist}:null, crest: c?{elev:c.top.elev, dist:c.top.dist}:null, H: c?c.H:null,
            samplesIsStrip: curStrip>=0 && !!BAND_STRIPS[curStrip] && BAND_STRIPS[curStrip].samples===SAMPLES,
            secProg: document.getElementById('secProg').textContent}; };
  const setParam = (id, v) => { const el=document.getElementById(id); el.value=v; el.dispatchEvent(new Event('input')); };
  const out = {initial: st()};
  if(typeof resetToAuto!=='function') return out;
  const mk = i => ({dist:SAMPLES[i].dist, elev:SAMPLES[i].elev, lat:SAMPLES[i].lat, lon:SAMPLES[i].lon});
  picks = [mk(10), mk(60)]; cliffMode = 'manual'; drawPicks(); updateReadout(); drawCliff(); recompute();   // 人が手動で2点を選んだ状態
  out.manual = st();
  resetToAuto(); out.afterReset = st();
  const keepWin = document.getElementById('pWin').value, keepAng = document.getElementById('pAng').value;
  setParam('pWin','4'); out.afterWin = st();
  setParam('pAng','25'); out.afterAng = st();
  setParam('pWin',keepWin); setParam('pAng',keepAng);
  if(BAND_STRIPS.length>=6){   // 取得待ちが重なる連続切替（←→キーの連打相当）。最後に選んだ断面だけを描くこと
    await Promise.all([showStripSection(3), showStripSection(4), showStripSection(5)]); await sleep(1500);
    out.rapid1 = st();
    const sc = stripCliff(BAND_STRIPS[5]);
    out.rapid1Exp = sc ? {foot:{elev:sc.foot.elev, dist:sc.foot.dist}, crest:{elev:sc.crest.elev, dist:sc.crest.dist}} : null;
  }
  if(BAND_STRIPS.length>=21){
    await Promise.all([showStripSection(20), showStripSection(2)]); await sleep(1500);
    out.rapid2 = st();
  }
  return out;
}
"""


def collect(root, site, port, headless=True):
    """ブラウザで1物件分を計測して dict を返す。"""
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        br = p.chromium.launch(headless=headless, channel="chrome")
        try:
            ctx = br.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            logs = []
            page.on("console", lambda m: logs.append(f"[{m.type}] {m.text}") if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))
            dialogs = []
            page.on("dialog", lambda d: (dialogs.append(d.message[:120]), d.accept()))
            base_url = f"http://127.0.0.1:{port}/index.html"
            page.goto(base_url, wait_until="load")
            page.wait_for_timeout(1500)
            page.evaluate("()=>{ try{localStorage.clear();}catch(e){} }")
            page.reload(wait_until="load"); page.wait_for_timeout(1500)
            res = page.evaluate(JS_COLLECT, site)
            res["console"] = [l for l in logs if "404" not in l][:30]
            res["dialogs"] = dialogs[:10]
            res["unitTests"] = page.evaluate(JS_UNIT_TESTS)

            def shared_url(L, L2):
                st = {"site": site,
                      "s": [res["siteAdj"]["lat"], res["siteAdj"]["lon"], res["siteAdj"]["rot"], res["siteAdj"]["scale"]],
                      "p": [res["params"][k] for k in ("pH", "pAng", "pMul", "pWin", "pExcl", "p10", "pStep")],
                      "L": L, "g": 1}
                if L2: st["L2"] = L2
                return base_url + "#d=" + quote(json.dumps(st, separators=(",", ":")))

            def open_shared(L, L2, script=JS_SHARED_STATE):
                """L/L2 を焼き込んだ共有URL(#d=)を新しいページで開き、代表断面が出るまで待って script の結果を返す。"""
                pg = ctx.new_page()
                pg.on("dialog", lambda d: d.accept())
                errs = []
                pg.on("pageerror", lambda e: errs.append(str(e)))
                try:
                    pg.goto(shared_url(L, L2), wait_until="load")
                    r = pg.evaluate(script)
                finally:
                    pg.close()
                r["pageerrors"] = errs[:5]
                return r

            # ---- 共有URL互換①：アプリ自身が保存した L/L2 を、旧4要素／新8要素にして開く ----
            res["urlCompat"] = {}
            saved = res.get("saved")
            if saved and (saved.get("L") or saved.get("L2")):
                for label, four in (("old4", True), ("new8", False)):
                    cut = (lambda arr: [a[:4] for a in arr]) if four else (lambda arr: arr)
                    res["urlCompat"][label] = open_shared(cut(saved.get("L") or []), cut(saved.get("L2") or []) or None)

            # ---- 帯の断面を開いた状態での操作：新8要素のURL（帯の崖を表示）と旧4要素のURL（従来の自動判定）の両方 ----
            res["uiFlows"] = {}
            if saved and (saved.get("L") or saved.get("L2")):
                L_, L2_ = saved.get("L") or [], saved.get("L2") or None
                res["uiFlows"]["new8"] = open_shared(L_, L2_, JS_UI_FLOWS)
                res["uiFlows"]["old4"] = open_shared([a[:4] for a in L_], [a[:4] for a in L2_] if L2_ else None, JS_UI_FLOWS)

            # ---- 共有URL互換②：生成直後の foot/crest から8要素を『検査側で』組み立てて開く（保存対象外の単独検出＝赤も含む）。
            #      アプリの書式（bandLine）に頼らず検査側で書式を持つ＝書式の取り違えを検出できる。
            #      あわせて崖の座標が線から大きく外れた壊れたURLでも落ちず、従来の自動判定へ戻ること。
            res["urlSynthetic"] = {}
            f6 = lambda x: round(x, 6)

            def perp_offset_deg(strip, meters=100.0):
                """断面線(startLL→endLL)に直交する向きへ meters ずらす量(緯度経度の度)。線の上に乗らない＝どのサンプルにも吸着できない崖座標を作る
                （線に沿ってずらすと、断面線を延ばして吸着してしまう＝それは壊れたURLではなく『遠い所に崖があるURL』）"""
                lat0 = strip["startLL"]["lat"]
                e = (strip["endLL"]["lon"] - strip["startLL"]["lon"]) * math.cos(math.radians(lat0))
                n = strip["endLL"]["lat"] - strip["startLL"]["lat"]
                length = math.hypot(e, n) or 1.0
                pe, pn = -n / length, e / length
                return pn * meters / 111320.0, pe * meters / (111320.0 * math.cos(math.radians(lat0)))

            for side in ("red", "cyan"):
                items = [(s, s[side]) for s in res["strips"] if s.get(side) and s[side].get("foot") and s[side].get("crest")]
                if not items: continue

                def line(sd, dlat=0.0, dlon=0.0):
                    return [f6(sd["base"]["lat"]), f6(sd["base"]["lon"]), f6(sd["reach"]["lat"]), f6(sd["reach"]["lon"]),
                            f6(sd["foot"]["lat"] + dlat), f6(sd["foot"]["lon"] + dlon), f6(sd["crest"]["lat"] + dlat), f6(sd["crest"]["lon"] + dlon)]
                rep_idx = len(items) // 2          # selectRepresentative() が開く断面（真ん中）
                exp = items[rep_idx][1]
                for label in ("ok", "tampered"):
                    dlat, dlon = perp_offset_deg(items[rep_idx][0]) if label == "tampered" else (0.0, 0.0)
                    lines = [line(sd, dlat, dlon) if i == rep_idx else line(sd) for i, (_, sd) in enumerate(items)]
                    r = open_shared(lines if side == "red" else [], lines if side == "cyan" else None)
                    r.update({"n": len(items), "repIndex": rep_idx,
                              "expected": {"foot": exp["foot"], "crest": exp["crest"], "H": exp["crest"]["elev"] - exp["foot"]["elev"]}})
                    res["urlSynthetic"][f"{side}:{label}"] = r
            return res
        finally:
            br.close()


# ======================================================================
# 幾何ヘルパー（アプリの haversine / 平面近似とは独立に書く＝突合の独立性）
# ======================================================================
R_EARTH = 6371000.0


def hv(a, b):
    f1, f2 = math.radians(a["lat"]), math.radians(b["lat"])
    dl = math.radians(b["lon"] - a["lon"]); dp = f2 - f1
    s = math.sin(dp / 2) ** 2 + math.cos(f1) * math.cos(f2) * math.sin(dl / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(s))


def to_en(p, o):
    """原点 o からの東・北メートル（等距円筒近似。数十m〜百m規模なら誤差は cm 級）"""
    return ((p["lon"] - o["lon"]) * math.cos(math.radians(o["lat"])) * (math.pi / 180) * R_EARTH,
            (p["lat"] - o["lat"]) * (math.pi / 180) * R_EARTH)


def theoretical_reach(strip, side, mul, centroid):
    """崖下端 foot から、断面線に沿って土地(敷地重心)のある側へ mul*H だけ進んだ点との距離を返す。
    断面線の向きは startLL→endLL。土地の側は『foot→敷地重心』と断面線の内積の符号で決める
    （コード側の intoSign には頼らない）。"""
    foot = side["foot"]
    if not foot: return None
    o = foot
    s0, s1 = to_en(strip["startLL"], o), to_en(strip["endLL"], o)
    dx, dy = s1[0] - s0[0], s1[1] - s0[1]
    L = math.hypot(dx, dy) or 1.0
    dx, dy = dx / L, dy / L
    ce = to_en(centroid, o)
    sgn = 1.0 if (ce[0] * dx + ce[1] * dy) >= 0 else -1.0
    T = mul * (side["crest"]["elev"] - foot["elev"])
    px, py = sgn * dx * T, sgn * dy * T
    r = to_en(side["reach"], o)
    return math.hypot(r[0] - px, r[1] - py), T


def parse_usable(text):
    """bandResult の本文から『使用可能 約N㎡』の N を取る。"""
    import re
    m = re.search(r"使用可能[^：]*：\s*約\s*([\d,]+)\s*㎡", text or "")
    return int(m.group(1).replace(",", "")) if m else None


# ======================================================================
# 検査（1つの検査は 失敗の断面リスト を返す。単位2の検査はここに足す）
# ======================================================================
class Report:
    def __init__(self):
        self.lines = []
        self.fails = []   # (検査名, 件数, 断面一覧)

    def say(self, s=""):
        self.lines.append(s); print(s)

    def check(self, name, total, bad, note=""):
        """bad: 失敗した断面の識別子リスト。total: 検査対象の本数。"""
        ok = max(0, total - len(bad))   # 1件の検査に失敗理由が複数並ぶ場合に負にならないよう下限0
        mark = "OK " if not bad else "NG "
        extra = f"  {note}" if note else ""
        self.say(f"  [{mark}] {name}: {ok}/{total}{extra}" + ("" if not bad else f"  失敗={bad[:20]}"))
        if bad: self.fails.append((name, len(bad), bad[:20]))


def sides_of(strip):
    out = []
    if strip.get("red"): out.append(("red", strip["red"]))
    if strip.get("cyan"): out.append(("cyan", strip["cyan"]))
    return out


def check_b4(rep, d, baseline):
    """単位0（B4）: 2Hの起点は両側とも崖下端。"""
    rep.say("== 単位0 (B4): 帯の2H起点＝崖下端 ==")
    mul = d["mul"]
    cen = d["siteCentroid"]
    for kind in ("red", "cyan"):
        rows = [(s["i"], s, s[kind]) for s in d["strips"] if s.get(kind)]
        if not rows:
            rep.say(f"  [{kind}] 検出なし"); continue
        have_foot = [r for r in rows if r[2].get("foot")]
        rep.say(f"  [{kind}] {len(rows)}本（foot/crest 保存あり {len(have_foot)}本）")
        if have_foot:
            bad_base = [i for i, st, sd in have_foot if hv(sd["base"], sd["foot"]) > TOL_BASE_FOOT_M]
            rep.check(f"{kind}: 崖ヘリ線(base)が崖下端(foot)そのもの(<{TOL_BASE_FOOT_M}m)", len(have_foot), bad_base)
            gaps = []
            bad_reach = []
            for i, st, sd in have_foot:
                r = theoretical_reach(st, sd, mul, cen)
                gaps.append((r[0], i))
                if r[0] >= TOL_REACH_M: bad_reach.append((i, round(r[0], 2)))
            mx = max(gaps)
            rep.check(f"{kind}: reach と『崖下端から土地側へ2H』の理論点の距離 <{TOL_REACH_M}m", len(have_foot), bad_reach,
                      f"max={mx[0]:.3f}m(断面{mx[1]})")
            bad_t = [i for i, st, sd in have_foot if abs(sd["twoH"] - mul * (sd["crest"]["elev"] - sd["foot"]["elev"])) > 1e-6]
            rep.check(f"{kind}: twoH = 倍率×(crest-foot標高差)", len(have_foot), bad_t)
        else:
            rep.say("    ※ このコードは foot/crest を保存していない(B2前)ので理論点との直接比較は不可。baseline 比較で見る")
    if baseline:
        rep.say("  --- 修正前(baseline)との比較 ---")
        bs = {s["i"]: s for s in baseline["strips"]}
        for kind in ("red", "cyan"):
            rows = [(s["i"], s, bs.get(s["i"])) for s in d["strips"] if s.get(kind)]
            if not rows: continue
            miss = [i for i, s, b in rows if not b or not b.get(kind)]
            rep.check(f"{kind}: 修正前と同じ断面で検出されている", len(rows), miss)
            rows = [r for r in rows if r[2] and r[2].get(kind)]
            if kind == "red":
                bad = [(i, round(hv(s["red"]["reach"], b["red"]["reach"]), 3)) for i, s, b in rows
                       if hv(s["red"]["reach"], b["red"]["reach"]) >= TOL_VEC_M or hv(s["red"]["base"], b["red"]["base"]) >= TOL_VEC_M]
                mx = max((hv(s["red"]["reach"], b["red"]["reach"]) for i, s, b in rows), default=0)
                rep.check(f"red: reach/base が修正前と不変(<{TOL_VEC_M}m)", len(rows), bad, f"max差={mx:.4f}m")
            else:
                bad_vec, moves = [], []
                for i, s, b in rows:
                    o = b["cyan"]["base"]
                    nb, nr = to_en(s["cyan"]["base"], o), to_en(s["cyan"]["reach"], o)
                    ob, orr = (0.0, 0.0), to_en(b["cyan"]["reach"], o)
                    v_new = (nr[0] - nb[0], nr[1] - nb[1]); v_old = (orr[0] - ob[0], orr[1] - ob[1])
                    dv = math.hypot(v_new[0] - v_old[0], v_new[1] - v_old[1])
                    if dv >= TOL_VEC_M: bad_vec.append((i, round(dv, 3)))
                    moves.append(hv(s["cyan"]["base"], b["cyan"]["base"]))
                rep.check(f"cyan: 2Hベクトル(base→reach)が修正前と不変(<{TOL_VEC_M}m)＝帯が外側へ平行移動しただけ", len(rows), bad_vec)
                if moves:
                    ms = sorted(moves)
                    rep.say(f"    base の移動量（修正前の上端→崖下端の水平距離）: min={ms[0]:.1f}m 中央={ms[len(ms)//2]:.1f}m max={ms[-1]:.1f}m")
                hb = [(i, b["cyan"]["H"], s["cyan"]["H"]) for i, s, b in rows if abs((s["cyan"]["H"] or 0) - (b["cyan"]["H"] or 0)) > 1e-6]
                rep.check("cyan: H が修正前と不変", len(rows), [x[0] for x in hb])
        ub, ua = parse_usable(baseline.get("bandResultText")), parse_usable(d.get("bandResultText"))
        if ub is None or ua is None:
            rep.say("  セル集計『使用可』: 帯が成立しない(検出が各色2本未満)ため集計なし")
        else:
            rep.say(f"  セル集計『使用可』: 修正前 {ub} ㎡ → 修正後 {ua} ㎡（{ua-ub:+d} ㎡）")
            if any(s.get("cyan") for s in d["strips"]):
                rep.check("cyan がある物件で『使用可』面積が修正前より増える", 1, [] if ua > ub else ["使用可が増えていない"])
    else:
        rep.say(f"  セル集計『使用可』: {parse_usable(d.get('bandResultText'))} ㎡（baseline 未指定のため比較なし）")


def check_b2_b3(rep, label, rows, orig_by_pos=None):
    """単位1（B2・B3）。rows: [{key, chart, strip(side dict の foot/crest を持つ)}]"""
    rep.say(f"== 単位1 (B2/B3): {label} ==")
    n = len(rows)
    if not n:
        rep.say("  対象なし"); return
    not_ok = [r["key"] for r in rows if not r["chart"]["ok"]]
    rep.check("チャートに崖が出る(picks 2点)", n, not_ok)
    rs = [r for r in rows if r["chart"]["ok"]]
    nf = [r["key"] for r in rs if not r["side"] or not r["side"].get("foot") or not r["side"].get("crest")]
    rep.check("帯の strip が foot/crest を持つ", len(rs), nf)
    rs2 = [r for r in rs if r["side"] and r["side"].get("foot") and r["side"].get("crest")]
    gf = [(r["key"], round(hv(r["chart"]["foot"], r["side"]["foot"]), 3)) for r in rs2 if hv(r["chart"]["foot"], r["side"]["foot"]) >= TOL_PICK_M]
    gc = [(r["key"], round(hv(r["chart"]["crest"], r["side"]["crest"]), 3)) for r in rs2 if hv(r["chart"]["crest"], r["side"]["crest"]) >= TOL_PICK_M]
    mxf = max((hv(r["chart"]["foot"], r["side"]["foot"]) for r in rs2), default=0)
    mxc = max((hv(r["chart"]["crest"], r["side"]["crest"]) for r in rs2), default=0)
    rep.check(f"picks の崖下端が帯の foot と一致(<{TOL_PICK_M}m)", len(rs2), gf, f"max={mxf:.4f}m")
    rep.check(f"picks の崖上端が帯の crest と一致(<{TOL_PICK_M}m)", len(rs2), gc, f"max={mxc:.4f}m")
    dh = [(r["key"], round(r["chart"]["H"] - (r["side"]["crest"]["elev"] - r["side"]["foot"]["elev"]), 4)) for r in rs2
          if abs(r["chart"]["H"] - (r["side"]["crest"]["elev"] - r["side"]["foot"]["elev"])) > TOL_H]
    rep.check("チャートの H が帯の crest-foot と一致(差0)", len(rs2), dh)
    bh = [(r["key"], round(r["chart"]["H"] - r["side"]["H"], 4)) for r in rs2 if r["side"].get("H") is not None and abs(r["chart"]["H"] - r["side"]["H"]) > TOL_H]
    nb = sum(1 for r in rs2 if r["side"].get("H") is not None)
    if nb: rep.check("チャートの H が帯が記録した H と一致(差0)", nb, bh)
    rep.check("autoDet.fromBand（帯の判定を表示している）", len(rs), [r["key"] for r in rs if not r["chart"]["fromBand"]])
    rep.check("isCliffPair() が true（がけ該当）", len(rs), [r["key"] for r in rs if not r["chart"]["isCliff"]])
    rep.check("readout が『該当の可能性』(verdict danger)", len(rs), [r["key"] for r in rs if "danger" not in r["chart"]["verdictClass"]])
    rep.check("地図に2H到達点マーカーが出る", len(rs), [r["key"] for r in rs if not r["chart"]["hasTwoHMarker"]])
    # 帯の検出が『崖の最高部が点列の端に達した(short)』の断面は、測線不足ではなく『崖が敷地の内側へさらに続く可能性』を出す
    nshort = sum(1 for r in rs if r["chart"]["status"] == "short")
    badw = [r["key"] for r in rs if (r["chart"]["status"] == "short") != r["chart"]["shortWarnBand"] or r["chart"]["shortWarnLine"]]
    rep.check("short の断面だけに『崖が敷地の内側へさらに続く可能性』の警告が出る（『測線不足』は出ない）", len(rs), badw, f"short={nshort}本")
    if orig_by_pos is not None:
        # 復元: 最初に生成した時の foot/crest（座標の丸め＋最近傍サンプルへの吸着で多少ずれる）と比べる
        pf, pc, ph = [], [], []
        mpf = mpc = mph = 0.0
        for r in rs2:
            o = orig_by_pos.get(r["key"])
            if not o: continue
            a, b = hv(r["chart"]["foot"], o["foot"]), hv(r["chart"]["crest"], o["crest"])
            hh = abs(r["chart"]["H"] - (o["crest"]["elev"] - o["foot"]["elev"]))
            mpf, mpc, mph = max(mpf, a), max(mpc, b), max(mph, hh)
            if a >= TOL_RESTORE_POS_M: pf.append((r["key"], round(a, 2)))
            if b >= TOL_RESTORE_POS_M: pc.append((r["key"], round(b, 2)))
            if hh >= TOL_RESTORE_H: ph.append((r["key"], round(hh, 2)))
        rep.check(f"復元した崖下端が生成時の foot と近い(<{TOL_RESTORE_POS_M}m)", len(rs2), pf, f"max={mpf:.2f}m")
        rep.check(f"復元した崖上端が生成時の crest と近い(<{TOL_RESTORE_POS_M}m)", len(rs2), pc, f"max={mpc:.2f}m")
        rep.check(f"復元した H が生成時の H と近い(<{TOL_RESTORE_H}m)", len(rs2), ph, f"max={mph:.2f}m")


def check_url_compat(rep, d):
    rep.say("== 共有URL互換（applyShared 経路で #d= を開く） ==")
    uc = d.get("urlCompat") or {}
    if not uc:
        rep.say("  保存データが無く未確認"); return
    want = len(d["restored"]) if d.get("restored") else None
    for label, name in (("old4", "旧4要素のURL"), ("new8", "新8要素のURL")):
        r = uc.get(label)
        if not r:
            rep.fails.append((f"URL互換 {name}: 計測できず", 1, [label])); rep.say(f"  [NG ] {name}: 計測できず"); continue
        rep.say(f"  {name}: 帯{r['nStrips']}本(赤{r['nRed']}/シアン{r['nCyan']})・帯ポリゴン{r['nPoly']}個・代表断面#{r['curStrip']+1 if r['curStrip']>=0 else '-'}"
                f" picks={r['nPicks']} fromBand={r['fromBand']} H={r['H']} 使用可={parse_usable(r['bandResultText'])}㎡")
        bad = []
        if want is not None and r["nStrips"] != want: bad.append(f"本数{r['nStrips']}≠{want}")
        if r["nPoly"] < 1: bad.append("帯ポリゴンなし")
        if r["nPicks"] != 2: bad.append("代表断面に崖が出ない")
        if r["pageerrors"]: bad.append(f"pageerror {r['pageerrors']}")
        if label == "old4" and r["fromBand"]: bad.append("4要素なのに fromBand")
        if label == "new8" and not r["fromBand"]: bad.append("8要素なのに fromBand でない")
        rep.check(f"{name}で帯が描かれ代表断面に崖が出る", 1, bad)
    a, b = parse_usable(uc.get("old4", {}).get("bandResultText")), parse_usable(uc.get("new8", {}).get("bandResultText"))
    rep.check("旧4要素と新8要素で帯の形(使用可面積)が同じ", 1, [] if (a is not None and a == b) else [f"{a} vs {b}"])


def check_url_synthetic(rep, d):
    """検査側で組み立てた8要素URL（赤の単独検出も含む）を開く。壊れた崖座標のURLは従来の自動判定へ戻ること。"""
    rep.say("== 共有URL（検査側で組み立てた8要素。保存対象外の単独検出＝赤を含む） ==")
    us = d.get("urlSynthetic") or {}
    if not us:
        rep.say("  対象なし（foot/crest を持つ帯が無い）"); return
    for key, r in us.items():
        side, label = key.split(":")
        exp = r["expected"]
        rep.say(f"  {key}: 帯{r['nStrips']}本 代表断面#{r['curStrip']+1 if r['curStrip']>=0 else '-'}(期待#{r['repIndex']+1}) picks={r['nPicks']} fromBand={r['fromBand']} H={r['H']}"
                f"（生成時 H={exp['H']:.1f}）")
        bad = []
        if r["pageerrors"]: bad.append(f"pageerror {r['pageerrors']}")
        if r["nStrips"] != r["n"]: bad.append(f"本数{r['nStrips']}≠{r['n']}")
        if label == "ok":
            if r["nPicks"] != 2: bad.append("代表断面に崖が出ない")
            if r["curStrip"] != r["repIndex"]: bad.append(f"代表断面#{r['curStrip']+1}≠#{r['repIndex']+1}")
            if not r["fromBand"]: bad.append("fromBand でない")
            if r["foot"] and hv(r["foot"], exp["foot"]) >= TOL_RESTORE_POS_M: bad.append(f"崖下端が{hv(r['foot'], exp['foot']):.2f}m ずれ")
            if r["crest"] and hv(r["crest"], exp["crest"]) >= TOL_RESTORE_POS_M: bad.append(f"崖上端が{hv(r['crest'], exp['crest']):.2f}m ずれ")
            if r["H"] is not None and abs(r["H"] - exp["H"]) >= TOL_RESTORE_H: bad.append(f"H差 {r['H'] - exp['H']:+.2f}m")
            rep.check(f"{side}: 8要素URLを開くと帯の崖(foot/crest)が復元される", 1, bad)
        else:
            # 従来の自動判定(runAuto＝その線の全区間を判定)へ戻るだけなので、崖が見つかるか(picks)はその線次第。
            # ここで見るのは『落ちない・帯の崖として扱わない・代表断面が開く』こと
            if r["fromBand"]: bad.append("壊れた崖座標なのに fromBand")
            if r["curStrip"] != r["repIndex"]: bad.append(f"代表断面#{r['curStrip']+1}≠#{r['repIndex']+1}")
            rep.check(f"{side}: 崖座標が線から外れたURLでも落ちず従来の自動判定に戻る", 1, bad)


def check_ui_flows(rep, d):
    """帯の断面を開いた状態での操作が、帯の崖のまま／従来どおりに動くこと（resetToAuto・判定パラメータ変更・断面の連続切替）。"""
    rep.say("== 帯の断面を開いた状態での操作（自動判定に戻す・判定パラメータ変更・断面の連続切替） ==")
    uf = d.get("uiFlows") or {}
    n8, o4 = uf.get("new8"), uf.get("old4")
    if not n8 or "afterReset" not in n8:
        rep.say("  保存データが無い／関数が無い(単位1より前のコード)ため対象外"); return
    same = lambda a, b: a["foot"] == b["foot"] and a["crest"] == b["crest"] and a["H"] == b["H"]
    i0 = n8["initial"]
    cases = [
        ("新8要素のURL: 代表断面が帯の崖(fromBand)で開く", i0["fromBand"] and i0["nPicks"] == 2),
        ("手動指定へ切り替えると cliffMode=manual", n8["manual"]["cliffMode"] == "manual"),
        ("resetToAuto(): 帯の判定へ戻る(foot/crest/H が開いた時と同じ)", n8["afterReset"]["cliffMode"] == "auto" and n8["afterReset"]["fromBand"] and same(n8["afterReset"], i0)),
        ("判定窓(pWin)を変えても帯の崖のまま(foot/crest/H不変)", n8["afterWin"]["fromBand"] and same(n8["afterWin"], i0)),
        ("勾配しきい値(pAng)を変えても帯の崖のまま", n8["afterAng"]["fromBand"] and same(n8["afterAng"], i0)),
    ]
    if "rapid1" in n8:
        r, e = n8["rapid1"], n8.get("rapid1Exp")
        cases.append(("連続切替(#4→#5→#6): 最後に選んだ#6だけが描かれ SAMPLES と一致・picks が#6の foot/crest",
                      r["curStrip"] == 5 and r["samplesIsStrip"] and r["fromBand"] and "#6" in r["secProg"] and e is not None and r["foot"] == e["foot"] and r["crest"] == e["crest"]))
    if "rapid2" in n8:
        r = n8["rapid2"]
        cases.append(("連続切替(#21→#3): 最後に選んだ#3だけが描かれ SAMPLES と一致", r["curStrip"] == 2 and r["samplesIsStrip"] and r["fromBand"] and "#3" in r["secProg"]))
    if o4:
        cases += [
            ("旧4要素のURL: 代表断面は従来の自動判定(fromBandでない)で崖が出る", (not o4["initial"]["fromBand"]) and o4["initial"]["nPicks"] == 2),
            ("旧4要素のURL: resetToAuto() は従来の自動判定に戻る(H不変)", (not o4["afterReset"]["fromBand"]) and o4["afterReset"]["nPicks"] == 2 and o4["afterReset"]["H"] == o4["initial"]["H"]),
        ]
    errs = (n8.get("pageerrors") or []) + ((o4 or {}).get("pageerrors") or [])
    cases.append(("操作中に pageerror が出ない", not errs))
    rep.check("帯の断面を開いた状態での操作", len(cases), [name for name, ok in cases if not ok])


def check_unit_tests(rep, d):
    """単位1で足した純関数（stripCliff / bandLine / parseBandLine）の自己テスト。"""
    rep.say("== 単位1: 純関数の自己テスト ==")
    u = d.get("unitTests")
    if u is None:
        rep.say("  関数が無い(単位1より前のコード)ため対象外"); return
    kind = lambda x: None if x is None else (x["kind"], bool(x["both"]))
    ll = lambda lat, lon: {"lat": lat, "lon": lon}
    cases = [
        ("赤だけの断面→赤(both=false)", kind(u["redOnly"]) == ("red", False)),
        ("シアンだけの断面→シアン(both=false)", kind(u["cyanOnly"]) == ("cyan", False)),
        ("赤とシアン両方の断面→赤を優先(both=true)", kind(u["both"]) == ("red", True)),
        ("崖(foot/crest)を持たない断面→null", u["none"] is None),
        ("復元直後(座標のみ・サンプル未吸着)→null＝従来の自動判定へ", u["restoredUnresolved"] is None),
        ("bandLine: 座標(footLL/crestLL)ありは8要素・小数6桁", u["line8"] == [1.123457, 2.123457, 3.123457, 4.123457, 5.123457, 6.123457, 7.123457, 8.123457]),
        ("bandLine: サンプル(foot/crest)ありも8要素", u["line8FromSamples"] == [1, 2, 3, 4, 5, 6, 7, 8]),
        ("bandLine: 崖なしは4要素", u["line4"] == [1, 2, 3, 4]),
        ("parseBandLine: 8要素→footLL/crestLL", u["parse8"].get("footLL") == ll(5.123457, 6.123457) and u["parse8"].get("crestLL") == ll(7.123457, 8.123457)),
        ("parseBandLine: 4要素→base/reachのみ", u["parse4"].get("base") == ll(1, 2) and u["parse4"].get("reach") == ll(3, 4) and not u["parse4"].get("footLL")),
        ("bandLine: URLから読んだ座標(footLL/crestLL)を吸着サンプルより優先", u["linePrecedence"] == [1, 2, 3, 4, 5, 6, 7, 8]),
        ("吸着: 近い座標は最近傍サンプルへ（崖下端elev1・崖上端elev8）", u["resolveNear"] == {"foot": 1, "crest": 8}),
        ("吸着: 約111m離れた座標は不採用（foot/crestとも書かない＝従来の自動判定へ）", u["resolveFar"] == {"foot": 0, "crest": 0}),
        ("吸着: 上端が下端より低い座標は不採用", u["resolveInverted"] == {"foot": 0, "crest": 0}),
        ("吸着: シアンは strip.cyan に書き戻す", u["resolveCyan"] == {"foot": 1, "crest": 8, "stripLevel": 0}),
        ("isCliffPair: 自動判定は H だけで該当（H22.8m・平均勾配29.9°でも該当）", u["pairAutoLowAng"] is True and u["pairAutoShort"] is True),
        ("isCliffPair: 自動判定でも H が閾値以下なら非該当", u["pairAutoSmallH"] is False),
        ("isCliffPair: 判定結果なし(status none／autoDetなし)は従来式(H かつ 勾配)", u["pairAutoNone"] is False and u["pairAutoNull"] is False),
        ("isCliffPair: 手動指定は H かつ 平均勾配>30°（29.9°は非該当・30.5°は該当）", u["pairManualLow"] is False and u["pairManualHigh"] is True),
    ]
    rep.check("純関数の自己テスト", len(cases), [name for name, ok in cases if not ok])


def check_static_single_owner(rep, root):
    """B3の恒久化（漏れ検出）：『がけ該当』の判定式（H>しきい値 かつ 平均勾配>しきい値）を isCliffPair() 以外に書き写していないこと。
    index.html を静的に走査し、該当式の形（H>thH && ang>thA）が出てくる関数を全数列挙して、許可した部品だけであることを確かめる。
    （confidence() は信頼度ランクの算定で該当判定ではない＝平均勾配が30°付近なら『基準付近』になるのが正）"""
    import re
    rep.say("== 静的検査: 『がけ該当』の判定式が isCliffPair() に1本化されている ==")
    path = os.path.join(root, "index.html")
    allowed = {"isCliffPair", "confidence"}
    pat = re.compile(r"H\s*>\s*thH\s*&&\s*ang\s*>\s*thA")
    func = None
    hits = []
    for no, line in enumerate(open(path, encoding="utf-8").read().splitlines(), 1):
        m = re.match(r"(?:async\s+)?function\s+(\w+)\s*\(", line)
        if m: func = m.group(1)
        if pat.search(line): hits.append((no, func))
    bad = [f"{func or '(関数外)'}:{no}行" for no, func in hits if func not in allowed]
    rep.check("該当式(H>thH && ang>thA)を持つ関数が isCliffPair / confidence だけ", max(1, len(hits)), bad,
              f"検出 {[(f, n) for n, f in hits]}")


def run_checks(d, baseline, rep, units):
    rep.say(f"##### 物件 {d['site']}: 帯{len(d['strips'])}断面中 赤{sum(1 for s in d['strips'] if s.get('red'))}本・シアン{sum(1 for s in d['strips'] if s.get('cyan'))}本"
            f"（生成 {d.get('genSec', 0):.0f}秒）  {d.get('bandProg')}")
    if "0" in units:
        check_b4(rep, d, baseline)
    if "1" not in units:
        return
    # ---- 生成直後(fresh) ----
    rows = []
    for f in d["fresh"]:
        st = f["strip"]
        # 両崖モード（赤＋シアン）は showStripSection が赤を優先するので赤の foot/crest と突合する
        side = st.get("red") or st.get("cyan")
        rows.append({"key": f["i"], "chart": f["chart"], "side": side})
    check_b2_b3(rep, "生成直後(fresh)", rows)
    # ---- 復元(restored) ----
    if d.get("restored"):
        # 復元後の並びは「赤の検出済み(生成順)→シアンの検出済み(生成順)」。生成時の foot/crest を同じ並びに直す
        # （保存されるのは各色2本以上のときだけ。saved の本数が0の色は復元側に存在しない）
        saved0 = d.get("saved") or {}
        orig = []
        if saved0.get("nL"):
            for f in d["fresh"]:
                if f["strip"].get("red"): orig.append(("red", f["strip"]["red"]))
        if saved0.get("nL2"):
            for f in d["fresh"]:
                if f["strip"].get("cyan"): orig.append(("cyan", f["strip"]["cyan"]))
        orig_by_pos = {}
        for j, (k, sd) in enumerate(orig):
            if sd.get("foot") and sd.get("crest"): orig_by_pos[j] = sd
        rrows = []
        for r in d["restored"]:
            st = r["strip"]
            side = st.get("red") or st.get("cyan")
            rrows.append({"key": r["j"], "chart": r["chart"], "side": side})
        saved = d.get("saved") or {}
        rep.say(f"  保存データ: L={saved.get('nL')}本(要素数{saved.get('elemLensL')}) L2={saved.get('nL2')}本(要素数{saved.get('elemLensL2')})")
        check_b2_b3(rep, "保存呼び出し後(restored)", rrows, orig_by_pos)
    elif d.get("saved") is None:
        rep.say("  ※ 帯が保存されなかった(検出2本未満)ので復元経路の検査は対象外")
    check_url_compat(rep, d)
    check_url_synthetic(rep, d)
    check_ui_flows(rep, d)
    check_unit_tests(rep, d)
    # 単位2（B1）: 後続の作業単位でここに check_b1_two_h_side(rep, d) を足す
    #   fresh[].chart.end2H / d2 と strips[].cyan.reach|red.reach を比べて『強調側の2H点が帯の reach と同じ側・0.5m以内』を見る


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=DEFAULT_ROOT, help="index.html のあるフォルダ（既定: このスクリプトの親）")
    ap.add_argument("--site", action="append", help="物件ID（複数可。既定 hannan）")
    ap.add_argument("--dump-dir", help="計測値を <dir>/<site>.json に保存")
    ap.add_argument("--baseline-dir", help="修正前の dump (<dir>/<site>.json) と比べる")
    ap.add_argument("--from-dump-dir", help="ブラウザを使わず <dir>/<site>.json を再検査")
    ap.add_argument("--units", default="0,1", help="検査する作業単位（カンマ区切り。既定 0,1）。単位0のコミット時点では --units 0")
    args = ap.parse_args()
    sites = args.site or ["hannan"]
    units = set(u.strip() for u in args.units.split(","))
    rep = Report()
    srv = None
    try:
        port = None
        if not args.from_dump_dir:
            port = free_port()
            srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1"], cwd=args.root,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(1.0)
        for site in sites:
            if args.from_dump_dir:
                d = json.load(open(os.path.join(args.from_dump_dir, f"{site}.json"), encoding="utf-8"))
            else:
                t0 = time.time()
                d = collect(args.root, site, port)
                d["elapsedSec"] = round(time.time() - t0, 1)
                if args.dump_dir:
                    os.makedirs(args.dump_dir, exist_ok=True)
                    json.dump(d, open(os.path.join(args.dump_dir, f"{site}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            base = None
            if args.baseline_dir:
                bp = os.path.join(args.baseline_dir, f"{site}.json")
                if os.path.exists(bp): base = json.load(open(bp, encoding="utf-8"))
                else: rep.say(f"(baseline なし: {bp})")
            if d.get("console") or d.get("dialogs"):
                rep.say(f"  console/dialog: {d.get('console')} {d.get('dialogs')}")
            run_checks(d, base, rep, units)
            rep.say()
        if "1" in units:
            check_static_single_owner(rep, args.root)
    finally:
        if srv: srv.kill()
    if rep.fails:
        print("\n" + "=" * 60 + f"\n落ちた検査 {len(rep.fails)} 種:")
        for name, cnt, ids in rep.fails:
            print(f"  - {name}: {cnt}件 断面={ids}")
        sys.exit(1)
    print("すべての検査に合格")


if __name__ == "__main__":
    main()
