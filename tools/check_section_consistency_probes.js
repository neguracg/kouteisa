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
