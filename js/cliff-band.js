// @owns 2H影響帯の画面（生成の操作・地図の描画・断面を開く・共有URL・保存・CSV・画像）
/* 計算は js/cliff-band-calc.js。地図・レイヤー・断面図の状態（map, bandLayer, SAMPLES, CLIFFS など）は index.html が持つ。
   帯の断面は判定し直さず、計算で見つけた崖をそのまま断面図へ渡す（帯と断面図が食い違わない）。 */
let BAND=null;              // 表示中の帯（BandCalc.compute の結果＋label・allAreas＝向き指定の時の全方位の面積）。null=未生成
let bandLineNo=-1;          // 開いている断面線
let bandSamples=null;       // その断面の点列（SAMPLES がこれなら帯の断面を表示中）
let bandSeq=0;              // 作り直し・消去で古い計算を捨てる
let bandFreePoints=false;   // 帯を残したまま測線を置く
const BAND_PARAM_IDS=['pH','pAng','pMul','pWin','pExcl','p10','pStep'];
const BAND_LIMIT_NOTE='落差3m未満・勾配30度前後の段差は、標高データの誤差（±0.3m）の範囲内なので場所により出たり出なかったりします。30度・2mぎりぎりの段差は現地で確認してください。';

const bandParamValues=()=>BAND_PARAM_IDS.map(id=>document.getElementById(id).value);
function setBandParams(values){
  if(values) BAND_PARAM_IDS.forEach((id,k)=>{ if(values[k]!=null && values[k]!=='') document.getElementById(id).value=values[k]; });
}
function bandCalcParams(){
  const v=(id,dflt)=>parseFloat(document.getElementById(id).value)||dflt;
  return {angDeg:v('pAng',30), minH:v('pH',2), smoothM:v('pWin',2), mul:v('pMul',2), step:Math.max(0.5,v('pStep',0.5))};
}
// 向き指定で使う断面の向き。基準線があればそれに直交、無ければ置かれた測線の向き。どちらも無ければ null
function bandLineDirection(){
  const toward=(p,q)=>(deg(bearingRad(p,q))+360)%360;
  if(REF_LINE.a && REF_LINE.b) return {bearing:(toward(REF_LINE.a,REF_LINE.b)+90)%360, label:'基準線に直交する向き'};
  const {top,bottom}=POINTS;
  if(top.placed && bottom.placed && haversine(top,bottom)>=3){
    const d=toward(top,bottom);
    return {bearing:d, label:`測線の向き（方位${Math.round(d)}°）`};
  }
  return null;
}
function bandArgs(mode,dir){
  const de=deTerrainPolys().map(d=>d.latlngs);
  return {siteLL:siteLatLngs, deLLs:de, landM2:[polygonArea(siteLatLngs), de.reduce((s,p)=>s+polygonArea(p),0)],
          mode, bearing:dir?dir.bearing:0, params:bandCalcParams()};
}
// 面積の内訳を整数㎡にする。四捨五入を別々にすると足して1㎡ずれるので、端数の大きい順に配って合計を土地の面積に合わせる
function roundedParts(a){
  const keys=['usable','red','cyan','both'], out=Object.fromEntries(keys.map(k=>[k,Math.floor(a[k]+1e-6)]));
  const total=Math.round(a.land);
  let rest=total-keys.reduce((s,k)=>s+out[k],0);
  [...keys].sort((p,q)=>(a[q]-out[q])-(a[p]-out[p])).forEach(k=>{ if(rest>0){ out[k]++; rest--; } });
  return {...out, land:total, need:total-out.usable};
}
const neighborName=()=>'隣接筆'+deTerrainPolys().map(d=>d.key).join('・');
// 帯を計算する時の条件（敷地の位置・判定の設定・隣接筆の調整）。共有と保存はこれを使う（後で入力欄を触っても、見ている帯と違う条件を渡さない）
function bandConditions(){
  const c={s:[siteAdj.lat,siteAdj.lon,siteAdj.rot,siteAdj.scale], p:bandParamValues()};
  if(SITE.subAreaSets && SITE.subAreaSets.DE) c.de=JSON.parse(JSON.stringify(deRegionAdj));
  return c;
}

/* 敷地・隣接筆が動いたら（移動・回転・倍率・リセット）、前の位置の帯・面積・帯の断面を消して知らせる。
   描き直しのたびに呼ばれるが、消した後は BAND が無いので、ドラッグ中でも働くのは最初の変化の1回だけ。測線の断面は残す */
const bandLandKey=()=>JSON.stringify([siteLatLngs, deTerrainPolys().map(d=>d.latlngs)]);
function dropBandIfLandMoved(){
  if(!BAND || bandLandKey()===BAND.land) return;
  if(SAMPLES===bandSamples) resetSectionState(); else clearBand();
  const r=document.getElementById('bandResult'); r.style.display='block';
  r.textContent='敷地を動かしたので2H影響帯を消しました。もう一度「2H影響帯を生成」を押してください。';
}

