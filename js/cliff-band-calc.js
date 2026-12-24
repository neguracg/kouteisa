// @owns 2H影響帯の計算（崖の走査・採用・塗り・面積・断面線の選定）
/* 静岡県建築基準条例第10条: がけの下端からの水平距離ががけの高さの2倍（2H）以内。がけの上下を問わない。
   土地（敷地＋隣接筆）とその周り100mを、向きを変えた平行な断面で走査し、各断面の崖を CliffCore で全部拾う。
   2Hの向きは崖自身の向き(dir)だけで決まる: 下端から下る側＝崖の下になる場所(red)、登る側＝崖の上になる場所(cyan)。
   地図・画面の部品には触らない（canvas は面積の塗りにだけ使う）。標高は DEM.smooth、輪郭は呼び出し側の traceMaskOutline()。 */
const BandCalc=(()=>{
  const CELL=0.5;          // 面積を数えるマスの大きさ(m)
  const MARGIN=100;        // 土地の外まで走査する幅(m)。H50mまでの崖の2Hが土地へ届く
  const ROW=1.0;           // 平行な断面の間隔(m)
  const DIRS=24;           // 全方位の向きの数（180°を分ける。各断面は両向きに読むので 7.5°刻みで全周）
  const ORTH_MAX=15;       // 全方位で採る崖の条件: 断面の向きと崖の勾配の向きの差(度)。斜めの断面は遠くの高い所をHに拾う
  const NEAR_ROWS=2;       // 孤立を捨てる: 前後この本数以内の断面に
  const NEAR_M=5;          //   下端がこの距離以内の同じ向きの崖があること
  const HALF_W=0.6;        // 崖1本が受け持つ塗りの半幅(m)（断面の間隔の半分＋重なり）
  const OVERLAP_DEG=0.5;   // 向きの隙間を残さないための重なり(度)
  const LINE_SAME_DEG=45;  // 断面線を選ぶ時、この角度以内で下端がNEAR_M以内の線が既にあれば飛ばす
  const FOOT_LINE_ORTH=4.5;// 下端の線に使う崖: 崖に直角な向きに近いものだけ（全方位で線が何重にもならないように）
  const rad=d=>d*Math.PI/180;

  // 土地の座標系: 敷地の頂点の平均を原点にした東・北メートル。polys の先頭が敷地、残りが隣接筆
  function frame(siteLL, deLLs){
    const lat0=siteLL.reduce((s,p)=>s+p.lat,0)/siteLL.length, lon0=siteLL.reduce((s,p)=>s+p.lon,0)/siteLL.length;
    const mLat=111320, mLon=111320*Math.cos(rad(lat0));
    const polys=[siteLL,...deLLs].map(poly=>poly.map(p=>({e:(p.lon-lon0)*mLon, n:(p.lat-lat0)*mLat})));
    return {lat0, lon0, mLat, mLon, polys};
  }
  const toLL=(fr,e,n)=>({lat:fr.lat0+n/fr.mLat, lon:fr.lon0+e/fr.mLon});
  const zAt=(fr,e,n)=>DEM.smooth(fr.lat0+n/fr.mLat, fr.lon0+e/fr.mLon).v;

  // 走査と周りの確認に要る標高タイルを読む
  async function prepare(fr){
    const R=Math.max(...fr.polys.flat().map(p=>Math.hypot(p.e,p.n)));
    const half=R*Math.SQRT2+MARGIN+10;
    const a=toLL(fr,-half,-half), b=toLL(fr,half,half);
    await DEM.prepare({latMin:a.lat, latMax:b.lat, lonMin:a.lon, lonMax:b.lon});
  }

  // 断面の上の位置 a(m) の東・北
  function pointAt(sec,a){
    const d=rad(sec.deg), De=Math.sin(d), Dn=Math.cos(d);
    return [a*De-sec.b*Dn, a*Dn+sec.b*De];
  }

  /* 1本の断面の点を順に渡す。sec={deg:向き(北から時計回り), b:横の位置, a0:始まり, n:点数, step:点間隔}。
     標高の無い点は飛ばす。帯の計算と、断面を開く時の点列は必ずこれを通る（崖の添字がそのまま使える）。 */
  function walk(fr,sec,cb){
    for(let k=0;k<sec.n;k++){
      const [e,n]=pointAt(sec, sec.a0+k*sec.step);
      const v=zAt(fr,e,n);
      if(v!=null) cb(k*sec.step, e, n, v);
    }
  }
  // 断面を開く時の点列 [{dist,lat,lon,elev}]。asked=区切った点数
  function sectionPoints(fr,sec){
    const pts=[];
    walk(fr,sec,(dist,e,n,elev)=>pts.push({dist, ...toLL(fr,e,n), elev}));
    pts.asked=sec.n;
    return pts;
  }

  // 1つの向きの平行な断面を全部読んで、断面ごとの崖を返す
  function scan(fr,deg,prm,buf){
    const De=Math.sin(rad(deg)), Dn=Math.cos(rad(deg));
    const all=fr.polys.flat();
    const as=all.map(p=>p.e*De+p.n*Dn), bs=all.map(p=>-p.e*Dn+p.n*De);
    const a0=Math.min(...as)-MARGIN, a1=Math.max(...as)+MARGIN, b0=Math.min(...bs), b1=Math.max(...bs);
    const n=Math.floor((a1-a0)/prm.step)+1;
    if(!buf.dist || buf.dist.length<n){ buf.dist=new Float64Array(n); buf.elev=new Float64Array(n); }
    const rows=[];
    for(let b=b0;b<=b1+1e-6;b+=ROW){
      const sec={deg,b,a0,n,step:prm.step};
      let m=0;
      walk(fr,sec,(dist,e,nn,elev)=>{ buf.dist[m]=dist; buf.elev[m]=elev; m++; });
      const dist=buf.dist.subarray(0,m), elev=buf.elev.subarray(0,m);
      const cliffs=CliffCore.find(dist,elev,prm.find).map(c=>{
        const a=a0+dist[c.foot], ac=a0+dist[c.crest], [fe,fn]=pointAt(sec,a);
        return {foot:c.foot, crest:c.crest, dir:c.dir, H:c.H, short:c.short, deg, b, a, ac,
                fe, fn,                            // 下端の位置
                ue:c.dir*De, un:c.dir*Dn};         // 登る向き
      });
      rows.push({sec,cliffs});
    }
    return rows;
  }

  // 前後の断面に同じ崖（同じ向き・下端が近い）が無いものはノイズとして捨てる
  function dropIsolated(rows){
    return rows.map((row,i)=>({sec:row.sec, cliffs:row.cliffs.filter(c=>{
      for(let o=-NEAR_ROWS;o<=NEAR_ROWS;o++){
        const near=o && rows[i+o];
        if(near && near.cliffs.some(q=>q.dir===c.dir && Math.hypot(q.a-c.a,q.b-c.b)<=NEAR_M)) return true;
      }
      return false;
    })}));
  }

  // 崖の区間（下端→上端）の平均の勾配の向き（±2mの差分）と、断面の登る向きの差(度)
  function orthError(fr,c){
    const n=Math.max(4,Math.round(Math.abs(c.ac-c.a)));
    let gx=0, gy=0;
    for(let i=0;i<=n;i++){
      const [e,nn]=pointAt(c, c.a+(c.ac-c.a)*i/n);
      gx+=(zAt(fr,e+2,nn)??0)-(zAt(fr,e-2,nn)??0);
      gy+=(zAt(fr,e,nn+2)??0)-(zAt(fr,e,nn-2)??0);
    }
    const cos=(gx*c.ue+gy*c.un)/(Math.hypot(gx,gy)||1);
    return Math.acos(Math.max(-1,Math.min(1,cos)))*180/Math.PI;
  }

  /* 面積: 0.5mのマスに、崖1本ごとの台形（下端側の半幅0.6m、2H点側は向きの刻みの半分だけ広がる）を赤・シアン別に塗る。
     1本を線で塗ると向きと向きの間が扇の骨のように空く。戻り val: 0=土地の外 1=使える 2=赤 3=シアン 4=両方（行は南から）。
     面積は敷地と隣接筆を分けて数え（敷地の数字に隣の土地を混ぜない）、土地ごとに「実面積÷その土地のマス数」を
     1マスの面積にする（境界のマスの数え落としで合計が土地の面積とずれないように）。landM2=[敷地の実面積, 隣接筆の実面積] */
  function paint(fr,cliffs,mul,halfDeg,landM2){
    const all=fr.polys.flat();
    const e0=Math.floor(Math.min(...all.map(p=>p.e)))-1, n0=Math.floor(Math.min(...all.map(p=>p.n)))-1;
    const W=Math.ceil((Math.max(...all.map(p=>p.e))+1-e0)/CELL), H=Math.ceil((Math.max(...all.map(p=>p.n))+1-n0)/CELL);
    const layer=()=>{
      const cv=document.createElement('canvas'); cv.width=W; cv.height=H;
      const g=cv.getContext('2d',{willReadFrequently:true}); g.fillStyle='#000';
      return g;
    };
    const X=e=>(e-e0)/CELL, Y=n=>H-(n-n0)/CELL;
    const fill=(g,pts)=>{ g.beginPath(); pts.forEach(([e,n],i)=>i ? g.lineTo(X(e),Y(n)) : g.moveTo(X(e),Y(n))); g.closePath(); g.fill(); };
    const land=layer(), own=layer(), other=layer(), red=layer(), cyan=layer();
    fr.polys.forEach((p,i)=>{ const pts=p.map(v=>[v.e,v.n]); fill(land,pts); fill(i?other:own,pts); });
    const tan=Math.tan(rad(halfDeg));
    cliffs.forEach(c=>{
      const L=mul*c.H, w1=HALF_W+L*tan, ve=-c.un, vn=c.ue;   // (ve,vn)=断面に直角
      [[red,-1],[cyan,1]].forEach(([g,s])=>{
        const te=c.fe+s*L*c.ue, tn=c.fn+s*L*c.un;
        fill(g,[[c.fe-HALF_W*ve,c.fn-HALF_W*vn],[te-w1*ve,tn-w1*vn],[te+w1*ve,tn+w1*vn],[c.fe+HALF_W*ve,c.fn+HALF_W*vn]]);
      });
    });
    const read=g=>g.getImageData(0,0,W,H).data;
    const dl=read(land), ds=read(own), dn=read(other), dr=read(red), dc=read(cyan);
    const val=new Uint8Array(W*H), count=[[0,0,0,0,0],[0,0,0,0,0]];   // [敷地, 隣接筆][値]
    for(let y=0;y<H;y++) for(let x=0;x<W;x++){
      const k=(y*W+x)*4+3;
      if(dl[k]<128) continue;
      const v=dr[k]>=128 ? (dc[k]>=128?4:2) : (dc[k]>=128?3:1);
      val[(H-1-y)*W+x]=v; count[ds[k]>=dn[k]?0:1][v]++;
    }
    const parts=count.map((c,i)=>{
      const cells=c[1]+c[2]+c[3]+c[4], unit=cells ? landM2[i]/cells : 0;
      return {land:cells*unit, usable:c[1]*unit, red:c[2]*unit, cyan:c[3]*unit, both:c[4]*unit};
    });
    const sum=key=>parts[0][key]+parts[1][key];
    return {grid:{val,W,H,e0,n0,cell:CELL},
            areas:{land:sum('land'), usable:sum('usable'), red:sum('red'), cyan:sum('cyan'), both:sum('both'),
                   site:parts[0], neighbor:fr.polys.length>1 ? parts[1] : null}};
  }

  // 崖の赤・シアンの範囲が土地に掛かるか（塗った台形の中心線と両端を0.5mごとに見る）
  function touches(grid,c,mul,halfDeg,side){
    const {val,W,H,e0,n0,cell}=grid;
    const L=mul*c.H, tan=Math.tan(rad(halfDeg)), ve=-c.un, vn=c.ue;
    for(let d=0;d<=L;d+=cell){
      const w=HALF_W+d*tan-cell/2;
      for(const off of [0,-w,w]){
        const x=Math.floor((c.fe+side*d*c.ue+off*ve-e0)/cell), y=Math.floor((c.fn+side*d*c.un+off*vn-n0)/cell);
        if(x>=0 && x<W && y>=0 && y<H && val[y*W+x]) return true;
      }
    }
    return false;
  }

  // 赤(値2,4)・シアン(値3,4)の範囲の輪郭（土地の内側で切った形。穴は別の輪郭）。一直線上の点は省く
  function outlines(grid,values){
    const {val,W,H,e0,n0,cell}=grid;
    const inMask=(r,c)=>r>=0 && r<H && c>=0 && c<W && values.includes(val[r*W+c]);
    return traceMaskOutline(inMask,H,W,cell,e0+cell/2,n0+cell/2).map(loop=>loop.filter((p,i)=>{
      const a=loop[(i+loop.length-1)%loop.length], b=loop[(i+1)%loop.length];
      return Math.abs((p[0]-a[0])*(b[1]-p[1])-(p[1]-a[1])*(b[0]-p[0]))>1e-6;
    }));
  }

  // 下端の線: 同じ向きの隣の断面の崖へ、下端が近ければつなぐ
  function footLines(dirRows,keep){
    const segs=[];
    dirRows.forEach(rows=>rows.forEach((row,i)=>row.cliffs.filter(keep).forEach(c=>{
      const next=rows[i+1]; if(!next) return;
      let best=null, bd=NEAR_M;
      next.cliffs.filter(keep).forEach(q=>{ if(q.dir===c.dir){ const d=Math.hypot(q.fe-c.fe,q.fn-c.fn); if(d<=bd){ bd=d; best=q; } } });
      if(best) segs.push([[c.fe,c.fn],[best.fe,best.fn]]);
    })));
    return segs;
  }

  /* 全方位の断面線: 土地に掛かる崖を、崖に直角に近い順に、近くに同じ向きの線が無ければ採る。
     線は赤の2H点〜シアンの2H点（崖の上端が遠ければ上端）。並びは隣へ隣へとたどる順（←→キー） */
  function pickLines(cands,mul){
    const cos=Math.cos(rad(LINE_SAME_DEG)), cellOf=(e,n)=>`${Math.floor(e/NEAR_M)},${Math.floor(n/NEAR_M)}`;
    const taken=new Map(), lines=[];
    [...cands].sort((p,q)=>p.c.orth-q.c.orth || q.c.H-p.c.H).forEach(cand=>{
      const c=cand.c, ce=Math.floor(c.fe/NEAR_M), cn=Math.floor(c.fn/NEAR_M);
      for(let i=-1;i<=1;i++) for(let j=-1;j<=1;j++){
        if((taken.get(`${ce+i},${cn+j}`)||[]).some(q=>q.ue*c.ue+q.un*c.un>cos && Math.hypot(q.fe-c.fe,q.fn-c.fn)<=NEAR_M)) return;
      }
      const key=cellOf(c.fe,c.fn);
      if(!taken.has(key)) taken.set(key,[]);
      taken.get(key).push(c);
      const back=mul*c.H, fwd=Math.max(mul*c.H, Math.abs(c.ac-c.a));
      lines.push({row:cand.row, src:c, ends:[[c.fe-back*c.ue,c.fn-back*c.un],[c.fe+fwd*c.ue,c.fn+fwd*c.un]]});
    });
    const ordered=[], rest=lines.slice();
    let at=rest.reduce((best,l,i)=>(l.src.fe-l.src.fn)<(rest[best].src.fe-rest[best].src.fn)?i:best,0);
    while(rest.length){
      const cur=rest.splice(at,1)[0];
      ordered.push(cur);
      let bd=Infinity;
      rest.forEach((l,i)=>{ const d=Math.hypot(l.src.fe-cur.src.fe,l.src.fn-cur.src.fn); if(d<bd){ bd=d; at=i; } });
    }
    return ordered;
  }

  /* 帯を計算する。
     opt={siteLL, deLLs, landM2:[敷地の実面積, 隣接筆の実面積], mode:'all'|'line', bearing(line の断面の向き。度), offsetDeg(全方位の開始角),
          params:{angDeg,minH,smoothM,mul,step}, onProgress(済んだ向き,全体)=>Promise, cancelled()=>bool}
     戻り null=中止。 */
  async function compute(opt){
    const {siteLL,deLLs,landM2,mode,bearing=0,offsetDeg=0,params,onProgress,cancelled}=opt;
    const fr=frame(siteLL,deLLs);
    await prepare(fr);
    const degs=mode==='all' ? [...Array(DIRS).keys()].map(i=>offsetDeg+i*180/DIRS) : [bearing];
    const prm={step:params.step, find:{angDeg:params.angDeg, minH:params.minH, smoothM:params.smoothM}};
    const buf={}, dirRows=[];
    for(let i=0;i<degs.length;i++){
      if(onProgress) await onProgress(i,degs.length);
      if(cancelled && cancelled()) return null;
      const rows=dropIsolated(scan(fr,degs[i],prm,buf));
      if(mode==='all') rows.forEach(row=>{ row.cliffs=row.cliffs.filter(c=>(c.orth=orthError(fr,c))<=ORTH_MAX); });
      else rows.forEach(row=>row.cliffs.forEach(c=>{ c.orth=0; }));
      dirRows.push(rows);
    }
    const halfDeg=mode==='all' ? 180/DIRS/2+OVERLAP_DEG : 0;
    const cliffs=dirRows.flatMap(rows=>rows.flatMap(row=>row.cliffs));
    const {grid,areas}=paint(fr,cliffs,params.mul,halfDeg,landM2);
    cliffs.forEach(c=>{ c.red=touches(grid,c,params.mul,halfDeg,-1); c.cyan=touches(grid,c,params.mul,halfDeg,1); });
    const onLand=c=>c.red||c.cyan;
    // 断面線: 全方位は崖に直角な短い線を選ぶ。向き指定は1m刻みの断面そのまま（土地を横切る線）
    const lines=mode==='all'
      ? pickLines(dirRows.flatMap(rows=>rows.flatMap(row=>row.cliffs.filter(onLand).map(c=>({row,c})))), params.mul)
      : dirRows[0].map(row=>({row, src:row.cliffs.filter(onLand).sort((p,q)=>q.H-p.H)[0]||null, ends:null}));
    return {mode, bearing:mode==='all'?null:bearing, frame:fr, params, grid, areas, lines,
            count:cliffs.filter(onLand).length,
            shortCount:cliffs.filter(c=>onLand(c) && c.short).length,   // 30度超が走査の端まで続き、崖高を小さく見積もりうる崖
            red:outlines(grid,[2,4]), cyan:outlines(grid,[3,4]),
            foot:footLines(dirRows, c=>onLand(c) && c.orth<=(mode==='all'?FOOT_LINE_ORTH:ORTH_MAX))};
  }

  return {compute, sectionPoints, pointAt, toLL};
})();
