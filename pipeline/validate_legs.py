"""Validation without ground truth: agreement between DBSCAN stay-sites/legs and an independent rule-based baseline."""
import json, numpy as np, pandas as pd
t=pd.read_csv('../clean/tracks_clean.csv.gz',parse_dates=['t']);t['day']=t.t.dt.floor('D')
S=pd.read_csv('../clean/sites.csv',parse_dates=['start','end']);L=pd.read_csv('../clean/migration_legs.csv',parse_dates=['depart','arrive'])
def hav(a,b,c,d):
    p=np.pi/180;x=np.sin((c-a)*p/2)**2+np.cos(a*p)*np.cos(c*p)*np.sin((d-b)*p/2)**2;return 12742*np.arcsin(np.sqrt(x))
base_sites=[];base_eps=[]
for bird,g in t.groupby('bird'):
    d=g.groupby('day').agg(lat=('lat','median'),lon=('lon','median')).reset_index()
    if len(d)<30: continue
    sp=g.species.iloc[0]
    # baseline stationary periods: >=7 consecutive daily fixes all within 100 km of the period's first position
    i=0
    while i<len(d):
        j=i
        while j+1<len(d) and (d.day[j+1]-d.day[j]).days<=10 and hav(d.lat[i],d.lon[i],d.lat[j+1],d.lon[j+1])<100: j+=1
        if j-i+1>=7: base_sites.append(dict(bird=bird,lat=d.lat[i:j+1].median(),lon=d.lon[i:j+1].median(),start=d.day[i],end=d.day[j]));i=j+1
        else: i+=1
    # baseline movement episodes: days with >=80 km displacement, grouped when <=5 days apart, >=2 move days, net >=300 km
    mv=[k for k in range(1,len(d)) if (d.day[k]-d.day[k-1]).days<=3 and hav(d.lat[k-1],d.lon[k-1],d.lat[k],d.lon[k])>=80]
    cur=[]
    def close():
        if len(cur)>=2:
            a,b=cur[0],cur[-1]
            if hav(d.lat[a-1],d.lon[a-1],d.lat[b],d.lon[b])>=300: base_eps.append(dict(bird=bird,species=sp,depart=d.day[a-1],arrive=d.day[b]))
    for k in mv:
        if cur and (d.day[k]-d.day[cur[-1]]).days>5: close();cur=[]
        cur.append(k)
    close()
BS=pd.DataFrame(base_sites);BE=pd.DataFrame(base_eps)
# 1) stay-site agreement: DBSCAN site matches a baseline period if same bird, centroid <150 km and time overlap >=50% of the shorter
def ov(a0,a1,b0,b1):
    o=(min(a1,b1)-max(a0,b0)).days+1;return max(o,0)/max(1,min((a1-a0).days+1,(b1-b0).days+1))
hit=0
for _,s in S.iterrows():
    c=BS[BS.bird==s.bird]
    if any(hav(s.lat,s.lon,r.lat,r.lon)<150 and ov(s.start,s.end,r.start,r.end)>=.5 for r in c.itertuples()): hit+=1
hit2=0
for r in BS.itertuples():
    c=S[S.bird==r.bird]
    if any(hav(r.lat,r.lon,s.lat,s.lon)<150 and ov(s.start,s.end,r.start,r.end)>=.5 for s in c.itertuples()): hit2+=1
prec=hit/len(S);rec=hit2/len(BS);f1=2*prec*rec/(prec+rec)
# 2) leg timing agreement
dd=[];da=[];matched=0
for l in L.itertuples():
    c=BE[BE.bird==l.bird]
    if len(c)==0: continue
    k=(c.depart-l.depart).abs().dt.days.idxmin();r=c.loc[k]
    if abs((r.depart-l.depart).days)<=30: matched+=1;dd.append(abs((r.depart-l.depart).days));da.append(abs((r.arrive-l.arrive).days))
dd=np.array(dd);da=np.array(da)
out=dict(dbscan_sites=len(S),baseline_sites=len(BS),site_precision=round(prec,3),site_recall=round(rec,3),site_f1=round(f1,3),
 dbscan_legs=len(L),baseline_episodes=len(BE),legs_matched=int(matched),leg_match_rate=round(matched/len(L),3),
 depart_median_abs_diff_days=float(np.median(dd)),depart_within_3d=round(float((dd<=3).mean()),3),depart_within_7d=round(float((dd<=7).mean()),3),
 arrive_median_abs_diff_days=float(np.median(da)),arrive_within_7d=round(float((da<=7).mean()),3))
json.dump(out,open('../clean/validation_legs.json','w'),indent=1);print(json.dumps(out,indent=1))
