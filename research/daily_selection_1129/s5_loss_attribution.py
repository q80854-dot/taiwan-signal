import sys
import pandas as pd, numpy as np, warnings; warnings.filterwarnings("ignore")
rng=np.random.default_rng(26)
df=pd.read_csv(sys.argv[1],low_memory=False)
b=df[df.direction=="buy"].copy(); y="r_multiple"
S=b[(b.sent==1)].copy()
print("推出筆數",len(S),"有結果",S[y].notna().sum())
S=S[S[y].notna()]
cand=b[(b.kind=="candidate")&b[y].notna()]
ctrl=b[(b.kind=="control")&b[y].notna()]
el=cand[(cand.score>=75)&(cand.f_weekly_bias=="bullish")]
# ---- 1. 三段拆解：大盤 + 策略篩選 + 最後挑選 ----
rows=[]
for _,r in S.iterrows():
    d=r.bar_date; c=ctrl[ctrl.bar_date==d][y].mean(); pool=cand[cand.bar_date==d][y].mean()
    rows.append(dict(d=d,code=r.code,name=r["name"],R=r[y],ctrl=c,pool=pool))
T=pd.DataFrame(rows)
ok=T.dropna(subset=["ctrl","pool"])
print(f"\n1) 拆解（{len(ok)} 筆可拆）：實際合計 {ok.R.sum():+.1f}R")
print(f"   大盤（同日隨機對照平均）合計  {ok.ctrl.sum():+.1f}R")
print(f"   策略篩選（同日候選池 − 隨機對照） {(ok.pool-ok.ctrl).sum():+.1f}R")
print(f"   最後挑選（實際 − 同日候選池）   {(ok.R-ok.pool).sum():+.1f}R")
print("   缺對照或候選池的筆：",len(T)-len(ok), T[T.ctrl.isna()|T.pool.isna()][["d","code","R"]].to_dict("records"))
# ---- 2. 出場結構 ----
print("\n2) 出場：",S.result.value_counts().to_dict())
print("   停損筆平均 R",round(S[S.result=='sl'][y].mean(),3),"；停損第幾天出場",S[S.result=='sl'].bars_held.describe()[["mean","50%","min","max"]].round(1).to_dict())
print("   MFE（最大有利，R）分布",S.mfe_r.describe()[["mean","25%","50%","75%","max"]].round(2).to_dict())
print("   曾經 ≥+1R 卻最後停損的筆數",int(((S.mfe_r>=1)&(S.result=='sl')).sum()),"；曾 ≥+0.5R 後停損",int(((S.mfe_r>=0.5)&(S.result=='sl')).sum()))
print("   進場跳空 gap_pct 平均",round(S.gap_pct.mean(),2),"%；跳空 >+2% 的筆數",int((S.gap_pct>2).sum()))
print("   第 1 天 r1 平均",round(S.r1.mean(),3),"R；r1<-0.5R 筆數",int((S.r1<-0.5).sum()))
# 停損比 −1R 更差：跳空穿越
print("   停損 R < −1.1 的筆數（跳空穿越停損或成本）",int((S[y]<-1.1).sum()),"，平均",round(S[S[y]<-1.1][y].mean(),3))
# ---- 3. 成本 ----
risk_pct=(S.entry-S.stop).abs()/S.entry*100
cost_pct=0.1425*2+0.3+0.1*2   # 手續費來回 + 證交稅 + 滑價來回（%，約略）
print(f"\n3) 成本：停損距離中位數 {risk_pct.median():.2f}%（平均 {risk_pct.mean():.2f}%）；來回成本約 {cost_pct:.2f}% → 每筆約 {np.median(cost_pct/risk_pct):.2f}R，27 筆合計約 {(cost_pct/risk_pct).sum():.1f}R")

