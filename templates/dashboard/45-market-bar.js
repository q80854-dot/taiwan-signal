/* ===== 2026-12-27 頂部市場列：加權、上櫃、外資（站主另有 VIX、標普 500、美元指數）。
   資料就是每頁都在更新的 /api/state，不另外抓；會員拿不到的項目後端已拿掉，這裡沒有就不畫。
   最前面標加權指數的資料日期，日期不同的項目另外標自己的；沒有數字顯示「—」，沒有日期寫「日期不明」。總覽頁本來就有同樣數字，不重複顯示。 */
const MKB=[['twii','加權'],['tpex','上櫃'],['vix','VIX'],['sp500','標普 500'],['dxy','美元指數']];
function mkbDay(x){
  let s=String((x&&(x.date||x.asof))||'');
  if(/^\d{8}$/.test(s))s=s.slice(0,4)+'-'+s.slice(4,6)+'-'+s.slice(6);
  if(/T\d/.test(s)){const t=new Date(s);if(isNaN(t))return '';s=t.toLocaleDateString('sv-SE',{timeZone:'Asia/Taipei'});}
  return /^\d{4}-\d{2}-\d{2}/.test(s)?s.slice(5,7)+'/'+s.slice(8,10):'';
}
function mkbItems(mo){
  const ix=(mo&&mo.index)||{},out=[],num=v=>typeof v==='number'&&isFinite(v);
  MKB.forEach(([k,n])=>{
    const x=ix[k];if(!x&&k!=='twii'&&k!=='tpex')return;
    const ok=!!x&&num(x.price)&&x.price>0,c=ok&&num(x.chg)?x.chg:null;
    out.push({k,n,v:ok?v3Fmt(x.price):'—',c:c==null?'':v3Arr(c)+v3Fmt(Math.abs(c))+'%',s:c,d:ok?(mkbDay(x)||'日期不明'):'',to:'market'});
    if(k==='tpex'){const f=(mo&&mo.foreign)||{},a=num(f.net_buy_twd)?f.net_buy_twd/1e8:null;
      out.push({k:'foreign',n:'外資',v:a==null?'—':(a>0?'買超 ':a<0?'賣超 ':'')+v3Fmt(Math.abs(a),1)+' 億',c:'',s:a,d:a==null?'':(mkbDay(f)||'日期不明'),to:'marketoverview'});}
  });
  return out;
}
function mkbPlace(){   /* 一律在內容最上面：頂列疊在內容上，往下捲就讓出畫面 */
  const el=document.getElementById('mkb'),c=document.getElementById('content');
  if(el&&c&&el.parentNode!==c)c.insertBefore(el,c.firstChild);
}
function mkbDraw(d){
  const el=document.getElementById('mkb');if(!el)return;
  const mo=d&&d.market_overview;if(!mo){el.hidden=true;el.textContent='';return;}
  mkbPlace();
  const L=mkbItems(mo),h=mkbHtml(L);
  if(el._h!==h){el._h=h;el.innerHTML=h;}
  el.hidden=false;mkbFit();
}
/* 放不下的項目整項不顯示，不切半個數字 */
function mkbFit(){
  const el=document.getElementById('mkb');if(!el||el.hidden||!el.offsetWidth)return;
  const B=[...el.querySelectorAll('button')],top=B.length?B[0].offsetTop:0;
  B.forEach(b=>b.classList.toggle('off',b.offsetTop>top+8));
}
function mkbHtml(L){
  const d0=L[0].d;
  return (d0?`<small class="mkb-d">${escH(d0)}</small>`:'')+L.map(x=>`<button type="button" onclick="go('${x.to}')"><span>${escH(x.n)}</span><b class="${x.k==='foreign'?v3Cls(x.s):''}">${escH(x.v)}</b>${x.c?`<em class="${v3Cls(x.s)}">${escH(x.c)}</em>`:''}${x.d&&x.d!==d0?`<small>${escH(x.d)}</small>`:''}</button>`).join('');
}
if(window.addEventListener)window.addEventListener('resize',mkbFit,{passive:true});