/* 帯を計算して描く。mode='all'（全方位）|'line'（基準線・測線の向きだけ）。成功で true */
async function generateBand(mode='all', dir=null, {save=true}={}){
  if(siteLatLngs.length<3){ alert('先に敷地を配置してください。'); return false; }
  if(mode==='line' && !dir){
    dir=bandLineDirection();
    if(!dir){ alert('向きが決まっていません。基準線を指定するか、地図を2回クリックして崖を横断する向きに測線を置いてください。'); return false; }
  }
  clearBand();
  const cond=bandConditions(), land=bandLandKey();
  const seq=bandSeq, cancelled=()=>seq!==bandSeq;
  showLoading('がけ条例 該当範囲を計算中…');
  // 向きごとに画面へ制御を返して、進み具合を出す
  const progress=what=>async(i,n)=>{
    document.getElementById('loadingMsg').textContent=`がけ条例 該当範囲を計算中…${what}${n>1?` ${i+1}/${n}方向`:''}`;
    await new Promise(r=>setTimeout(r));
  };
  let res, all=null;
  try{
    res=await BandCalc.compute({...bandArgs(mode,dir), onProgress:progress(''), cancelled});
    if(res && mode==='line') all=await BandCalc.compute({...bandArgs('all'), onProgress:progress('（比較用の全方位）'), cancelled});
  }catch(e){ console.error(e); alert('2H影響帯の計算に失敗しました。\n'+e.message); return false; }
  finally{ hideLoading(); }
  if(!res || cancelled()) return false;
  BAND={...res, cond, land, label:mode==='all'?'全方位':dir.label, allAreas:all?all.areas:null};
  BAND_DONE=true;
  drawMeasure();
  drawBand();
  showBandResult();
  if(save) saveBandAuto();
  return true;
}