# ---- 停損拆解、集中度、挑選特徵百分位 ----
import pandas as pd, numpy as np, warnings; warnings.filterwarnings("ignore")
rng=np.random.default_rng(27)
df=pd.read_csv(sys.argv[1],low_memory=False)
b=df[df.direction=="buy"].copy(); y="r_multiple"
S=b[(b.sent==1)&b[y].notna()].copy()
risk=(S.entry-S.stop).abs()
fill=S.entry*(1+S.gap_pct.fillna(0)/100)
gross=(S.exit_price-fill)/risk
S["entry_slip"]=(S.entry-fill)/risk                 # 進場跳空造成（負＝買貴）
S["exit_beyond"]=np.where(S.result=="sl",(S.exit_price-S.stop)/risk,np.nan)  # 跳空穿越停損
S["cost_part"]=S[y]-gross
sl=S[S.result=="sl"]
print("4) 停損 21 筆拆解（平均，R）：基本 −1.000",
      f"｜進場跳空 {sl.entry_slip.mean():+.3f}｜跳空穿越停損 {sl.exit_beyond.mean():+.3f}｜成本滑價 {sl.cost_part.mean():+.3f}｜合計 {sl[y].mean():+.3f}")
print("   穿越停損最嚴重 5 筆：",sl.nsmallest(5,"exit_beyond")[["bar_date","name","exit_beyond",y]].round(2).to_dict("records"))
print(f"   全部 27 筆的成本滑價合計 {S.cost_part.sum():+.1f}R；進場跳空合計 {S.entry_slip.sum():+.1f}R；停損穿越合計 {np.nansum(S.exit_beyond):+.1f}R")
# 5. 集中度
d=S.groupby("bar_date").agg(n=(y,"size"),R=(y,"sum"),names=("name",lambda x:"、".join(x)))
print("\n5) 依推出日：\n",d.round(2).to_string())
print("   產業：",S.sector.value_counts().head(8).to_dict())
# 6. 最後挑選 vs 同日候選池：特徵百分位（0.5=中位）
cand=b[(b.kind=="candidate")]
feats=["score","f_dist_ma20","f_ret5","f_ret20","f_chg_pct","f_atr_pct","f_vol_ratio","f_rsi_value","f_adx_value","f_dist_hi52","f_range_pct","f_gap_today","f_vol20"]
print("\n6) 推出的訊號在同日候選池裡的百分位（>0.5＝比同日候選高）")
for f in feats:
    if f not in b: continue
    pcts=[]
    for _,r in S.iterrows():
        pool=cand[cand.bar_date==r.bar_date][f].dropna()
        if len(pool)>=5 and pd.notna(r[f]): pcts.append((pool<r[f]).mean()+0.5*(pool==r[f]).mean())
    pcts=np.array(pcts)
    if len(pcts)<5: continue
    bs=[rng.choice(pcts,len(pcts)).mean() for _ in range(4000)]
    flag="  ←" if (np.percentile(bs,2.5)>0.5 or np.percentile(bs,97.5)<0.5) else ""
    print(f"   {f:14s} 平均百分位 {pcts.mean():.2f} 95%CI[{np.percentile(bs,2.5):.2f},{np.percentile(bs,97.5):.2f}] n={len(pcts)}{flag}")
# 這些特徵對同日候選池結果的方向（全候選，每日 IC）
from scipy import stats
print("\n   同日候選池中各特徵與結果的每日 IC（全部做多候選）")
for f in ["f_dist_ma20","f_ret5","f_chg_pct","f_atr_pct","f_rsi_value","f_range_pct","f_vol20"]:
    ics=[stats.spearmanr(g[f],g[y]).statistic for _,g in cand[cand[y].notna()].groupby("bar_date") if len(g)>=10 and g[f].nunique()>3]
    ics=np.array([i for i in ics if not np.isnan(i)]); print(f"   {f:12s} IC {ics.mean():+.3f}（{len(ics)}天, t={ics.mean()/ics.std(ddof=1)*np.sqrt(len(ics)):+.2f}）")
