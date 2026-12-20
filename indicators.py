"""
indicators.py — 台股波段版 v1.0
修正：EMA 改用 120MA(半年線)、RSI 改 Wilder 法、MACD 改 12/26/9
"""
import math, logging
from config import INDICATOR_PARAMS as P

logger = logging.getLogger(__name__)

def ema(prices, period):
    if not prices or len(prices) < period: return None
    k = 2 / (period + 1); v = prices[0]
    for p in prices[1:]: v = p * k + v * (1 - k)
    return round(v, 6)

def ema_series(prices, period):
    if not prices or len(prices) < period: return [None] * len(prices)
    k = 2 / (period + 1); r = [None] * len(prices); r[0] = prices[0]
    for i in range(1, len(prices)): r[i] = prices[i] * k + r[i-1] * (1 - k)
    return r

def sma(prices, period):
    if not prices or len(prices) < period: return None
    return round(sum(prices[-period:]) / period, 6)

def stdev(prices, period):
    if not prices or len(prices) < period: return None
    sub = prices[-period:]; m = sum(sub) / period
    return round(math.sqrt(sum((x-m)**2 for x in sub) / period), 6)

def calc_ema_system(closes):
    fast=P.get("ema_fast",10); mid=P.get("ema_mid",20)
    slow=P.get("ema_slow",60); trend=P.get("ema_trend",120)
    need = trend + 5
    if len(closes) < need:
        return {"valid":False,"reason":f"數據不足（需{need}根）"}
    ef=ema(closes,fast); em=ema(closes,mid); es=ema(closes,slow); et=ema(closes,trend)
    if None in (ef,em,es,et): return {"valid":False,"reason":"EMA計算失敗"}
    price = closes[-1]
    if ef>em>es>et:   alignment,bias,score="完美多頭排列","bullish",3
    elif ef>em>es:    alignment,bias,score="多頭排列","bullish",2
    elif ef>em:       alignment,bias,score="短線偏多","bullish",1
    elif ef<em<es<et: alignment,bias,score="完美空頭排列","bearish",-3
    elif ef<em<es:    alignment,bias,score="空頭排列","bearish",-2
    elif ef<em:       alignment,bias,score="短線偏空","bearish",-1
    else:             alignment,bias,score="混亂","neutral",0
    ef_p=ema(closes[:-1],fast); em_p=ema(closes[:-1],mid); cross="無交叉"
    if ef_p and em_p:
        if ef_p<em_p and ef>em: cross="金叉（EMA穿越）"
        elif ef_p>em_p and ef<em: cross="死叉（EMA跌破）"
    return {"valid":True,"e9":ef,"e21":em,"e50":es,"e200":et,
            "e_fast":ef,"e_mid":em,"e_slow":es,"e_trend":et,"e120":et,
            "alignment":alignment,"bias":bias,"score":score,"cross":cross,
            "above_e21":price>em,"above_e50":price>es,"above_e200":price>et}

def calc_rsi(closes):
    period=P.get("rsi_period",14)
    if len(closes)<period+2: return {"valid":False,"reason":"數據不足"}
    deltas=[closes[i]-closes[i-1] for i in range(1,len(closes))]
    gains=[max(d,0) for d in deltas]; losses=[max(-d,0) for d in deltas]
    ag=sum(gains[:period])/period; al=sum(losses[:period])/period
    for i in range(period,len(gains)):
        ag=(ag*(period-1)+gains[i])/period; al=(al*(period-1)+losses[i])/period
    rsi=100.0 if al==0 else round(100-100/(1+ag/al),2)
    bz=P.get("rsi_bull_zone",50); brz=P.get("rsi_bear_zone",50)
    if rsi>=P.get("rsi_overbought",70):   status,bias,score="超買","bearish_warning",-1
    elif rsi<=P.get("rsi_oversold",30):   status,bias,score="超賣","bullish_warning",1
    elif rsi>=bz:                         status,bias,score="多頭健康區","bullish",1
    elif rsi<=brz:                        status,bias,score="空頭健康區","bearish",-1
    else:                                 status,bias,score="中性","neutral",0
    return {"valid":True,"value":rsi,"status":status,"bias":bias,"zone":bias,"score":score}

