// @owns 断面の点列から崖を全部見つける（DOM・地図に触らない純関数）
/* がけの定義（静岡県建築基準条例第10条）: がけの下端を通る30度の斜線をこえる部分の、下端から最高部までが 2m を超えるもの。
   u(x)=z−tan30·x（x は低い側から測る距離）の局所最小が下端の候補で、u がその値以上の区間が「30度線をこえる部分」。
   1本の断面には崖が何本でもある（敷地の上の崖・下の川の崖・段々の地形）。低い側がどちらかで向きを選ばず、
   両向きとも走査して全部返す。向き dir は崖そのものが持つので、呼ぶ側は向きを推定しない。 */
const CliffCore=(()=>{
  const EPS_U=0.20;        // u の上下をノイズとみなす幅(m)
  const EPS_Z=0.20;        // 30度線をこえる部分の判定の許容(m)
  const LOCAL_MIN_M=2.0;   // 下端＝u がこの距離の範囲で最小
  const MERGE_GAP=1.0;     // この幅までのくぼみ・小段は同じ崖の続き(m)
  const MIN_RUN=1.0;       // 下端〜最高部の水平距離の下限(m)

  // 前後 half 点の移動平均（端は窓が欠けたまま平均する）
  function movingAverage(z,half){
    return z.map((_,i)=>{
      let s=0,c=0;
      for(let j=Math.max(0,i-half); j<=Math.min(z.length-1,i+half); j++){ s+=z[j]; c++; }
      return s/c;
    });
  }

  // x が増える向きに登る崖の候補を全部返す。x=低い側の端からの距離、z=平滑化した標高
  function scanUp(x,z,m){
    const n=x.length, u=z.map((v,i)=>v-m*x[i]);
    const maxAfter=new Array(n+1).fill(-Infinity);
    for(let i=n-1;i>=0;i--) maxAfter[i]=Math.max(maxAfter[i+1],u[i]);
    const near=(a,b)=>Math.abs(x[a]-x[b])<LOCAL_MIN_M-1e-9;
    const out=[];
    for(let k=0;k<n-1;k++){
      let isMin=true;
      for(let j=k-1; isMin && j>=0 && near(j,k); j--) if(u[j]<u[k]-EPS_U) isMin=false;
      for(let j=k+1; isMin && j<n && near(j,k); j++) if(u[j]<u[k]-EPS_U) isMin=false;
      if(!isMin || maxAfter[k+1]-u[k]<EPS_U) continue;   // 下端でない／この先で30度より急に登らない
      const over=j=>u[j]-u[k]>=-EPS_Z;                   // 30度線をこえているか
      let top=k, end=k, j=k+1;
      while(j<n){
        if(over(j)){ if(z[j]>z[top]) top=j; end=j; j++; continue; }
        let mm=j+1;                                       // 短いくぼみの先でまた線をこえるなら続きとみなす
        while(mm<n && x[mm]-x[j]<=MERGE_GAP && !over(mm)) mm++;
        if(mm<n && x[mm]-x[j]<=MERGE_GAP) j=mm; else break;
      }
      out.push({k,top,end,rise:z[top]-z[k],run:x[top]-x[k]});
    }
    return out;
  }

  /* dist[]=断面に沿う距離(m・増加順)、elev[]=標高(m)。戻り: 崖の配列（下端の dist 順）。
     要素 {foot, crest, dir, H, short}。foot/crest は添字、dir=+1 は dist が増える向きに登る崖、
     H は生値の標高差、short は「30度線をこえる部分が点列の端まで続いている」（H を過小評価しうる）。
     smoothM は平滑化の窓の全幅(m)。 */
  function find(dist,elev,{angDeg=30,minH=2,smoothM=2}={}){
    const n=dist.length;
    if(elev.length!==n) throw new Error('CliffCore.find: 距離と標高の点数が違います');
    if(!dist.every(Number.isFinite) || !elev.every(Number.isFinite)) throw new Error('CliffCore.find: 距離・標高に数値でない値があります');
    if(n<5) return [];
    const step=(dist[n-1]-dist[0])/(n-1);
    const zs=movingAverage(elev, Math.round(smoothM/step/2));
    const m=Math.tan(angDeg*Math.PI/180);
    const cliffs=[];
    for(const dir of [1,-1]){
      const idx=i=>dir>0 ? i : n-1-i;
      const x=dist.map((_,i)=>Math.abs(dist[idx(i)]-dist[idx(0)])), z=zs.map((_,i)=>zs[idx(i)]);
      const cands=scanUp(x,z,m)
        .filter(c=>c.rise>minH && c.run>=MIN_RUN && elev[idx(c.top)]-elev[idx(c.k)]>minH)
        .sort((a,b)=>b.rise-a.rise);
      const taken=[];
      for(const c of cands){
        // 同じ崖は1本にする: 下端〜上端が採用済みの崖の下端〜上端と重なる（下端が1m違うだけで上端が少し先へ延びる候補など）、
        // または下端と上端が採用済みの崖の領域（下端〜30度線をこえる部分の終わり）に入る（同じ崖の途中）
        if(taken.some(s=>(c.k<s.top && c.top>s.k) || (c.k>=s.k && c.top<=s.end))) continue;
        taken.push(c);
      }
      taken.forEach(c=>cliffs.push({foot:idx(c.k), crest:idx(c.top), dir, H:elev[idx(c.top)]-elev[idx(c.k)], short:c.end>=n-2}));
    }
    return cliffs.sort((a,b)=>a.foot-b.foot || a.dir-b.dir);
  }

  return {find};
})();
if(typeof module!=='undefined') module.exports=CliffCore;
