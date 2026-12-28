/*lazy:start mkt*/
/* 2026-12-28 市場體質主圖（站主：不要像印出來的報表，要跟未登入頁同一種質感）：一把 0～100 的刻度尺，分數停在它自己的位置上；
   下面每一項都附上算出那個分數的實際走勢。圖一律照數值比例畫，缺資料的項目不畫、不補。 */
const HS_Z=[[0,30,'空頭'],[30,45,'偏空'],[45,55,'盤整'],[55,70,'偏多'],[70,100,'多頭']];   /* 分界與 e6Draw 的 lab 相同 */
function hsRuler(score){let d='',l='';for(let i=0;i<=100;i++){const y=i%10?i%5?44:36:24,s=`M${i} 60V${y}`;if(score!=null&&i<=score)l+=s;else d+=s;}
  return `<div class="hs-rl"><svg viewBox="-.2 0 100.4 60" preserveAspectRatio="none" aria-hidden="true"><path class="d" d="${d}"/><path class="l" d="${l}"/></svg>${score==null?'':`<i class="hs-nd" style="left:${score}%"></i>`}</div>
    <div class="hs-zn">${HS_Z.map(([a,b,n])=>`<span class="${score!=null&&(score>=a&&score<b||b===100&&score>=a)?'on':''}" style="left:${a}%;width:${b-a}%">${n}<small>${a}</small></span>`).join('')}</div>`;}
/* 小走勢圖：L=[[數列,class]…] 共用同一個上下界；z 有給就畫那條基準線並納入範圍 */
function hsLine(L,z){const A=L.flatMap(x=>x[0]).filter(v=>v!=null&&isFinite(v)).concat(z==null?[]:[z]);if(A.length<2)return '';
  const lo=Math.min(...A),hi=Math.max(...A),p=(hi-lo||1)*.06,n=L[0][0].length,Y=v=>(56-(v-lo+p)/(hi-lo+2*p)*56).toFixed(2),X=i=>(i/(n-1)*100).toFixed(2);
  return `<svg class="hs-c" viewBox="0 0 100 56" preserveAspectRatio="none" aria-hidden="true">${z==null?'':`<path class="z" d="M0 ${Y(z)}H100"/>`}${L.map(([v,c])=>`<path class="${c}" d="${gapPath(v,X,Y)}"/>`).join('')}</svg>`;}
function hsBars(v){const m=Math.max(...v.map(x=>Math.abs(x||0)));if(!m)return '';const up=v.some(x=>x>0),dn=v.some(x=>x<0),z=up&&dn?28:dn?1:55,h=up&&dn?27:54,w=100/v.length;
  return `<svg class="hs-c" viewBox="0 0 100 56" preserveAspectRatio="none" aria-hidden="true">${v.map((x,i)=>x?`<rect class="${x>0?'u':'n'}" x="${(i*w+w*.14).toFixed(2)}" width="${(w*.72).toFixed(2)}" y="${(x>0?z-x/m*h:z).toFixed(2)}" height="${(Math.abs(x)/m*h).toFixed(2)}"/>`:'').join('')}<path class="z" d="M0 ${z}H100"/></svg>`;}
/* 每一項的依據圖與圖說 */
function hsWhy(n,e){const H=((e.hist||{}).series||[]),c=H.map(p=>v5Num(p.c)),L=c.length,ma=k=>c.map((_,i)=>{const w=i+1>=k?c.slice(i-k+1,i+1):[null];return w.some(v=>v==null)?null:w.reduce((a,b)=>a+b,0)/k;}),md=i=>x6Md((H[i]||{}).d);
  if(n==='趨勢'&&L>=61){const a=c.slice(-60);return [hsLine([[ma(60).slice(-60),'m2'],[ma(20).slice(-60),'m1'],[a,'p']]),`<s><i class="k p"></i>加權指數</s> <s><i class="k m1"></i>20 日線</s> <s><i class="k m2"></i>60 日線</s>`,`${v5E(md(L-60))} 起 60 個交易日`];}
  if(n==='動能'&&L>=21&&c[L-21]){const b=c[L-21],a=c.slice(-21).map(x=>x==null?null:(x/b-1)*100);return [hsLine([[a,'p']],0),'<i class="k z"></i>20 個交易日前的收盤',`${v5E(md(L-21))} 起`];}
  if(n==='廣度'){const b=e.brd||{},u=v5Num(b.advancers),d=v5Num(b.decliners),f=v5Num(b.unchanged);if(u==null||d==null||!(u+d+(f||0)))return null;
    return [`<div class="hs-br" aria-hidden="true"><i class="u" style="flex:${u}"></i><i class="f" style="flex:${f||0}"></i><i class="n" style="flex:${d}"></i></div>`,`<s><i class="k u"></i>漲 ${v5F(u,0)}</s> <s><i class="k n"></i>跌 ${v5F(d,0)}</s>`,`平盤 ${v5F(f,0)}`];}
  if(n==='資金'){const D=((e.inf||{}).days||[]).filter(x=>x&&x.foreign!=null).slice(0,5).reverse();if(D.length<2)return null;return [hsBars(D.map(x=>+x.foreign)),'外資每日買賣超',`${v5E(x6Md(D[0].date))}～${v5E(x6Md(D[D.length-1].date))}`];}
  return null;}
/* o={score,lab,say,fac,miss,ro,tone,reg,col,foot} */
function hsStage(o){const s=o.score,at=s==null?0:s;
  return `<section class="o-c12 e9 hs sg" tabindex="-1"><h2>市場體質</h2>
    <div class="hs-top${s==null?' nil':''}"><div class="hs-no" style="left:${at}%;transform:translateX(${-at}%)"><b>${s??'—'}</b><span>${o.lab}</span></div></div>${hsRuler(s)}
    <p class="hs-say">${o.say}。</p>
    <div class="hs-g n${o.fac.length}">${o.fac.map(([n,v,m])=>{const w=hsWhy(n,_x6.e);return `<div class="hs-f"><h3>${n}</h3><b style="color:${o.tone(v)}">${v}</b><span class="hs-m" aria-hidden="true"><i style="left:${v}%"></i></span>${w?`<div class="hs-w">${w[0]}</div><div class="hs-lg"><span>${w[1]}</span><span>${w[2]}</span></div>`:''}<p>${v5E(m)}</p></div>`;}).join('')||'<p class="mp-no">資料不足</p>'}</div>
    ${o.miss.length?`<p class="hs-ms">這次沒有取得：${v5E(o.miss.join('、'))}，分數只用取得的項目平均。</p>`:''}${o.reg}<div class="e9-ds">${o.foot}</div></section>`;}
/*lazy:end*/