def calc_rsi_divergence(closes,lookback=20):
    if len(closes)<lookback+20: return {"valid":False}
    recent=closes[-lookback:]; rsi_vals=[]
    for i in range(len(closes)-lookback,len(closes)):
        r=calc_rsi(closes[:i+1]); rsi_vals.append(r.get("value",50) if r.get("valid") else 50)
    if len(rsi_vals)<lookback: return {"valid":False}
    pl=min(recent[-10:]); ph=max(recent[-10:])
    rl=min(rsi_vals[-10:]); rh=max(rsi_vals[-10:])
    ppl=min(recent[:10]); pph=max(recent[:10])
    prl=min(rsi_vals[:10]); prh=max(rsi_vals[:10])
    bull=pl<ppl and rl>prl; bear=ph>pph and rh<prh
    if bull: t,s,sc="多頭背離","底部反轉信號",2
    elif bear: t,s,sc="空頭背離","頂部反轉信號",-2
    else: t,s,sc="無背離","",0
    return {"valid":True,"type":t,"signal":s,"score":sc,"bullish_divergence":bull,"bearish_divergence":bear}

def calc_macd(closes):
    fp=P.get("macd_fast",12); sp=P.get("macd_slow",26); sigp=P.get("macd_signal",9)
    if len(closes)<sp+sigp+5: return {"valid":False,"reason":"數據不足"}
    ef=ema_series(closes,fp); es=ema_series(closes,sp)
    ml=[ef[i]-es[i] for i in range(len(closes)) if ef[i] is not None and es[i] is not None]
    if len(ml)<sigp+2: return {"valid":False,"reason":"MACD數據不足"}
    sig=ema(ml,sigp)
    if sig is None: return {"valid":False}
    cur=ml[-1]; hist=round(cur-sig,6)
    # ★ 修正：2026-09-19——稽核發現這裡用 `if prev_sig`（truthy檢查）而不是
    # `if prev_sig is not None`。prev_sig 是EMA計算出來的浮點數，理論上可能剛好
    # 算出 0.0（雖然極罕見）——這種情況下 `if prev_sig` 會判定為False，跟「prev_sig
    # 真的是None（資料不足）」混在一起處理，導致 prev_hist 被硬設成0、cross（金叉/
    # 死叉判斷）被跳過，即使當下數據其實足夠、也算出了一個合法的0.0。改成明確用
    # `is not None`，只把「真的沒算出來」跟「算出來剛好是0」分開處理。
    prev_sig=ema(ml[:-1],sigp); prev_hist=(ml[-2]-prev_sig) if prev_sig is not None and len(ml)>=2 else 0
    hg=hist>prev_hist; hp=hist>0
    if hp and hg:   status,bias,score="多頭動能增強","bullish",2
    elif hp:        status,bias,score="多頭動能減弱","bullish_weak",1
    elif not hg:    status,bias,score="空頭動能增強","bearish",-2
    else:           status,bias,score="空頭動能減弱","bearish_weak",-1
    cross="無交叉"
    if prev_sig is not None and len(ml)>=2:
        ph=ml[-2]-prev_sig
        if ph<0 and hist>0: cross="MACD金叉"
        elif ph>0 and hist<0: cross="MACD死叉"
    return {"valid":True,"macd":round(cur,6),"signal":round(sig,6),"histogram":hist,
            "status":status,"bias":bias,"score":score,"cross":cross,"hist_growing":hg}

def calc_atr(highs,lows,closes):
    period=P.get("atr_period",14)
    if len(closes)<period+2: return {"valid":False,"reason":"數據不足"}
    trs=[max(highs[i]-lows[i],abs(highs[i]-closes[i-1]),abs(lows[i]-closes[i-1])) for i in range(1,len(closes))]
    if len(trs)<period: return {"valid":False}
    atr=sum(trs[:period])/period
    for tr in trs[period:]: atr=(atr*(period-1)+tr)/period
    return {"valid":True,"value":round(atr,4),"pct":round(atr/closes[-1]*100,2) if closes[-1] else 0,"price":closes[-1]}