/* ====== 描画 ====== */
// 崖下端の線・輪郭は本数が多いので canvas で描く。塗りの画像の上に置き、マウスは素通し（下の断面線(SVG)がクリックを受ける）
let bandCanvasRenderer=null;
function bandRenderer(){
  if(!bandCanvasRenderer){
    const pane=map.createPane('bandCanvas'); pane.style.zIndex=410; pane.style.pointerEvents='none';
    bandCanvasRenderer=L.canvas({pane:'bandCanvas', padding:0.3});
  }
  return bandCanvasRenderer;
}
// 塗り分け（土地の内側だけ）を1枚の画像にする
function bandMaskURL({val,W,H}){
  const RGB={1:[25,195,125],2:[255,59,107],3:[0,179,255],4:[160,92,255]};
  const cv=document.createElement('canvas'); cv.width=W; cv.height=H;
  const g=cv.getContext('2d'), img=g.createImageData(W,H);
  for(let y=0;y<H;y++) for(let x=0;x<W;x++){
    const v=val[(H-1-y)*W+x];
    if(v) img.data.set([...RGB[v], v===1?70:105], (y*W+x)*4);
  }
  g.putImageData(img,0,0);
  return cv.toDataURL();
}
const bandLatLng=(e,n)=>{ const p=BandCalc.toLL(BAND.frame,e,n); return [p.lat,p.lon]; };
// 断面線の地図上の両端。全方位は崖に垂直な短い線、向き指定は土地を横切る線
function bandLineEnds(line){
  if(line.ends) return line.ends.map(p=>bandLatLng(...p));
  const sec=line.row.sec, at=a=>BandCalc.toLL(BAND.frame,...BandCalc.pointAt(sec,a));
  const clip=clipToSite(at(sec.a0), at(sec.a0+(sec.n-1)*sec.step));
  return clip && clip.map(p=>[p.lat,p.lon]);
}
const bandFootPaths=()=>joinSegments(BAND.foot.map(s=>s.map(([e,n])=>({e,n}))));
function drawBand(){
  bandLayer.clearLayers(); bandLineLayer.clearLayers(); selLayer.clearLayers(); cellLayer.clearLayers();
  const {e0,n0,W,H,cell}=BAND.grid, renderer=bandRenderer();
  L.imageOverlay(bandMaskURL(BAND.grid), [bandLatLng(e0,n0), bandLatLng(e0+W*cell,n0+H*cell)], {interactive:false, className:'band-mask'}).addTo(cellLayer);
  const style=(color,weight)=>({renderer, color, weight, interactive:false});
  const feet=bandFootPaths().map(path=>path.map(p=>bandLatLng(p.e,p.n)));
  if(feet.length) L.polyline(feet, style('#ffb020',2)).addTo(bandLayer);
  [['red','#ff3b6b'],['cyan','#00b3ff']].forEach(([key,color])=>{
    if(BAND[key].length) L.polyline(BAND[key].map(loop=>loop.concat([loop[0]]).map(p=>bandLatLng(...p))), style(color,2.5)).addTo(bandLayer);
  });
  BAND.lines.forEach((line,i)=>{
    const ends=bandLineEnds(line); if(!ends) return;
    L.polyline(ends,{color:'#5b6b7a',weight:1.5,opacity:.55,interactive:false}).addTo(bandLineLayer);
    const hit=L.polyline(ends,{color:'#ffffff',weight:12,opacity:0,bandLine:i}).addTo(bandLineLayer);
    hit.on('click',()=>showStripSection(i));
    hit.on('mouseover',()=>hit.setStyle({opacity:.2}));
    hit.on('mouseout',()=>hit.setStyle({opacity:0}));
    hit.bindTooltip('クリックで断面図',{sticky:true});
  });
  // 面積ラベルは塗りを隠さないように、土地（敷地と隣接筆）全体の北西の角の外に置く
  const land=[siteLatLngs,...deTerrainPolys().map(d=>d.latlngs)].flat();
  const corner=[Math.max(...land.map(p=>p.lat)), Math.min(...land.map(p=>p.lon))];
  L.marker(corner,{interactive:false,icon:L.divIcon({className:'',iconSize:null,iconAnchor:[0,0],
    html:`<div class="arealbl" style="position:absolute;bottom:4px;left:0">${bandLabelHTML()}</div>`})}).addTo(bandLayer);
}
// 向き指定の帯は使える面積が広く出る。数字の出る所（地図の札・画像）には必ず全方位の値を添える（向き指定でなければ空）
function bandOnlyWarning(){
  if(BAND.mode!=='line') return '';
  const all=BAND.allAreas, more=all.neighbor?`（${neighborName()} ${roundedParts(all.neighbor).usable}㎡）`:'';
  return `この向きだけの結果・全方位なら使用可 ${roundedParts(all.site).usable}㎡${more}`;
}
// 地図の面積ラベル。隣接筆のある物件は土地ごとに1行（使用可と要対策を足すとその土地の面積になる）
function bandLabelHTML(){
  const s=roundedParts(BAND.areas.site), warn=bandOnlyWarning();
  const top=warn ? `<span style="color:var(--warn)">⚠ ${warn}</span><br>` : '';
  if(!BAND.areas.neighbor) return top+`敷地 ${s.land}㎡<br><span class="g">使用可 ${s.usable}㎡</span><br><span class="r">崖の下 ${s.red}</span> / <span style="color:#38bdf8">崖の上 ${s.cyan}</span> / <span style="color:#c9a3ff">両方 ${s.both}</span> ㎡`;
  const row=(name,p)=>`${name} ${p.land}㎡: <span class="g">使用可 ${p.usable}</span>／<span class="r">要対策 ${p.need}</span>`;
  return top+row('敷地',s)+'<br>'+row(neighborName(),roundedParts(BAND.areas.neighbor));
}
// 崖高を小さく見積もると2Hが狭く＝使える面積が広く出る側の誤りになるので、黙らずに出す
const bandShortWarning=()=>`⚠ 30度を超える斜面が調べた範囲（土地の外100m）の端まで続く所があります（${BAND.shortCount}件）。崖高を小さく見積もり、使用可が広く出ているおそれがあります。`;
function bandResultHTML(){
  const {site,neighbor}=BAND.areas, name=neighbor?neighborName():'';
  const s=roundedParts(site), n=neighbor&&roundedParts(neighbor);
  const rows=p=>BAND.count===0
    ? `■ 使用可能（2H影響の外）：<b>約${p.usable}㎡</b>（全部）<br>`
    : `■ 使用可能（2H影響の外）：<b>約${p.usable}㎡</b><br>■ 崖の下になる場所（赤・上から崩れてくる側）：約${p.red}㎡<br>■ 崖の上になる場所（シアン・足元が崩れる側）：約${p.cyan}㎡<br>■ 両方（紫）：約${p.both}㎡<br>■ 要対策 合計（使用可以外）：<b>約${p.need}㎡</b><br>`;
  const head=`<b>敷地 約${s.land}㎡</b>（0.5mマスの概算・${BAND.label}）<br>`;
  let only='';
  if(BAND.mode==='line'){
    const all=BAND.allAreas;
    only=`<b style="color:var(--warn)">この向きの断面だけの結果です。向きの合わない崖を見落とすので使用可が広く出ます。全方位で見ると使用可は約${roundedParts(all.site).usable}㎡${all.neighbor?`（${name} 約${roundedParts(all.neighbor).usable}㎡）`:''}。</b><br>`;
  }
  const none=BAND.count===0 ? '<b>土地に2H範囲が掛かる崖はありません</b><br>' : '';
  const nextLand=n ? `<b style="color:#c9a3ff">${name} 約${n.land}㎡</b>（別地・敷地面積には含まれない）<br>`+rows(n) : '';
  const cut=BAND.shortCount ? `<b style="color:var(--warn)">${bandShortWarning()}</b><br>` : '';
  return head+only+none+rows(s)+nextLand+cut+`<span class="src">緑=使用可／赤=崖の下になる場所／シアン=崖の上になる場所／紫=両方。オレンジの線=崖下端。灰色の線をクリック（←→キーで切替）すると断面図。${BAND_LIMIT_NOTE}正式判断は実測断面図・設計者・行政協議。</span>`;
}
function showBandResult(note){
  const el=document.getElementById('bandResult'); el.style.display='block';
  el.innerHTML=(note?`<b>${note}</b><br>`:'')+bandResultHTML();
}
function clearBand(){
  bandSeq++; BAND=null; bandLineNo=-1; bandSamples=null; bandFreePoints=false; updateBandFreeBtn();
  showCliffOnFlat=false; updateCliffOverlayBtnUI();   // 帯を作り直したら平坦度タブの重ね表示は押し直し（向き指定の帯が残って出ないように）
  bandLayer.clearLayers(); bandLineLayer.clearLayers(); selLayer.clearLayers(); cellLayer.clearLayers();
  BAND_DONE=false;
  const r=document.getElementById('bandResult'); if(r){ r.style.display='none'; r.textContent=''; }
  const prog=document.getElementById('bandProg'); if(prog) prog.textContent='';
  recompute();
}
function updateBandFreeBtn(){
  const b=document.getElementById('bandFreeBtn'); if(!b) return;
  b.classList.toggle('primary', bandFreePoints);
  b.textContent=bandFreePoints ? '測線を置くのを終える' : '帯を残したまま測線を置く';
}
function toggleBandFreePoints(){
  if(!BAND){ alert('先に2H影響帯を生成してください。'); return; }
  bandFreePoints=!bandFreePoints;
  updateBandFreeBtn(); drawMeasure(); updateCliffPointHint();
}

