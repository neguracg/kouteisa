// @owns 断面図チャートと2H影響帯の整合性の実機回帰確認のうち「ブラウザ側(index.html のページ内)で実行する計測プローブ」
//
// tools/check_section_consistency.py が page.evaluate() にそのまま渡す関数式の置き場（値を集めるだけで、合否の判定は Python 側）。
// 検査スクリプト本体が 1,000 行の上限(file-size-guard)に近づいたため、2026-10 に JS を別ファイルへ切り出した。
// 区切りは「//== 名前 ==」の行。Python 側は load_probes() がこの行で分割して {名前: 関数式} にする。
//   COLLECT      生成→全断面を showStripSection(i) で開く→保存呼び出し(復元)まで一通りの計測（引数: 物件ID）
//   SHARED_STATE 共有URL(#d=)で開いたページの代表断面の状態
//   UNIT_TESTS   純関数の自己テスト（stripCliff / bandLine / parseBandLine / resolveStripCliffSamples / isCliffPair）
//   UI_FLOWS     帯の断面を開いた状態での操作（自動判定に戻す・判定パラメータ変更・断面の連続切替）

//== COLLECT ==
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

  // 帯の側(赤/シアン)ごとの記録。foot/crest は B2 以降の実装でだけ存在する（無ければ null）。
  // detStatus＝detectCore の判定('ok'|'short')、ext＝B5 の延長再判定の記録（試みていない／B5より前のコードでは null）
  const side = (o) => o ? {base:{lat:o.base.lat,lon:o.base.lon}, reach:{lat:o.reach.lat,lon:o.reach.lon},
                           H:(o.H==null?null:o.H), twoH:(o.twoH==null?null:o.twoH), foot:ll(o.foot), crest:ll(o.crest),
                           detStatus:(o.detStatus||null), ext:(o.ext||null)} : null;
  const snap = (st,i) => ({i, red: st.base ? side({base:st.base,reach:st.reach,H:st.H,twoH:st.twoH,foot:st.foot,crest:st.crest,detStatus:st.detStatus,ext:st.ext}) : null,
                              cyan: st.cyan ? side(st.cyan) : null,
                              startLL:{lat:st.startLL.lat,lon:st.startLL.lon}, endLL:{lat:st.endLL.lat,lon:st.endLL.lon},
                              nSamples: st.samples ? st.samples.length : null});
  out.strips = BAND_STRIPS.map(snap);
  // B5 の独立な突合: 帯が検出した各断面の『全区間』を detectCore にかけた結果（帯とは別の実装経路＝旧 showStripSection が使っていた判定）
  out.fullDet = BAND_STRIPS.map((st,i) => {
    if(!(st.base||st.cyan) || !st.samples) return null;
    const det = detectCore(st.samples);
    if(!((det.status==='ok'||det.status==='short') && det.baseK!=null)) return {i, status:det.status, H:null};
    const foot = st.samples[det.P[det.baseK].si], crest = st.samples[det.P[det.qK].si];
    return {i, status:det.status, H:crest.elev-foot.elev, foot:ll(foot), crest:ll(crest)};
  });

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
    // end2H/d2＝旧来の『崖下側1点』（twoHSign/twoHDir 経由）。B1より前はこれが唯一の2H点だった＝旧方式がどう間違っていたかの参考比較用。
    // B1 以降は twoHBoth（崖下端から両側）と、チャート(SVG)・地図(cliffLayer)に『実際に描かれた』2H点をそのまま読む（drawn）
    const twoH = out.mul*c.H, brng = twoHDir(c), endP = destination(c.bottom,brng,twoH);
    const r = {ok:true, H:c.H, foot:ll(c.bottom), crest:ll(c.top), ang, isCliff:isCliffPair(c,ang),
               end2H:{lat:endP.lat,lon:endP.lon}, d2:c.bottom.dist+twoHSign(c.bottom,c.top)*twoH,
               n:SAMPLES.length, curStrip, range:[Math.min(SAMPLES[0].dist,SAMPLES[SAMPLES.length-1].dist), Math.max(SAMPLES[0].dist,SAMPLES[SAMPLES.length-1].dist)]};
    if(typeof twoHBoth==='function'){
      const b = twoHBoth(c, out.mul);
      r.both = {twoH:b.twoH, down:{dist:b.down.dist,lat:b.down.lat,lon:b.down.lon}, up:{dist:b.up.dist,lat:b.up.lat,lon:b.up.lon}};
      r.emph = emphasizedTwoHSide();
      r.drawn = twoHDrawn();
    }
    return Object.assign(r, base);
  };
  // B1: 実際に描かれた2H点。チャート＝SVGの円(data-twoh)の x から断面線上の位置を逆算／地図＝cliffLayer の点(options.twoHSide)
  const twoHDrawn = () => {
    const svg = document.getElementById('chart');
    const chart = [...svg.querySelectorAll('circle[data-twoh]')].map(el => {
      const x = +el.getAttribute('cx');
      return {side:el.getAttribute('data-twoh'), strong:el.getAttribute('data-strong')==='1', off:+el.getAttribute('data-off'), x,
              dist:SCAL.xLo + (x-SCAL.ml)/(SCAL.W-SCAL.ml-SCAL.mr)*(SCAL.xHi-SCAL.xLo)};
    });
    const labels = [...svg.querySelectorAll('text.pick')].map(t => t.textContent).filter(t => t.indexOf('2H ')===0);
    const mapPts = cl => cl.getLayers().filter(l => l.options && l.options.twoHSide)
                           .map(l => ({side:l.options.twoHSide, strong:!!l.options.twoHStrong, lat:l.getLatLng().lat, lon:l.getLatLng().lng}));
    return {chart, labels, map:mapPts(cliffLayer), plot:{left:SCAL.ml, right:SCAL.W-SCAL.mr}};
  };

  const idx = BAND_STRIPS.map((s,i)=>i).filter(i=>BAND_STRIPS[i].base||BAND_STRIPS[i].cyan);
  out.fresh = [];
  for(const i of idx){
    await showStripSection(i);
    out.fresh.push({i, chart: chartState(), strip: snap(BAND_STRIPS[i], i)});
  }

  // B1: 確定(confirmCliff)とサマリ(buildSummary)も崖下側・崖上側の両方の2H点を出すこと（代表断面＝真ん中の断面）
  out.b1Confirm = null;
  if(typeof twoHBoth==='function' && idx.length){
    await showStripSection(idx[Math.floor(idx.length/2)]);
    const summaryCur = document.getElementById('summary').value;   // 確定前＝今開いている崖の分
    confirmCliff();
    const last = confirmedCliffs[confirmedCliffs.length-1];
    const pts = confirmedLayer.getLayers().filter(l => l.options && l.options.twoHSide)
                  .map(l => ({side:l.options.twoHSide, strong:!!l.options.twoHStrong, lat:l.getLatLng().lat, lon:l.getLatLng().lng}));
    out.b1Confirm = {strip:curStrip, pts, summaryCur, summary:document.getElementById('summary').value,
                     last: last ? {H:last.H, twoH:last.twoH, bottom:{lat:last.bottom.lat,lon:last.bottom.lon}, endDown:last.endDown||null, endUp:last.endUp||null} : null};
    clearConfirmed();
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

//== SHARED_STATE ==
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

//== UNIT_TESTS ==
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
  // B5: 土地側の切り口で崖が止まった時の延長再判定（refineStripCliff / growSubToLand）。合成の断面を本物の detectCore に通す
  if(typeof refineStripCliff==='function' && typeof growSubToLand==='function'){
    const lonPerM = 1/(111320*Math.cos(35*Math.PI/180));
    const prof = (n, step, f) => [...Array(n).keys()].map(i => ({dist:i*step, elev:f(i*step), lat:35, lon:139+i*step*lonPerM}));
    const slope = Math.tan(42*Math.PI/180);   // 42°（30°線を大きく超える急斜面）
    const sum = r => r ? {H:r.H, status:r.detStatus, type:r.type, ext:r.ext||null, footMove:(r.ext ? haversine(r.foot, r.ext.foot0) : null)} : null;
    // A: 低い所(0〜20m)→42°の斜面(20〜56m・高さ約32m)→平らな高台(56m〜)。土地側の切り口は 43m（斜面の途中）→ short、Qは切り口。
    //    10mずつ延ばし、30度線を超える領域が終わる所(約76m→83mの回)で short が解消する
    const A = prof(241, 0.5, d => d<=20 ? 0 : (d<=56 ? slope*(d-20) : slope*36));
    const subA = A.filter(s => s.dist <= 43);
    out.b5A = sum(refineStripCliff(subA, +1, k => growSubToLand(A, subA, +1, 0, 100, k)));
    // B: 高台が無く斜面が土地の反対縁(70m)まで続く → 反対縁まで延ばし切って、それでも short（reason=limit）
    const B = prof(241, 0.5, d => d<=20 ? 0 : slope*(d-20));
    const subB = B.filter(s => s.dist <= 43);
    out.b5B = sum(refineStripCliff(subB, +1, k => growSubToLand(B, subB, +1, 0, 70, k)));
    // C1: 延ばすと斜面の先に深い窪みがあり、土地側の端が崖の外側より低くなって種別(赤/シアン)が変わる → 延長を採らず延長前の結果
    const C1 = prof(241, 0.5, d => d<=20 ? 0 : (d<=50 ? slope*(d-20) : Math.max(-30, slope*30 - 11.4*(d-50))));
    const subC1 = C1.filter(s => s.dist <= 43);
    out.b5C1 = sum(refineStripCliff(subC1, +1, k => growSubToLand(C1, subC1, +1, 0, 100, k)));
    // C2: 延ばすと、すぐ先に最初の崖(H約21m)より高い別の崖(45mの窪み底から約40m)があり、そちらを拾う（崖下端が動く）→ 延長を採らない
    const C2 = prof(241, 0.5, d => d<=20 ? 0 : (d<=43 ? slope*(d-20) : (d<=45 ? 20.7-15.35*(d-43) : -10 + 5*(d-45))));
    const subC2 = C2.filter(s => s.dist <= 43);
    out.b5C2 = sum(refineStripCliff(subC2, +1, k => growSubToLand(C2, subC2, +1, 0, 100, k)));
    // D: 高台の始まり(56m)を過ぎた70mまで sub に入っているが、30度線を超える領域は切り口まで続いている(short)。Qは端から離れている
    //    ＝『Qが端から2点以内』だけを条件にすると見落とす型（函南の short 27本中20本がこれ）→ 延ばして判定し直す（領域が終わって解消・H は同じ）
    const subD = A.filter(s => s.dist <= 70);
    out.b5D = sum(refineStripCliff(subD, +1, k => growSubToLand(A, subD, +1, 0, 100, k)));
    // E: 延長の手段を渡さない（growSub なし）→ 延長しない（ext なし）
    out.b5E = sum(refineStripCliff(subA, +1, null));
    // F: A の左右反転（土地が小さい a の側＝下側の sub, intoSign=-1。土地の反対縁は a=20）
    const F = prof(241, 0.5, d => A[240 - Math.round(d/0.5)].elev);
    const subF = F.filter(s => s.dist >= 120-43);
    out.b5F = sum(refineStripCliff(subF, -1, k => growSubToLand(F, subF, -1, 0, 20, k)));
    // growSubToLand 単体
    const g1 = growSubToLand(A, subA, +1, 0, 100, 1), g2 = growSubToLand(A, subA, +1, 0, 100, 2), gLim = growSubToLand(A, subA, +1, 0, 45, 1);
    const gNone = growSubToLand(A, subA, +1, 0, 43, 1), gDn = growSubToLand(F, subF, -1, 0, 20, 1), gEmpty = growSubToLand(A, [], +1, 0, 100, 1);
    // 限界(45m)まで k=1 で延ばし切った後の k=2 は null（返し続けると呼び出し側が止まらない＝実際に無限ループを起こした）。下側 sub も同じ
    const gLim2 = growSubToLand(A, subA, +1, 0, 45, 2), gDnLim1 = growSubToLand(F, subF, -1, 0, 75, 1), gDnLim2 = growSubToLand(F, subF, -1, 0, 75, 2);
    out.b5Grow = {subLen:subA.length, g1Len:g1.sub.length, g1Last:g1.sub[g1.sub.length-1].dist, g1M:g1.m, g2Last:g2.sub[g2.sub.length-1].dist, g2M:g2.m,
                  limLast:gLim.sub[gLim.sub.length-1].dist, limM:gLim.m, limNext:gLim2===null, dnLimFirst:gDnLim1.sub[0].dist, dnLimM:gDnLim1.m, dnLimNext:gDnLim2===null,
                  none:gNone===null, empty:gEmpty===null,
                  dnFirst:gDn.sub[0].dist, dnM:gDn.m, dnLen:gDn.sub.length, subFLen:subF.length,
                  sorted:g2.sub.every((s,i)=>i===0 || s.dist>g2.sub[i-1].dist) && gDn.sub.every((s,i)=>i===0 || s.dist>gDn.sub[i-1].dist)};
  }
  // B1: twoHBoth（崖下端から崖下側・崖上側の両方）と emphasizedTwoHSide（帯の色で強調する側を決める）
  if(typeof twoHBoth==='function' && typeof emphasizedTwoHSide==='function'){
    const lonPerM = 1/(111320*Math.cos(35*Math.PI/180));
    const mk = (dist, elev) => ({dist, elev, lat:35, lon:139+dist*lonPerM});   // 東へ向かって dist が増える直線
    const tb = c => { const b = twoHBoth(c, 2); const old = destination(c.bottom, twoHDir(c), b.twoH);
      return {twoH:b.twoH, downDist:b.down.dist, upDist:b.up.dist, downM:haversine(c.bottom,b.down), upM:haversine(c.bottom,b.up),
              downLon:Math.sign(b.down.lon-c.bottom.lon), upLon:Math.sign(b.up.lon-c.bottom.lon), legacy:haversine(b.down, old)}; };
    out.b1R = tb({bottom:mk(50,0), top:mk(65,10), H:10});   // 稜線が dist の大きい側（東）にある崖。2H=20m
    out.b1L = tb({bottom:mk(50,0), top:mk(35,10), H:10});   // 鏡像（稜線が dist の小さい側）
    const keepE = {bs:BAND_STRIPS, cs:curStrip, sm:SAMPLES, cm:cliffMode, ad:autoDet};
    const smp = [mk(0,0), mk(1,0), mk(2,0)];
    const P0 = {lat:0, lon:0};
    const redSt = {samples:smp, base:P0, reach:P0, foot:mk(0,0), crest:mk(1,5)};
    const cySt = {samples:smp, cyan:{base:P0, reach:P0, foot:mk(0,0), crest:mk(1,5)}};
    const bothSt = {samples:smp, base:P0, reach:P0, foot:mk(0,0), crest:mk(1,5), cyan:{base:P0, reach:P0, foot:mk(0,0), crest:mk(1,9)}};
    const noCoord = {samples:smp, base:P0, reach:P0};   // 崖の座標なし（旧4要素URLの断面）
    const fb = {status:'ok', fromBand:true};
    const em = (st, cs, sm, cm, ad) => { BAND_STRIPS=[st]; curStrip=cs; SAMPLES=sm; cliffMode=cm; autoDet=ad; return emphasizedTwoHSide(); };
    out.b1Emph = {red:em(redSt,0,smp,'auto',fb), cyan:em(cySt,0,smp,'auto',fb), both:em(bothSt,0,smp,'auto',fb),
                  manual:em(redSt,0,smp,'manual',fb), notFromBand:em(redSt,0,smp,'auto',{status:'ok'}), noAutoDet:em(redSt,0,smp,'auto',null),
                  noStrip:em(redSt,-1,smp,'auto',fb), otherSamples:em(redSt,0,[mk(0,0),mk(1,0),mk(2,0)],'auto',fb), noCoords:em(noCoord,0,smp,'auto',fb)};
    BAND_STRIPS=keepE.bs; curStrip=keepE.cs; SAMPLES=keepE.sm; cliffMode=keepE.cm; autoDet=keepE.ad;
  }
  return out;
}

//== UI_FLOWS ==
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
