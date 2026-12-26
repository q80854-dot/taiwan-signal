/* ===== 2026-12-27 ETF 專區：官方行情＋證交所基金基本資料（/api/etf）。上櫃沒有官方彙總表，指數與規模顯示「—」。 */
var _etf={st:'',d:null,cat:'all',q:'',k:'value',dir:-1,n:40};
const ETF_COL=[['value','成交金額'],['price','價格'],['change_pct','漲跌幅'],['size','規模估算']];
async function etfLoad(force){
  if(_etf.st==='load'||(!force&&_etf.st==='ok'&&Date.now()-_etf.t<12e4)){etfDraw();return;}
  const g=_sessGen;_etf.st='load';etfDraw();
  const d=await rsJson('/api/etf').catch(()=>null);if(g!==_sessGen)return;
  if(d&&Array.isArray(d.items)){_etf.d=d;_etf.st='ok';_etf.t=Date.now();if(d.info_pending&&!_etf.again){_etf.again=1;setTimeout(()=>{if(window._curPage==='etf')etfLoad(1);},8000);}}
  else _etf.st='err';
  etfDraw();
}
/* 篩選與排序：缺值一律排最後，不當成 0 */
function etfPick(L,o){
  const q=o.q.trim().toUpperCase().replace(/台/g,'臺'),nq=s=>String(s||'').toUpperCase().replace(/台/g,'臺');
  return L.filter(r=>(o.cat==='all'||r.cat===o.cat)&&(!q||nq(r.code).startsWith(q)||nq(r.name).includes(q)||nq(r.index).includes(q)))
    .sort((a,b)=>{const x=a[o.k],y=b[o.k];if(x==null||y==null)return x==null&&y==null?(a.code<b.code?-1:1):x==null?1:-1;return (x-y)*o.dir||(a.code<b.code?-1:1);});
}
const etfAmt=v=>v==null?'—':v>=1e12?v3Fmt(v/1e12,2)+' 兆':v>=1e8?v3Fmt(v/1e8,v>=1e10?0:1)+' 億':v3Fmt(v/1e4,0)+' 萬';
function etfSet(k,v){_etf[k]=v;_etf.n=40;etfList();}
function etfSort(k){if(_etf.k===k)_etf.dir*=-1;else{_etf.k=k;_etf.dir=-1;}_etf.n=40;etfList();}
function etfDraw(){
  const el=document.getElementById('etf');if(!el)return;el.className='v4o';
  if(!_etf.d){el.innerHTML=`<section class="o-card"><div class="o-cb"><p class="etf-no">${_etf.st==='err'?'ETF 資料暫時讀不到。<button type="button" class="btn sm" onclick="etfLoad(1)">重新讀取</button>':'讀取中…'}</p></div></section>`;return;}
  if(!document.getElementById('etf-q'))el.innerHTML=`<section class="o-card etf-c"><div class="o-cb"><input id="etf-q" type="search" autocomplete="off" aria-label="搜尋 ETF" placeholder="輸入代號、名稱或追蹤指數" oninput="etfSet('q',this.value)"><div class="etf-f" id="etf-f" role="group" aria-label="ETF 類型"></div></div><div id="etf-b"></div></section>`;
  document.getElementById('etf-q').value=_etf.q;etfList();
}
function etfList(){
  const b=document.getElementById('etf-b'),f=document.getElementById('etf-f'),d=_etf.d;if(!b||!f||!d)return;
  const cnt={};d.items.forEach(r=>{cnt[r.cat]=(cnt[r.cat]||0)+1;});
  f.innerHTML=[['all','全部',d.items.length],...Object.entries(d.cats||{}).filter(([k])=>cnt[k]).map(([k,n])=>[k,n,cnt[k]])].map(([k,n,c])=>`<button type="button" class="${_etf.cat===k?'on':''}" aria-pressed="${_etf.cat===k}" onclick="etfSet('cat','${k}')">${v5E(n)} <b>${c}</b></button>`).join('');
  const L=etfPick(d.items,_etf),dates=L.map(r=>r.quote_date).filter(Boolean).sort(),day=dates[dates.length-1]||'',md=x=>x?x.slice(5,10).replace('-','/'):'日期不明';
  const th=ETF_COL.map(([k,n])=>`<th class="r etf-${k}" aria-sort="${_etf.k===k?(_etf.dir<0?'descending':'ascending'):'none'}"><button type="button" onclick="etfSort('${k}')">${n}${_etf.k===k?(_etf.dir<0?' ▼':' ▲'):''}</button></th>`).join('');
  b.innerHTML=`<div class="etf-m">${L.length} 檔${day?` · ${v5E(md(day))} 價格`:''}<label class="etf-s">排序<select onchange="etfSort2(this.value)">${ETF_COL.map(([k,n])=>`<option value="${k}"${_etf.k===k?' selected':''}>${n}</option>`).join('')}</select></label></div>`+(L.length?`<table class="tbl etf-t"><thead><tr><th>ETF</th>${th}<th class="r etf-ex">近期除息</th></tr></thead><tbody>${L.slice(0,_etf.n).map(r=>`<tr>
    <td><button type="button" class="rec-a" onclick="goToInstrument('${jsA(r.code)}')"><b>${v5E(r.name||r.code)}</b><small>${v5E(r.code)}${_etf.cat==='all'?`<i class="etf-c"> · ${v5E((d.cats||{})[r.cat]||'')}</i>`:''}${r.fx?' · 外幣計價':''}</small>${r.index?`<small class="etf-i">${v5E(r.index)}</small>`:''}${r.ex_date?`<small class="etf-x">${v5E(md(r.ex_date))} 除息${r.ex_cash!=null?` ${v3Fmt(r.ex_cash)} 元`:''}</small>`:''}</button></td>
    <td class="r etf-value">${etfAmt(r.value)}</td><td class="r etf-price">${v3Fmt(r.price)}${r.price!=null&&r.quote_date!==day?`<small>${v5E(md(r.quote_date))}</small>`:''}</td><td class="r etf-change_pct ${r.change_pct==null?'':v3Cls(r.change_pct)}">${r.change_pct==null?'—':(r.change_pct>0?'+':r.change_pct<0?'−':'')+v3Fmt(Math.abs(r.change_pct))+'%'}</td><td class="r etf-size">${etfAmt(r.size)}</td><td class="r etf-ex">${r.ex_date?`${v5E(md(r.ex_date))}${r.ex_cash!=null?`<small>${v3Fmt(r.ex_cash)} 元</small>`:''}`:'—'}</td></tr>`).join('')}</tbody></table>${L.length>_etf.n?`<div class="etf-more"><button type="button" class="btn" onclick="_etf.n+=40;etfList()">再顯示 ${Math.min(40,L.length-_etf.n)} 檔（還有 ${L.length-_etf.n} 檔）</button></div>`:''}`:'<p class="etf-no">沒有符合的 ETF，換個關鍵字或類型試試。</p>')
    +`<p class="etf-n">${d.info_pending?'基本資料還在讀取，分類與規模稍後補上。':d.info_date?`基本資料：證交所 ${v5E(d.info_date.replace(/-/g,'/'))} 出表${d.info_stale?'（這次讀不到新的，沿用這一份）':''}，只有上市 ETF；上櫃 ETF 的追蹤指數與規模沒有官方彙總表，顯示「—」。`:'基本資料這次讀不到，追蹤指數與規模顯示「—」。'}規模估算＝發行單位數 × 市價，不是官方淨資產。${(d.ex_missing||[]).length?`除息：${v5E(d.ex_missing.join('、'))}名單這次讀不到。`:'近期除息為公告中的未來三週。'}折溢價與內扣費用目前沒有合適的公開資料來源，不列出。</p>`;
}
function etfSort2(k){_etf.k=k;_etf.dir=-1;_etf.n=40;etfList();}
