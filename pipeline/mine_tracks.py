"""Step 2: mine cleaned tracks -> sites, migration legs, stopovers, anomalies, species timing summary."""
import json, numpy as np, pandas as pd
from sklearn.cluster import DBSCAN
from sklearn.ensemble import IsolationForest
df=pd.read_csv('../clean/tracks_clean.csv.gz',parse_dates=['t'])
df['day']=df.t.dt.floor('D')
def hav(a,b,c,d):
    p=np.pi/180; x=np.sin((c-a)*p/2)**2+np.cos(a*p)*np.cos(c*p)*np.sin((d-b)*p/2)**2
    return 12742*np.arcsin(np.sqrt(x))
sites=[];legs=[]
for bird,g in df.groupby('bird'):
    sp=g.species.iloc[0]
    d=g.groupby('day').agg(lat=('lat','median'),lon=('lon','median')).reset_index()
    if len(d)<30: continue
    X=np.radians(d[['lat','lon']].values)
    d['lab']=DBSCAN(eps=150/6371,min_samples=7,metric='haversine').fit_predict(X)
    # runs of consecutive same-cluster days (>=7 days, noise = movement)
    runs=[];i=0
    while i<len(d):
        j=i
        while j+1<len(d) and d.lab[j+1]==d.lab[i] and (d.day[j+1]-d.day[j]).days<=10: j+=1
        if d.lab[i]>=0 and j-i+1>=7: runs.append((i,j))
        i=j+1
    for (i,j) in runs:
        s=d.iloc[i:j+1]; m=int(s.day.iloc[len(s)//2].month)
        sites.append(dict(species=sp,bird=bird,lat=s.lat.median(),lon=s.lon.median(),start=s.day.iloc[0],end=s.day.iloc[-1],days=len(s),
                          season='summer' if 5<=m<=8 else 'winter' if m in(11,12,1,2) else 'transition'))
    for (a0,a1),(b0,b1) in zip(runs[:-1],runs[1:]):
        A=d.iloc[a1];Bb=d.iloc[b0]
        straight=hav(d.lat[a0:a1+1].median(),d.lon[a0:a1+1].median(),d.lat[b0:b1+1].median(),d.lon[b0:b1+1].median())
        if straight<300: continue
        mv=d.iloc[a1:b0+1]
        step=hav(mv.lat.values[:-1],mv.lon.values[:-1],mv.lat.values[1:],mv.lon.values[1:]) if len(mv)>1 else np.array([0])
        path=float(step.sum()); days=(Bb.day-A.day).days or 1
        # stopovers: >=3 consecutive days moving <40 km inside the leg
        stop=0;run=0
        for s_ in step:
            run=run+1 if s_<40 else 0
            if run==3: stop+=1
        dep=A.day
        legs.append(dict(species=sp,bird=bird,depart=A.day,arrive=Bb.day,depart_doy=dep.dayofyear,arrive_doy=Bb.day.dayofyear,
                         from_lat=A.lat,from_lon=A.lon,to_lat=Bb.lat,to_lon=Bb.lon,straight_km=straight,path_km=path,days=days,
                         km_per_day=path/days,stopovers=stop,direction='southbound' if Bb.lat<A.lat else 'northbound',
                         season='autumn' if dep.month>=7 else 'spring'))
S=pd.DataFrame(sites);L=pd.DataFrame(legs)
if len(L)>=20:
    F=L[['depart_doy','straight_km','days','km_per_day']].values
    iso=IsolationForest(contamination=0.07,random_state=0).fit(F)
    L['anomaly']=iso.predict(F)==-1
else: L['anomaly']=False
S.to_csv('../clean/sites.csv',index=False);L.to_csv('../clean/migration_legs.csv',index=False)
def doy(x): return (pd.Timestamp('2001-01-01')+pd.to_timedelta(int(x)-1,'D')).strftime('%b %d')
summ={}
for sp,g in L.groupby('species'):
    o={'birds':int(g.bird.nunique()),'legs':len(g),'median_km':int(g.straight_km.median()),'median_days':int(g.days.median()),'km_per_day':int(g.km_per_day.median()),'stopovers_per_leg':round(g.stopovers.mean(),1)}
    for s in('autumn','spring'):
        h=g[g.season==s]
        if len(h)>=3: o[s]={'n':len(h),'depart':doy(h.depart_doy.median()),'arrive':doy(h.arrive_doy.median())}
    ss=S[S.species==sp]
    for s in('summer','winter'):
        h=ss[ss.season==s]
        if len(h)>=3:
            from sklearn.cluster import KMeans
            o[s+'_site']=[round(h.lat.median(),1),round(h.lon.median(),1)]
    summ[sp]=o
json.dump(summ,open('../clean/species_timing.json','w'),indent=1)
print(len(S),'sites',len(L),'legs',int(L.anomaly.sum()),'anomalous legs')
print(json.dumps(summ,indent=1)[:1800])
