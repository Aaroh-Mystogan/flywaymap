"""Step 3: effort-corrected seasonality + migrant/resident classification of the top-500 species."""
import json, numpy as np, pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
sp=pd.read_csv('../top500_gbif/species_top500.csv',dtype={'speciesKey':str})
c=pd.read_csv('../top500_gbif/monthly_country_counts.csv',dtype={'speciesKey':str})
cent=pd.read_csv('../site/centroids.csv',encoding='utf-8-sig').drop_duplicates('ISO').set_index('ISO')
extra={'HK':22.3,'MO':22.2,'TW':23.7,'XK':42.6,'AX':60.2,'EH':24.5}
lat=lambda iso: cent.latitude.get(iso,extra.get(iso,np.nan))
c['lat']=c.country.map(lat); c=c.dropna(subset=['lat'])
# cleaning: drop tiny cells (<5 records) = noise / misidentification
c=c[c['count']>=5]
# effort proxy: total records of all 500 species per country-month
effort=c.groupby(['country','month'])['count'].sum().rename('eff').reset_index()
c=c.merge(effort,on=['country','month']); c['rel']=c['count']/c['eff']
rows=[]; curves={}
for k,g in c.groupby('speciesKey'):
    # 1) effort-corrected latitude per month (weights = relative abundance)
    la=[]
    for m in range(1,13):
        h=g[g.month==m]; la.append(float(np.average(h.lat,weights=h.rel)) if h.rel.sum()>0 else np.nan)
    la=np.array(la)
    # 2) seasonality: count-weighted mean coefficient of variation of relative abundance across months, per country
    cv=[];w=[]
    for iso,h in g.groupby('country'):
        v=np.zeros(12); v[h.month.values-1]=h.rel.values
        if h['count'].sum()>=500 and v.sum()>0: cv.append(v.std()/v.mean()); w.append(h['count'].sum())
    seas=float(np.average(cv,weights=w)) if cv else np.nan
    tot=g.groupby('month')['count'].sum().reindex(range(1,13),fill_value=0).values
    rows.append(dict(speciesKey=k,seasonality=seas,lat_amp=np.nanmax(la)-np.nanmin(la) if np.isfinite(la).any() else np.nan,
                     mean_lat=np.nanmean(la),peak_month=int(tot.argmax())+1,countries=g.country.nunique()))
    curves[k]=[None if np.isnan(x) else round(float(x),1) for x in la]
R=pd.DataFrame(rows).dropna()
Z=StandardScaler().fit_transform(R[['seasonality','lat_amp']])
km=KMeans(3,n_init=10,random_state=0).fit(Z); R['cl']=km.labels_
order=R.groupby('cl').seasonality.mean().sort_values().index.tolist()
names={order[0]:'Resident / year-round',order[1]:'Partial migrant',order[2]:'Strong migrant'}
R['class']=R.cl.map(names)
out=R.merge(sp[['speciesKey','scientificName','commonName']],on='speciesKey')
out.to_csv('../clean/species_classification.csv',index=False)
json.dump({k:{'cls':r['class'],'seas':round(r['seasonality'],2),'amp':round(r['lat_amp'],1),'peak':r['peak_month'],'lat':curves[k]} for k,r in R.set_index('speciesKey').iterrows()},open('../clean/species_mined.json','w'),separators=(',',':'))
print(R['class'].value_counts())
print(out[out['class']=='Strong migrant'].sort_values('seasonality',ascending=False)[['commonName','seasonality','lat_amp']].head(12).to_string())
print(out[out['class']=='Resident / year-round'].sort_values('seasonality')[['commonName','seasonality','lat_amp']].head(8).to_string())