def calc_adx(highs,lows,closes,period=None):
    period=period or P.get("adx_period",14); n=len(closes)
    if n<period*2+5:
        return {"valid":False,"reason":"數據不足","value":0,"trend":"無趨勢","strong":False,"bias":"neutral","pdi":0,"ndi":0,"score":-1}
    tr_list,pdm_list,ndm_list=[],[],[]
    for i in range(1,n):
        h,l,pc=highs[i],lows[i],closes[i-1]
        tr=max(h-l,abs(h-pc),abs(l-pc))
        up=highs[i]-highs[i-1]; dn=lows[i-1]-lows[i]
        pdm_list.append(up if (up>dn and up>0) else 0)
        ndm_list.append(dn if (dn>up and dn>0) else 0)
        tr_list.append(tr)
    def wilder(data,p):
        s=sum(data[:p]); result=[s]
        for v in data[p:]: s=s-s/p+v; result.append(s)
        return result
    atr14=wilder(tr_list,period); pdm14=wilder(pdm_list,period); ndm14=wilder(ndm_list,period)
    dx_list,pdi_list,ndi_list=[],[],[]
    for i in range(len(atr14)):
        a=atr14[i]
        if a==0: continue
        pdi=100*pdm14[i]/a; ndi=100*ndm14[i]/a
        pdi_list.append(pdi); ndi_list.append(ndi)
        dsum=pdi+ndi; dx_list.append(100*abs(pdi-ndi)/dsum if dsum!=0 else 0)
    if len(dx_list)<period:
        return {"valid":False,"reason":"DX不足","value":0,"trend":"無趨勢","strong":False,"bias":"neutral","pdi":0,"ndi":0,"score":-1}
    # ★ 修正：2026-10-05——原本 ADX 直接取最後 14 個 DX 的「簡單平均」，不是 Wilder 定義
    # （第一個 ADX＝前 14 個 DX 的平均，之後 ADX=(前ADX×13+當期DX)/14 遞迴平滑）。
    # 數值會和看盤軟體（TradingView／券商 App）對不上，使用者拿來比對時會看到差異。
    # 改成標準 Wilder 平滑，DI 與 DX 公式本來就是標準的，維持不變。
    adx_val=sum(dx_list[:period])/period
    for dx in dx_list[period:]:
        adx_val=(adx_val*(period-1)+dx)/period
    adx_val=round(adx_val,2)
    pdi_val=round(pdi_list[-1],2) if pdi_list else 0
    ndi_val=round(ndi_list[-1],2) if ndi_list else 0
    if adx_val>=35:   trend,score="強趨勢",2
    elif adx_val>=25: trend,score="趨勢中",1
    elif adx_val>=20: trend,score="弱趨勢",0
    else:             trend,score="無趨勢",-1
    return {"valid":True,"value":adx_val,"pdi":pdi_val,"ndi":ndi_val,"trend":trend,"score":score,
            "bias":"bullish" if pdi_val>ndi_val else "bearish","strong":adx_val>=25}

def calc_bollinger(closes):
    period=P.get("bb_period",20)
    if len(closes)<period: return {"valid":False}
    ma=sma(closes,period); sd=stdev(closes,period)
    if ma is None or sd is None: return {"valid":False}
    mult=P.get("bb_std",2); upper=round(ma+mult*sd,4); lower=round(ma-mult*sd,4)
    price=closes[-1]; bw=round((upper-lower)/ma*100,2) if ma else 0
    squeeze=bw<3.0
    if price>=upper:   pos,bias,score="突破上軌","overbought",-1
    elif price<=lower: pos,bias,score="突破下軌","oversold",1
    elif price>ma:     pos,bias,score="中軌上方","bullish",1
    else:              pos,bias,score="中軌下方","bearish",-1
    if squeeze and pos in ("突破上軌","突破下軌"): score=2 if pos=="突破下軌" else -2
    return {"valid":True,"upper":upper,"mid":ma,"lower":lower,"price":price,
            "position":pos,"bias":bias,"score":score,"bandwidth":bw,"squeeze":squeeze}

