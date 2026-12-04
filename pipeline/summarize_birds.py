"""Step 4: club all rows of each bird into ONE row (bird_summary.csv) and each species into ONE row (species_summary.csv)."""
import numpy as np, pandas as pd
t=pd.read_csv('../clean/tracks_clean.csv.gz',parse_dates=['t'])
legs=pd.read_csv('../clean/migration_legs.csv',parse_dates=['depart','arrive'])
sites=pd.read_csv('../clean/sites.csv')
def hav(a,b,c,d):
    p=np.pi/180;x=np.sin((c-a)*p/2)**2+np.cos(a*p)*np.cos(c*p)*np.sin((d-b)*p/2)**2;return 12742*np.arcsin(np.sqrt(x))
rows=[]
for (sp,bird),g in t.groupby(['species','bird']):
    g=g.sort_values('t');d=hav(g.lat.values[:-1],g.lon.values[:-1],g.lat.values[1:],g.lon.values[1:]) if len(g)>1 else np.array([0.])
    lg=legs[legs.bird==bird];st=sites[sites.bird==bird]
    r=dict(species=sp,bird=bird,n_fixes=len(g),first_date=g.t.min().date(),last_date=g.t.max().date(),days_tracked=(g.t.max()-g.t.min()).days,
           mean_lat=g.lat.mean(),mean_lon=g.lon.mean(),min_lat=g.lat.min(),max_lat=g.lat.max(),lat_range=g.lat.max()-g.lat.min(),
           total_km=d.sum(),n_legs=len(lg),mean_leg_km=lg.straight_km.mean(),mean_leg_days=lg.days.mean(),mean_km_per_day=lg.km_per_day.mean(),
           mean_autumn_depart_doy=lg[lg.season=='autumn'].depart_doy.mean(),mean_spring_depart_doy=lg[lg.season=='spring'].depart_doy.mean(),
           n_stay_sites=len(st),n_anomalous_legs=int(lg.anomaly.sum()) if len(lg) else 0)
    for s in('summer','winter'):
        h=st[st.season==s];r[s+'_lat']=h.lat.mean() if len(h) else np.nan;r[s+'_lon']=h.lon.mean() if len(h) else np.nan
    rows.append(r)
B=pd.DataFrame(rows).round(2);B.to_csv('../clean/bird_summary.csv',index=False)
num=B.select_dtypes('number').columns
S=B.groupby('species').agg(n_birds=('bird','count'),**{c:(c,'mean') for c in num if c!='n_fixes'},total_fixes=('n_fixes','sum')).round(2).reset_index()
S.to_csv('../clean/species_summary.csv',index=False)
print(len(t),'rows ->',len(B),'bird rows ->',len(S),'species rows');print(B.head(3).T.head(14))