/* ====== 断面 ====== */
// 断面の始点・終点の点と札。札は他の地図ラベルと同じ部品にして、重なり回避の対象に入れる
function addSel(p,txt,color,offset){
  makeDot(selLayer,[p.lat,p.lon],color,false);
  makeLabel(selLayer,L.latLng(p.lat,p.lon),txt,color,false,undefined,offset);
}
/* 開いている断面の崖を CLIFFS にして、断面線を立てる元になった崖を選ぶ。
   side=2Hが土地に掛かる側（赤だけ='down'／シアンだけ='up'／両方・どちらでもない=null）。rel=土地に掛かる */
function showBandCliffs(){
  const line=BAND.lines[bandLineNo];
  CLIFFS=line.row.cliffs.map(c=>({foot:c.foot, crest:c.crest, dir:c.dir, H:c.H, short:c.short, band:true,
    side:c.red===c.cyan ? null : (c.red?'down':'up'), rel:c.red||c.cyan, src:c===line.src}));
  const src=CLIFFS.findIndex(c=>c.src);
  selectCliff(src>=0 ? src : CLIFFS.reduce((best,c,i)=> best<0||c.H>CLIFFS[best].H ? i : best, -1));
}
function showStripSection(i){
  const line=BAND && BAND.lines[i]; if(!line) return;
  // 帯の計算と同じ点列（崖の添字がそのまま使える）。標高タイルは計算の時に読み込み済み
  const pts=BandCalc.sectionPoints(BAND.frame, line.row.sec);
  if(pts.length<3) return;
  bandLineNo=i; sectionSeq++;
  SAMPLES=bandSamples=pts; chartZoom=false;
  gapRatio=1-pts.length/pts.asked;
  document.getElementById('section').classList.remove('hidden');
  setTimeout(()=>map.invalidateSize(),60);
  // 文言はチャートより先に書く（ヘッダーが折り返すと箱の高さが変わる）
  document.getElementById('secProg').textContent=`断面 #${i+1} ／ ${BAND.lines.length}（←→キーで切替）${BAND.label}・帯の判定を表示`;
  showBandCliffs();
  selLayer.clearLayers();
  const ends=bandLineEnds(line);
  if(ends) L.polyline(ends,{color:'#ffd166',weight:3,opacity:.95,interactive:false}).addTo(selLayer);
  const win=chartWindow() || [SAMPLES[0].dist, SAMPLES[SAMPLES.length-1].dist];
  const at=d=>SAMPLES.reduce((best,p)=>Math.abs(p.dist-d)<Math.abs(best.dist-d)?p:best);
  addSel(at(win[0]),'断面始点',COL.start,[-30,-30]); addSel(at(win[1]),'断面終点',COL.end,[30,30]);
  declutterMapLabels();
}
// ←→キー: 土地に掛かる崖のある断面線を、隣へ隣へとたどる
document.addEventListener('keydown',e=>{
  if(!BAND || TOOL!=='cliff' || (e.key!=='ArrowLeft' && e.key!=='ArrowRight')) return;
  const ok=BAND.lines.map((l,i)=>l.src?i:-1).filter(i=>i>=0);
  if(!ok.length) return;
  const pos=Math.max(0,ok.indexOf(bandLineNo));
  showStripSection(ok[Math.max(0,Math.min(ok.length-1, pos+(e.key==='ArrowRight'?1:-1)))]); e.preventDefault();
});
// 崖下端が ll にいちばん近い断面線（共有URLで開いていた断面を戻す）。ll が無ければ中ほどの断面線
function bandLineNear(ll){
  const ok=BAND.lines.map((l,i)=>l.src?i:-1).filter(i=>i>=0);
  if(!ok.length) return -1;
  if(!ll) return ok[Math.floor(ok.length/2)];
  const d=i=>haversine(BandCalc.toLL(BAND.frame, BAND.lines[i].src.fe, BAND.lines[i].src.fn), ll);
  return ok.reduce((best,i)=>d(i)<d(best)?i:best);
}
function fitToBand(){
  const pts=[siteLatLngs,...deTerrainPolys().map(d=>d.latlngs)].flat().map(p=>[p.lat,p.lon]);
  if(pts.length>1) map.fitBounds(pts,{padding:[40,40], maxZoom:19, animate:false});
}

/* ====== 共有URL（v2）。座標列は焼き込まず条件だけを持ち、開いた側で同じ計算をする ======
   res=[敷地の使用可㎡, 要対策㎡, 日付YYYYMMDD]は送った時の結果。判定や標高データが後で変わったら受け手が気づけるように照合する */
