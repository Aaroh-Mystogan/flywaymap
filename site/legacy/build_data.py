import csv, json, gzip, glob, datetime as dt
from collections import defaultdict
B='..'
cent={r['ISO']:[round(float(r['latitude']),2),round(float(r['longitude']),2),r['COUNTRY']] for r in csv.DictReader(open('centroids.csv',encoding='utf-8-sig'))}
cent.update({'HK':[22.3,114.2,'Hong Kong'],'MO':[22.2,113.55,'Macao'],'TW':[23.7,121,'Taiwan'],'XK':[42.6,20.9,'Kosovo'],'AX':[60.2,20,'Åland'],'EH':[24.5,-13,'Western Sahara']})
sp=list(csv.DictReader(open(f'{B}/top500_gbif/species_top500.csv',encoding='utf-8')))
counts=defaultdict(lambda: defaultdict(lambda:[0]*12))
for r in csv.DictReader(open(f'{B}/top500_gbif/monthly_country_counts.csv')):
    if r['country'] in cent: counts[r['speciesKey']][r['country']][int(r['month'])-1]=int(r['count'])
mined=json.load(open(f'{B}/clean/species_mined.json'))
species=[]
for s in sp:
    species.append({'k':s['speciesKey'],'n':s['scientificName'],'c':s['commonName'],'f':s['family'],'d':counts[s['speciesKey']],'m':mined.get(s['speciesKey'])})
# tracks: 1 fix / 2 days / individual
tracks=defaultdict(lambda: defaultdict(list)); last={}
def add(sci,ind,ts,lon,lat):
    try: t=dt.datetime.strptime(ts[:19],'%Y-%m-%d %H:%M:%S')
    except: return
    day=int(t.timestamp()//86400)
    k=(sci,ind)
    if k in last and day-last[k]<2: return
    last[k]=day
    tracks[sci][ind].append([day,round(float(lat),2),round(float(lon),2)])
def rows(path):
    op=gzip.open if path.endswith('.gz') else open
    with op(path,'rt',encoding='utf-8') as f:
        yield from csv.DictReader(f)
files=sorted(glob.glob(f'{B}/lbbg_juvenile/*gps-*.gz'))+sorted(glob.glob(f'{B}/medgull_antwerpen/*gps-*.gz'))+[f'{B}/white_stork_argos/MPIAB_Argos_white_stork_tracking_1991-2017-gps.csv']
for p in files:
    # files are year-split, so sort rows per individual later
    for r in rows(p):
        if r.get('visible')=='false' or not r['location-lat'] or not r['location-long']: continue
        add(r['individual-taxon-canonical-name'],r['individual-local-identifier'],r['timestamp'],r['location-long'],r['location-lat'])
out={}
for sci,inds in tracks.items():
    out[sci]={i:sorted(v) for i,v in inds.items() if len(v)>5}
timing=json.load(open(f'{B}/clean/species_timing.json'))
json.dump({'countries':cent,'species':species,'timing':timing},open('data.json','w',separators=(',',':'),encoding='utf-8') if False else open('data.json','w',encoding='utf-8'),separators=(',',':'),ensure_ascii=False)
json.dump(out,open('tracks.json','w'),separators=(',',':'))
print({s:(len(v),sum(len(x) for x in v.values())) for s,v in out.items()})