def calc_support_resistance(highs,lows,closes,lookback=None):
    if lookback is None: lookback=P.get("support_lookback",60)
    lookback=min(lookback,len(closes))
    if lookback<5: return {"valid":False}
    rh=highs[-lookback:]; rl=lows[-lookback:]; price=closes[-1]
    resistances=[rh[i] for i in range(2,len(rh)-2) if rh[i]>rh[i-1] and rh[i]>rh[i-2] and rh[i]>rh[i+1] and rh[i]>rh[i+2]]
    supports=[rl[i] for i in range(2,len(rl)-2) if rl[i]<rl[i-1] and rl[i]<rl[i-2] and rl[i]<rl[i+1] and rl[i]<rl[i+2]]
    above=[r for r in resistances if r>price]; below=[s for s in supports if s<price]
    nr=min(above,default=None); ns=max(below,default=None)
    return {"valid":True,
            "nearest_resistance":round(nr,2) if nr else None,
            "nearest_support":round(ns,2) if ns else None,
            "all_resistances":[round(r,2) for r in sorted(above)[:3]],
            "all_supports":[round(s,2) for s in sorted(below,reverse=True)[:3]],
            "distance_to_res":round((nr-price)/price*100,2) if nr and price else None,
            "distance_to_sup":round((price-ns)/price*100,2) if ns and price else None}

def calc_fibonacci(highs,lows,closes,lookback=None):
    if lookback is None: lookback=P.get("support_lookback",60)
    lookback=min(lookback,len(closes))
    if lookback<5: return {"valid":False}
    rh=highs[-lookback:]; rl=lows[-lookback:]
    sh=max(rh); sl=min(rl); price=closes[-1]; diff=sh-sl
    if diff==0: return {"valid":False}
    uptrend=rl.index(sl)<rh.index(sh)
    fib_levels=P.get("fib_levels",[0.236,0.382,0.5,0.618,0.786])
    levels={f"fib_{int(fib*1000)}":round((sh-diff*fib if uptrend else sl+diff*fib),2) for fib in fib_levels}
    all_lv=list(levels.values()); above=[lv for lv in all_lv if lv>price]; below=[lv for lv in all_lv if lv<price]
    return {"valid":True,"swing_high":round(sh,2),"swing_low":round(sl,2),"uptrend":uptrend,"levels":levels,
            "nearest_above":min(above,default=None),"nearest_below":max(below,default=None),
            "key_level_236":levels.get("fib_236"),"key_level_382":levels.get("fib_382"),"key_level_618":levels.get("fib_618")}

def calc_candlestick_patterns(opens,highs,lows,closes):
    if len(closes)<3: return {"valid":False}
    o,h,l,c=opens[-1],highs[-1],lows[-1],closes[-1]
    o2,_,_,c2=opens[-2],highs[-2],lows[-2],closes[-2]
    body=abs(c-o); total=h-l if h>l else 0.0001; ul=h-max(c,o); ll=min(c,o)-l
    patterns=[]
    if ll>2*body and ul<0.1*total and c>o: patterns.append({"name":"錘子線","type":"bullish","strength":2})
    if ul>2*body and ll<0.1*total and c<o: patterns.append({"name":"流星","type":"bearish","strength":2})
    if c2<o2 and c>o and c>o2 and o<c2:   patterns.append({"name":"多頭吞噬","type":"bullish","strength":3})
    if c2>o2 and c<o and c<o2 and o>c2:   patterns.append({"name":"空頭吞噬","type":"bearish","strength":3})
    if body<total*0.1:                     patterns.append({"name":"十字星","type":"neutral","strength":1})
    if c>o and body>total*0.7:             patterns.append({"name":"大陽線","type":"bullish","strength":2})
    if c<o and body>total*0.7:             patterns.append({"name":"大陰線","type":"bearish","strength":2})
    bull_cnt=sum(1 for p in patterns if p["type"]=="bullish")
    bear_cnt=sum(1 for p in patterns if p["type"]=="bearish")
    bias="bullish" if bull_cnt>bear_cnt else "bearish" if bear_cnt>bull_cnt else "neutral"
    strongest=max(patterns,key=lambda x:x["strength"],default=None)
    return {"valid":True,"patterns":patterns,"overall_bias":bias,"strongest":strongest,
            "candlestick_pattern":patterns,"bullish":bull_cnt>0 and bull_cnt>=bear_cnt,
            "bearish":bear_cnt>0 and bear_cnt>bull_cnt,"name":strongest["name"] if strongest else ""}

