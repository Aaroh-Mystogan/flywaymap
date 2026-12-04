"""Step 1: clean raw GPS tracks -> clean/tracks_clean.csv.gz  + clean/cleaning_report.json"""
import glob, json, numpy as np, pandas as pd
B='..'
files=sorted(glob.glob(f'{B}/lbbg_juvenile/*gps-*.gz'))+sorted(glob.glob(f'{B}/medgull_antwerpen/*gps-*.gz'))+[f'{B}/white_stork_argos/MPIAB_Argos_white_stork_tracking_1991-2017-gps.csv']
cols=['timestamp','location-long','location-lat','individual-taxon-canonical-name','individual-local-identifier','visible']
df=pd.concat([pd.read_csv(f,usecols=lambda c:c in cols,low_memory=False).assign(src=f.split('/')[1]) for f in files],ignore_index=True)
df.columns=['t','lon','lat','species','bird','visible','src'][:len(df.columns)] if False else df.columns
df=df.rename(columns={'timestamp':'t','location-long':'lon','location-lat':'lat','individual-taxon-canonical-name':'species','individual-local-identifier':'bird'})
rep={'raw_rows':len(df)}
df['t']=pd.to_datetime(df['t'],errors='coerce')
bad=df['t'].isna()|df['lat'].isna()|df['lon'].isna()|~df['lat'].between(-90,90)|~df['lon'].between(-180,180)|((df['lat']==0)&(df['lon']==0))
if 'visible' in df: bad|=df['visible'].astype(str).str.lower().eq('false')
rep['invalid_or_hidden']=int(bad.sum()); df=df[~bad]
n=len(df); df=df.drop_duplicates(['species','bird','t']); rep['duplicates']=n-len(df)
df=df.sort_values(['bird','t']).reset_index(drop=True)
# thin to 1 fix per 6h per bird (tags report every few minutes)
df['bin']=df['t'].dt.floor('6h'); n=len(df)
df=df.drop_duplicates(['bird','bin']).drop(columns=['bin']); rep['thinned_6h']=n-len(df)
# speed outliers: drop fixes implying >150 km/h from the previous kept fix (iterate)
def hav(lat1,lon1,lat2,lon2):
    p=np.pi/180; a=np.sin((lat2-lat1)*p/2)**2+np.cos(lat1*p)*np.cos(lat2*p)*np.sin((lon2-lon1)*p/2)**2
    return 12742*np.arcsin(np.sqrt(a))
removed=0; keep=[]
for bird,g in df.groupby('bird',sort=False):
    g=g.reset_index()
    for _ in range(3):
        d=hav(g.lat.shift().values,g.lon.shift().values,g.lat.values,g.lon.values)
        h=(g.t.diff().dt.total_seconds()/3600).values
        spd=np.where(h>0,d/h,0)
        m=(spd>150)&(h<48)
        if not m.any(): break
        removed+=int(m.sum()); g=g[~m].reset_index(drop=True)
    keep.append(g)
df=pd.concat(keep).set_index('index').sort_index() if keep else df
rep['speed_outliers']=removed
# drop birds with <20 fixes
cnt=df.groupby('bird').size(); small=cnt[cnt<20].index; rep['birds_dropped_short']=len(small); df=df[~df.bird.isin(small)]
rep['clean_rows']=len(df); rep['birds']=int(df.bird.nunique()); rep['species']=df.species.value_counts().to_dict()
df[['species','bird','t','lat','lon','src']].to_csv('../clean/tracks_clean.csv.gz',index=False)
json.dump(rep,open('../clean/cleaning_report.json','w'),indent=1)
print(json.dumps(rep,indent=1))