function sharedResult(){
  const s=roundedParts(BAND.areas.site), d=new Date();
  return [s.usable, s.need, d.getFullYear()*10000+(d.getMonth()+1)*100+d.getDate()];
}
function shareURL(){
  const st={v:2, site:CURRENT_SITE, ...(BAND ? BAND.cond : bandConditions())};
  let done;
  if(BAND){
    st.m=BAND.mode;
    if(BAND.mode==='line') st.r=BAND.bearing;
    st.res=sharedResult();
    const src=SAMPLES===bandSamples && bandSamples && BAND.lines[bandLineNo].src;
    if(src){ const p=BandCalc.toLL(BAND.frame,src.fe,src.fn); st.sec=[p.lat,p.lon]; }
    done='共有URLをコピーしました。受け取った人が開くと、同じ条件で計算し直して2H影響帯を表示します（数秒）。';
  }else if(POINTS.top.placed && POINTS.bottom.placed && SAMPLES.length>=2){
    // 帯を作っていない時は、測線1本の断面だけを共有する
    st.a=[POINTS.top.lat,POINTS.top.lon]; st.b=[POINTS.bottom.lat,POINTS.bottom.lon]; st.single=1;
    done='単一断面の共有URLをコピーしました（2H影響帯は未生成）。受け取った人が開くと、この測線1本の平面図と断面図が閲覧モードで表示されます。';
  }else{ alert('先に「2H影響帯を生成」してから共有URLを発行してください。'); return; }
  st.g=1;
  const url=location.origin+location.pathname+'#d='+encodeURIComponent(JSON.stringify(st));
  navigator.clipboard.writeText(url).then(()=>{
    const r=document.getElementById('bandResult'); r.style.display='block';
    r.innerHTML=`<b>${done}</b><br><span class="src" style="word-break:break-all">${url}</span><br>`+r.innerHTML;
  }).catch(()=>prompt('共有URL（コピーしてください）',url));
}
/* 受け手に伝える事は閲覧モードの案内に足す（結果欄のある枠は閲覧モードでは隠れる）。同じ物を結果欄の先頭にも置く。
   URLの値は他人が書き換えられるので、数字でなければ使わず、文字として入れる */
function showSharedNotices(st, note){
  const box=document.createElement('div');
  const add=(text,css)=>{ const p=document.createElement('div'); p.textContent=text; p.style.cssText=css; box.append(p); };
  const strong='color:var(--warn);font-weight:700;margin-top:6px';
  if(note) add(note,'font-weight:700;margin-top:6px');
  if(Array.isArray(st.res) && st.res.length===3 && st.res.every(Number.isFinite)){
    const [usable,need,day]=st.res, now=roundedParts(BAND.areas.site), limit=now.land*0.01;
    const date=`${Math.floor(day/10000)}/${Math.floor(day/100)%100}/${day%100}`;
    if(Math.abs(now.usable-usable)>limit || Math.abs(now.need-need)>limit)
      add(`⚠ 送信時（${date}）は使用可${usable}㎡、今の計算では${now.usable}㎡（要対策は${need}㎡→${now.need}㎡）。送った人に確認してください。`, strong);
    else add('送信時と同じ結果','font-size:11px;opacity:.75;margin-top:4px');
  }
  if(BAND.shortCount) add(bandShortWarning(), strong);
  document.getElementById('viewBanner').append(box);
  document.getElementById('bandResult').prepend(box.cloneNode(true));
}
/* 共有URLの帯を開く。旧版のURL（帯の座標列 L/L2 を持つ）は、最初の1本の向きを使って現在の判定で計算し直す */
async function openSharedBand(st){
  let mode=st.m||'all', dir=null, note='';
  if(st.v!==2){
    const first=(st.L&&st.L[0])||(st.L2&&st.L2[0]);
    if(first){
      mode='line';
      const d=(deg(bearingRad({lat:+first[0],lon:+first[1]},{lat:+first[2],lon:+first[3]}))+360)%360;
      dir={bearing:d, label:`旧版のURLの向き（方位${Math.round(d)}°）`};
    }
    note='旧版のURLのため現在の判定で計算し直して表示しています。';
  }else if(mode==='line') dir={bearing:+st.r, label:`向き指定（方位${Math.round(st.r)}°）`};
  if(!await generateBand(mode,dir)) return;
  showSharedNotices(st, note);
  fitToBand();
  const i=bandLineNear(st.sec && {lat:st.sec[0], lon:st.sec[1]});
  if(i>=0) showStripSection(i);
}