def calc_volume_ratio(volumes):
    period=P.get("vol_period",20)
    if not volumes or len(volumes)<period+1: return {"valid":False}
    avg=sum(volumes[-period-1:-1])/period; curr=volumes[-1]
    if avg==0: return {"valid":False}
    ratio=round(curr/avg,2)
    if ratio>=2.0:   status,bias,score="爆量","confirm",2
    elif ratio>=1.5: status,bias,score="量增","confirm",1
    elif ratio<=0.5: status,bias,score="極度萎縮","weak",-1
    elif ratio<=0.7: status,bias,score="量縮","weak",0
    else:            status,bias,score="正常量","neutral",0
    return {"valid":True,"ratio":ratio,"current":int(curr),"average":int(avg),"status":status,"bias":bias,"score":score}

def calc_all_indicators(data):
    closes=data.get("closes",[]); highs=data.get("highs",[])
    lows=data.get("lows",[]); opens=data.get("opens",[]); volumes=data.get("volumes",[])
    need=P.get("ema_trend",120)+5
    if len(closes)<need:
        # ★ 修正：原本只印「需X根，有Y根」，看不出是哪一檔股票、哪個時框，
        #   排查像 2026-08-29 那次 yfinance 大量請求後全面被截斷成 23 根的問題時
        #   完全無法從 log 分辨是單一個股問題還是系統性問題。補上 ticker/tf_key。
        ticker=data.get("ticker","?"); tf_key=data.get("tf_key","?")
        # 2026-12-20：新上市標的 K 線本來就不夠長（每晚 22:00 掃描上百筆、每檔兩次），降為 info，
        # 避免蓋過真正的警告；系統性截斷另由資料品質檢查與掃描漏斗統計看出。
        logger.info(f"K線不足：{ticker}/{tf_key} 需{need}根，有{len(closes)}根")
        return {"valid":False,"reason":f"K線不足（需{need}根）"}
    ema_s=calc_ema_system(closes); rsi=calc_rsi(closes); macd=calc_macd(closes)
    atr=calc_atr(highs,lows,closes); bb=calc_bollinger(closes)
    vol=calc_volume_ratio(volumes); sr=calc_support_resistance(highs,lows,closes)
    fib=calc_fibonacci(highs,lows,closes); cp=calc_candlestick_patterns(opens,highs,lows,closes)
    rd=calc_rsi_divergence(closes); adx=calc_adx(highs,lows,closes)
    valid_inds=[x for x in [ema_s,rsi,macd,bb,adx] if x.get("valid")]
    total=sum(x.get("score",0) for x in valid_inds); valid_count=len(valid_inds)
    if valid_count==0:                      bias="neutral"
    elif total>=max(3,valid_count):         bias="strong_bullish"
    elif total>=1:                          bias="bullish"
    elif total<=-max(3,valid_count):        bias="strong_bearish"
    elif total<=-1:                         bias="bearish"
    else:                                   bias="neutral"
    return {"valid":True,"ema":ema_s,"rsi":rsi,"macd":macd,"atr":atr,"bb":bb,"volume":vol,
            "support_resistance":sr,"fibonacci":fib,"candlestick":cp,"candlestick_pattern":cp,
            "rsi_divergence":rd,"adx":adx,
            "adx_value":adx.get("value",0) if adx.get("valid") else 0,
            "adx_trend":adx.get("trend","無趨勢"),"adx_strong":adx.get("strong",False),
            "total_score":total,"valid_count":valid_count,"overall_bias":bias,
            "current_price":closes[-1] if closes else None}


def interpret(ind):
    """把 calc_all_indicators() 的結果翻成白話「指標解讀」。
    只讀已算好的值，不重算；回傳 {items:[{label,value,reading,tone}], overall:{bias,text,tone}}。
    tone: up/down/neutral/warn。純邏輯、無外部相依，供個股研究頁顯示。"""
    if not ind or not ind.get("valid"):
        return {"items": [], "overall": {"bias": "neutral", "text": "資料不足，無法解讀技術指標。", "tone": "neutral"}}
    items = []

    def add(label, value, reading, tone):
        items.append({"label": label, "value": value, "reading": reading, "tone": tone})

    # 均線排列
    ema = ind.get("ema") or {}
    if ema.get("valid"):
        al = ema.get("alignment", "")
        bias = ema.get("bias", "neutral")
        tone = "up" if bias == "bullish" else ("down" if bias == "bearish" else "neutral")
        above200 = ema.get("above_e200")
        # 2026-12-02（第三方審查）：原本「空頭排列，站上年線長多格局」自相矛盾——長多格局只在多頭排列時說
        # 欄位名 above_e200 是歷史命名，實際比較的是設定的趨勢均線（config ema_trend，目前 60 日）
        tp = P.get("ema_trend", 60)
        if above200:
            tail = f"，站上 {tp} 日趨勢線，中期偏多" if bias == "bullish" else f"，但仍在 {tp} 日趨勢線之上"
        else:
            tail = f"，仍在 {tp} 日趨勢線下方" if above200 is False else ""
        cross = ema.get("cross")
        if cross and cross != "無交叉":
            tail += f"；近日出現{cross}"
        # 2026-12-04 外行人首測 #28：頁面顯示的是 MA5/MA20（簡單均線），這裡判斷用的是指數均線（EMA），
        # 兩者不同會讓人以為「MA5>MA20 卻說空頭排列」自相矛盾；文字直接寫明用的是哪幾條 EMA。
        _ep = f"EMA {P.get('ema_fast', 10)}/{P.get('ema_mid', 20)}/{P.get('ema_slow', 60)} 日"
        add("均線排列", al, f"指數均線（{_ep}）呈「{al}」{tail}。", tone)

    # RSI
    rsi = ind.get("rsi") or {}
    if rsi.get("valid"):
        v, status = rsi.get("value"), rsi.get("status", "")
        if status == "超買":
            tone, txt = "warn", f"RSI {v}，進入超買區（≥70），短線漲多、追高風險升高。"
        elif status == "超賣":
            tone, txt = "warn", f"RSI {v}，進入超賣區（≤30），短線跌深、可能醞釀反彈。"
        elif status == "多頭健康區":
            tone, txt = "up", f"RSI {v}，位於多頭健康區（50 以上），動能偏多但未過熱。"
        elif status == "空頭健康區":
            tone, txt = "down", f"RSI {v}，位於空頭區（50 以下），動能偏弱。"
        else:
            tone, txt = "neutral", f"RSI {v}，動能中性。"
        add("RSI 相對強弱", v, txt, tone)

    # MACD
    macd = ind.get("macd") or {}
    if macd.get("valid"):
        status = macd.get("status", "")
        cross = macd.get("cross")
        tone = "up" if "多頭" in status else ("down" if "空頭" in status else "neutral")
        tail = f"；出現{cross}" if cross and cross != "無交叉" else ""
        add("MACD 動能", status, f"MACD 顯示「{status}」{tail}。", tone)

    # ADX 趨勢強度
    if (ind.get("adx") or {}).get("valid"):
        adx = ind["adx"]
        v = adx.get("value")
        strong = adx.get("strong")
        trend = adx.get("trend", "")
        pdi, ndi = adx.get("pdi"), adx.get("ndi")
        dirn = "多方主導" if (pdi is not None and ndi is not None and pdi > ndi) else ("空方主導" if (pdi is not None and ndi is not None) else "")
        if strong:
            tone = "up" if dirn == "多方主導" else ("down" if dirn == "空方主導" else "neutral")
            txt = f"ADX {v}，趨勢明確（{trend}）{('，' + dirn) if dirn else ''}，順勢操作勝率較高。"
        else:
            tone, txt = "neutral", f"ADX {v}，趨勢偏弱／盤整（{trend}），突破訊號可信度較低。"
        add("ADX 趨勢強度", v, txt, tone)

    # 布林通道
    bb = ind.get("bb") or {}
    if bb.get("valid"):
        pos = bb.get("position", "")
        squeeze = bb.get("squeeze")
        if squeeze:
            add("布林通道", "收口", "布林帶寬收窄（squeeze），波動壓縮，常為變盤前兆，留意放量突破方向。", "warn")
        elif pos:
            tone = "up" if ("上" in str(pos)) else ("down" if ("下" in str(pos)) else "neutral")
            add("布林通道", pos, f"價格位於布林通道{pos}。", tone)

    # 量能
    vol = ind.get("volume") or {}
    if vol.get("valid"):
        ratio = vol.get("ratio")
        status = vol.get("status", "")
        if ratio is not None:
            if ratio >= 2:
                tone, txt = "warn", f"量比 {ratio}，爆量（為均量 {ratio} 倍），價量需同步確認，避免追高爆量長黑。"
            elif ratio >= 1.3:
                tone, txt = "up", f"量比 {ratio}，放量，資金轉趨積極。"
            elif ratio <= 0.6:
                tone, txt = "neutral", f"量比 {ratio}，量縮觀望。"
            else:
                tone, txt = "neutral", f"量比 {ratio}，量能持平。"
            add("量能", ratio, txt, tone)

    # 乖離／背離
    rd = ind.get("rsi_divergence") or {}
    if rd.get("valid") and (rd.get("bullish_divergence") or rd.get("bearish_divergence")):
        if rd.get("bullish_divergence"):
            # 文字照實描述判斷方式（近 10 日 vs 前 10 日），不說「創新低」以免被讀成 52 週新低（第三方審查）
            add("RSI 背離", "短線底背離", "近 10 個交易日的股價低點比前 10 日更低，但 RSI 低點沒有更低（短線底背離），短線下跌動能減弱，留意反彈。", "up")
        else:
            add("RSI 背離", "短線頂背離", "近 10 個交易日的股價高點比前 10 日更高，但 RSI 高點沒有更高（短線頂背離），短線上漲動能減弱，留意拉回。", "down")

    # 支撐壓力
    sr = ind.get("support_resistance") or {}
    if sr.get("valid"):
        sup = sr.get("nearest_support")
        res = sr.get("nearest_resistance")
        if sup or res:
            parts = []
            if sup:
                parts.append(f"最近支撐約 {sup}")
            if res:
                parts.append(f"最近壓力約 {res}")
            add("支撐／壓力", "／".join(str(x) for x in (sup, res) if x), "；".join(parts) + "。", "neutral")

    # 總評
    score = ind.get("total_score", 0)
    bias = ind.get("overall_bias", "neutral")
    if bias == "bullish":
        otone, otxt = "up", f"多項指標偏多（綜合分 {score}），技術面整體偏多；惟仍須搭配籌碼與大盤環境判斷。"
    elif bias == "bearish":
        otone, otxt = "down", f"多項指標偏空（綜合分 {score}），技術面整體偏弱；反彈宜謹慎。"
    else:
        otone, otxt = "neutral", f"多空指標互見（綜合分 {score}），方向未明，宜等待明確訊號。"
    return {"items": items, "overall": {"bias": bias, "text": otxt, "tone": otone}}