/* ====== 自動保存・呼び出し（物件ごとに最新の1個。条件だけを持ち、呼び出しは今の敷地の位置で計算し直す） ====== */
const bandAutoKey=()=>'kouteisa_bandauto_'+CURRENT_SITE;
function saveBandAuto(){
  lsSet(bandAutoKey(), JSON.stringify({v:2, m:BAND.mode, r:BAND.bearing, label:BAND.label, p:BAND.cond.p,
    savedAt:new Date().toISOString(), areas:BAND.areas}));
}
/* 保存した条件で計算し直す（がけタブのボタン／平坦度タブの「2H影響ラインを重ねる」）。成功で true */
async function loadBandAuto(){
  let rec=null;
  try{ rec=JSON.parse(localStorage.getItem(bandAutoKey())); }catch(e){}
  if(!rec || (rec.v!==2 && !rec.L && !rec.L2)){
    alert('保存された2H影響帯がありません。先に「がけ」タブで「2H影響帯を生成」を実行してください。');
    return false;
  }
  if(rec.v!==2){
    if(!await generateBand('all')) return false;
    showBandResult('旧形式の保存だったため、全方位で作り直しました。');
    return true;
  }
  setBandParams(rec.p);
  if(!await generateBand(rec.m, rec.m==='line'?{bearing:rec.r, label:rec.label}:null, {save:false})) return false;
  const d=new Date(rec.savedAt);
  showBandResult(`💾 ${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')} に保存した条件（${rec.label}）で計算し直しました。`);
  return true;
}

/* ====== 書き出し（敷地の重心を原点にした東・北メートル） ====== */
function cliffBandGeometry(){
  const fr=BAND.frame;
  const toEN=p=>({e:(p.lon-fr.lon0)*fr.mLon, n:(p.lat-fr.lat0)*fr.mLat});
  const en=loop=>loop.map(([e,n])=>({e,n}));
  return {cLat:fr.lat0, cLon:fr.lon0, site:siteLatLngs.map(toEN),
          de:deSubAreaPolys().map(s=>({key:s.key, pts:s.latlngs.map(toEN)})),
          red:BAND.red.map(en), cyan:BAND.cyan.map(en), foot:bandFootPaths()};
}
function downloadFile(name, href){
  const a=document.createElement('a');
  a.href=href; a.download=name;
  document.body.appendChild(a); a.click(); document.body.removeChild(a);
}
const bandFileName=ext=>`kouteisa_${CURRENT_SITE}_cliffband_${new Date().toISOString().slice(0,10)}.${ext}`;
// SitePlanner（別プロジェクト）へそのまま添付できる、説明つきのCSV
function exportCliffBandCSV(){
  if(!BAND){ alert('先に「2H影響帯を生成」を実行してください。'); return; }
  const geo=cliffBandGeometry(), rows=[];
  const add=(name,pts)=>pts.forEach((p,i)=>rows.push([name, i, p.e.toFixed(3), p.n.toFixed(3)]));
  add('site_outline', geo.site);
  geo.de.forEach(s=>add(`de_outline_${s.key}`, s.pts));
  geo.red.forEach((loop,i)=>add(`cliff2h_red_${i+1}`, loop));
  geo.cyan.forEach((loop,i)=>add(`cliff2h_cyan_${i+1}`, loop));
  geo.foot.forEach((path,i)=>add(`cliff_foot_${i+1}`, path));
  const header=
`# ${SITE.name} 2H影響帯 エクスポート（がけ条例確認ツール 52_kouteisa より）
# 生成日時: ${new Date().toISOString()}
# 条件: ${BAND.label}
#
# 【このファイルの目的】
# SitePlannerプロジェクトで、この敷地の外周と「がけ条例の2H影響帯（要対策範囲）」の輪郭を、
# 同じ位置関係で1つの背景に重ねて描画するための元データです。
#
# 【座標系】ローカル直交座標（単位=メートル、真北基準、回転なし）。x=東方向が正、y=北方向が正。
# 原点は敷地重心付近の実際の緯度経度（lat=${geo.cLat.toFixed(7)}, lon=${geo.cLon.toFixed(7)}）。
# 縮尺・回転の変換は不要です（1データ単位=現実の1メートル、真上が北）。
# ※ 平坦度タブから出力するCSV（ファイル名に"siteplanner"を含む方）とは原点の計算経路が別ですが、
#   どちらも「敷地重心」の同じ式で求めているため、重ねても位置はずれません。
#
# 【データの読み方】
# 1列目 dataset: どの図形に属するかを示す名前。
#   site_outline  = 敷地の外周（位置・角度・倍率を調整した最終配置）
#   de_outline_D, de_outline_E = 隣接筆D・Eの外周（持たない物件・非表示の間は出力されません）
#   cliff2h_red_1, _2,...  = 崖の下になる場所（崖の下端から2H以内の低い側。上から崩れてくる側）
#   cliff2h_cyan_1, _2,... = 崖の上になる場所（崖の下端から2H以内の高い側。足元が崩れる側）
#   cliff_foot_1, _2,...   = 崖の下端の線
# 2列目 seq: 同じdataset内での点の順番（0始まり）。
# 3列目 x, 4列目 y: 上記座標系での位置（メートル）。
#
# 【描画方法】cliff_foot_* 以外の各datasetは閉じた輪郭線です。seq昇順に直線でつなぎ、最後の点から最初の点へ戻して
# 閉じてください。cliff2h_* は土地（敷地＋隣接筆）の内側で切った輪郭で、穴は別の輪郭（別の連番）になります
# （同じ色の輪郭をまとめて偶奇規則で塗ると穴が抜けます）。cliff_foot_* は閉じない折れ線です。
#
# 【免責】この2H影響帯は国土地理院DEMからの概算です。${BAND_LIMIT_NOTE}
# 正式判断には現地測量・崖上端下端の実測・行政協議が必要です。
#
dataset,seq,x,y
`;
  const url=URL.createObjectURL(new Blob([header+rows.map(r=>r.join(',')).join('\n')+'\n'], {type:'text/csv;charset=utf-8'}));
  downloadFile(bandFileName('csv'), url);
  setTimeout(()=>URL.revokeObjectURL(url), 1000);
}
// 結果欄の文言を行の配列にする（画像の面積の要約。新しい集計はしない）
function bandResultLines(){
  const tmp=document.createElement('div');
  // 画面の操作の一文は図面に載せない
  tmp.innerHTML=bandResultHTML().replace(/灰色の線をクリック[^。]*。/,'').replace(/<br\s*\/?>/gi,'\n');
  return (tmp.textContent||'').split('\n').map(s=>s.trim()).filter(Boolean);
}
// SVGの<text>は自動で折り返さないので、句読点・区切りの直後を優先して切る
function wrapTextJP(text, widthPx, fontSize){
  const maxChars=Math.max(6, Math.floor(widthPx/fontSize));
  const breaks=['。','、','／','/','・',' '];
  const lines=[]; let rest=text;
  while(rest.length>maxChars){
    let cut=-1;
    for(let i=maxChars;i>Math.floor(maxChars*0.5);i--){ if(breaks.includes(rest[i])){ cut=i+1; break; } }
    if(cut<0) cut=maxChars;
    lines.push(rest.slice(0,cut));
    rest=rest.slice(cut);
  }
  if(rest) lines.push(rest);
  return lines;
}
/* 提示用の図面。地図タイルは他オリジンで canvas が汚染されるので使わず、SVGを一から描いてPNGにする。
   座標は CSV と同じ cliffBandGeometry()。戻り {canvas,svgString,W,H,geo,X,Y,scale}（ダウンロードはしない） */
function buildCliffBandCanvas(){
  return new Promise((resolve,reject)=>{
    const geo=cliffBandGeometry();
    const allPts=geo.site.concat(...geo.de.map(d=>d.pts), ...geo.red, ...geo.cyan);
    if(!allPts.length){ reject(new Error('描画する図形がありません')); return; }
    const NS='http://www.w3.org/2000/svg';
    const svg=document.createElementNS(NS,'svg');
    svg.setAttribute('xmlns',NS);
    const add=(tag,a,txt)=>{const el=document.createElementNS(NS,tag);for(const k in a)el.setAttribute(k,a[k]);if(txt!=null)el.textContent=txt;svg.appendChild(el);return el;};
    const W=1000, MX=50, MT=92;
    const eMin=Math.min(...allPts.map(p=>p.e)), eMax=Math.max(...allPts.map(p=>p.e));
    const nMin=Math.min(...allPts.map(p=>p.n)), nMax=Math.max(...allPts.map(p=>p.n));
    const spanE0=Math.max(1e-6, eMax-eMin), spanN0=Math.max(1e-6, nMax-nMin);
    const padM=Math.max(3, spanE0*0.08, spanN0*0.08);   // 図形の周囲に余白（8%、最低3m）
    const spanE=spanE0+padM*2, spanN=spanN0+padM*2;
    const plotW=W-MX*2, maxPlotH=760;
    let scale=plotW/spanE, plotH=spanN*scale;
    if(plotH>maxPlotH){ scale=maxPlotH/spanN; plotH=maxPlotH; }
    const offX=MX+(plotW-spanE*scale)/2;
    const X=e=>offX+(e-(eMin-padM))*scale;
    const Y=n=>MT+((nMax+padM)-n)*scale;                  // 北=上
    const bg=add('rect',{x:0,y:0,width:W,height:2000,fill:'#ffffff'});   // 高さは全部積んでから確定
    add('text',{x:W/2,y:32,'text-anchor':'middle','font-size':21,'font-weight':700,fill:'#16212e',
      'font-family':'"Segoe UI",system-ui,"Hiragino Kaku Gothic ProN",Meiryo,sans-serif'},
      `${SITE.name} 2H影響帯（がけ条例 一次スクリーニング）`);
    add('text',{x:W/2,y:54,'text-anchor':'middle','font-size':12.5,fill:'#5b6b7a'}, `生成日時: ${new Date().toLocaleString('ja-JP')}`);
    const warn=bandOnlyWarning();
    if(warn) add('text',{x:W/2,y:84,'text-anchor':'middle','font-size':15,'font-weight':700,fill:'#c0392b'}, `⚠ ${warn}`);
    add('line',{x1:MX,y1:70,x2:W-MX,y2:70,stroke:'#dfe6ec','stroke-width':1});
    add('rect',{x:MX,y:MT,width:plotW,height:plotH,fill:'#f5f8fa',stroke:'#c7d2db','stroke-width':1});

    const points=pts=>pts.map(p=>`${X(p.e).toFixed(1)},${Y(p.n).toFixed(1)}`).join(' ');
    const rings=loops=>loops.map(l=>'M'+points(l).replace(/ /g,' L')+' Z').join(' ');   // 穴は偶奇規則で抜く
    add('polygon',{points:points(geo.site), fill:'rgba(46,204,113,0.12)', stroke:COL.site,'stroke-width':2.5,'stroke-linejoin':'round'});
    geo.de.forEach(d=>add('polygon',{points:points(d.pts), fill:'none', stroke:'#7c3aed','stroke-width':2,'stroke-dasharray':'6,4'}));
    [[geo.red,'rgba(255,59,107,0.32)','#ff3b6b'],[geo.cyan,'rgba(0,179,255,0.32)','#00b3ff']].forEach(([loops,fill,stroke])=>{
      if(loops.length) add('path',{d:rings(loops), fill, 'fill-rule':'evenodd', stroke,'stroke-width':1.5,'stroke-linejoin':'round'});
    });
    const inPlot=p=>X(p.e)>=MX && X(p.e)<=MX+plotW && Y(p.n)>=MT && Y(p.n)<=MT+plotH;
    geo.foot.forEach(path=>{ if(path.every(inPlot)) add('polyline',{points:points(path), fill:'none', stroke:'#e08a00','stroke-width':2}); });

    const naX=W-MX-28, naY=MT+40;
    add('line',{x1:naX,y1:naY+20,x2:naX,y2:naY-14,stroke:'#16212e','stroke-width':2.5});
    add('polygon',{points:`${naX-7},${naY-4} ${naX+7},${naY-4} ${naX},${naY-18}`, fill:'#16212e'});
    add('text',{x:naX,y:naY+36,'text-anchor':'middle','font-size':13,'font-weight':700,fill:'#16212e'},'北');
    let barLenM=1;
    [1,2,5,10,20,50,100,200,500,1000].forEach(v=>{ if(v<=spanE0*0.3) barLenM=v; });
    const barX0=MX+16, barY=MT+plotH-18, barPx=barLenM*scale;
    [[barX0,barY,barX0+barPx,barY],[barX0,barY-6,barX0,barY+6],[barX0+barPx,barY-6,barX0+barPx,barY+6]]
      .forEach(([x1,y1,x2,y2])=>add('line',{x1,y1,x2,y2,stroke:'#16212e','stroke-width':3}));
    add('text',{x:barX0+barPx/2,y:barY-10,'text-anchor':'middle','font-size':12,fill:'#16212e'}, `${barLenM}m`);

    const legend=[{color:'#19c37d', label:'使用可能（2H影響の外）'}];
    if(geo.red.length)  legend.push({color:'#ff3b6b', label:'崖の下になる場所（要対策）'});
    if(geo.cyan.length) legend.push({color:'#00b3ff', label:'崖の上になる場所（要対策）'});
    if(geo.foot.length) legend.push({color:'#e08a00', label:'崖下端の線', line:true});
    if(geo.de.length) legend.push({color:'#7c3aed', label:'隣接筆(D/E)外周', line:true});
    let cursorY=MT+plotH+30;
    legend.forEach((item,i)=>{
      const lx=i%2===0?MX:MX+plotW/2, ly=cursorY+Math.floor(i/2)*24;
      if(item.line) add('line',{x1:lx,y1:ly-4,x2:lx+22,y2:ly-4,stroke:item.color,'stroke-width':2.5});
      else add('rect',{x:lx,y:ly-11,width:22,height:14,fill:item.color,opacity:0.55,stroke:item.color,'stroke-width':1.5});
      add('text',{x:lx+30,y:ly+3,'font-size':13,fill:'#16212e'}, item.label);
    });
    cursorY += Math.ceil(legend.length/2)*24 + 14;
    bandResultLines().forEach((line,i)=>{
      const fs=i===0?15.5:12.5;
      wrapTextJP(line, plotW, fs).forEach(w=>{
        add('text',{x:MX,y:cursorY,'font-size':fs,'font-weight':i===0?700:400,fill:i===0?'#16212e':'#33414d'}, w);
        cursorY += fs+6;
      });
    });
    cursorY += 8;
    wrapTextJP('正式判断には現地測量・崖上端下端の実測・行政協議が必要です。', plotW, 11.5).forEach(w=>{
      add('text',{x:MX,y:cursorY,'font-size':11.5,fill:'#7a8794'}, w); cursorY += 17;
    });
    const H=Math.ceil(cursorY+16);
    svg.setAttribute('viewBox',`0 0 ${W} ${H}`); svg.setAttribute('width',W); svg.setAttribute('height',H);
    bg.setAttribute('height',H);
    const svgString=new XMLSerializer().serializeToString(svg);
    const img=new Image();
    img.onload=()=>{
      const canvas=document.createElement('canvas');
      canvas.width=W*2; canvas.height=H*2;   // 印刷しても粗くならないように2倍
      const ctx=canvas.getContext('2d');
      ctx.fillStyle='#ffffff'; ctx.fillRect(0,0,canvas.width,canvas.height);
      ctx.drawImage(img,0,0,canvas.width,canvas.height);
      resolve({canvas, svgString, W, H, geo, X, Y, scale});
    };
    img.onerror=()=>reject(new Error('SVGの画像化に失敗しました'));
    img.src='data:image/svg+xml;base64,'+btoa(unescape(encodeURIComponent(svgString)));
  });
}
async function exportCliffBandImage(){
  if(!BAND){ alert('先に「2H影響帯を生成」を実行してください。'); return; }
  let result;
  try{ result=await buildCliffBandCanvas(); }
  catch(e){ console.error(e); alert('画像の生成に失敗しました。'); return; }
  downloadFile(bandFileName('png'), result.canvas.toDataURL('image/png'));
}
