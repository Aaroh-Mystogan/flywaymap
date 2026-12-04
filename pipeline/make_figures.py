import json, numpy as np, pandas as pd, matplotlib
matplotlib.use('Agg');import matplotlib.pyplot as plt
plt.rcParams.update({'font.size':8,'font.family':'DejaVu Sans'})
w=json.load(open('../report/world.geo.json'))
t=pd.read_csv('../clean/tracks_clean.csv.gz',parse_dates=['t']);S=pd.read_csv('../clean/sites.csv')
mined=json.load(open('../clean/species_mined.json'));sp=pd.read_csv('../top500_gbif/species_top500.csv',dtype={'speciesKey':str}).set_index('scientificName')
fig,ax=plt.subplots(1,2,figsize=(7.2,2.9),gridspec_kw={'width_ratios':[1.35,1]})
a=ax[0]
for f in w['features']:
    g=f['geometry'];polys=g['coordinates'] if g['type']=='MultiPolygon' else [g['coordinates']]
    for p in polys: xy=np.array(p[0]);a.fill(xy[:,0],xy[:,1],color='#eef0ea',ec='#c9cec4',lw=.3)
for name,col,mx in [('Ciconia ciconia','#c0392b',45),('Larus fuscus','#1f6fb2',30)]:
    for i,(b,g) in enumerate(t[t.species==name].groupby('bird')):
        if i>=mx: break
        g=g.sort_values('t');a.plot(g.lon,g.lat,color=col,lw=.35,alpha=.35)
    s=S[S.species==name]
    a.scatter(s[s.season=='summer'].lon,s[s.season=='summer'].lat,s=7,marker='o',color=col,ec='k',lw=.3,zorder=3)
    a.scatter(s[s.season=='winter'].lon,s[s.season=='winter'].lat,s=9,marker='^',color=col,ec='k',lw=.3,zorder=3)
a.plot([],[],color='#c0392b',label='White stork');a.plot([],[],color='#1f6fb2',label='Lesser black-backed gull')
a.scatter([],[],marker='o',color='grey',s=7,label='summer site');a.scatter([],[],marker='^',color='grey',s=9,label='winter site')
a.set_xlim(-25,60);a.set_ylim(-36,62);a.set_aspect('equal');a.legend(loc='lower left',fontsize=6,frameon=True);a.set_title('(a) GPS routes and DBSCAN stay sites',fontsize=8);a.tick_params(labelsize=6)
b=ax[1];M=range(1,13)
for name,lab,col in [('Cuculus canorus','Common Cuckoo (strong migrant)','#c0392b'),('Hirundo rustica','Barn Swallow (strong migrant)','#e08a1e'),('Anas platyrhynchos','Mallard (partial)','#2d7d5a'),('Passer domesticus','House Sparrow (resident)','#555555')]:
    k=str(sp.loc[name,'speciesKey']);y=np.array([np.nan if v is None else v for v in mined[k]['lat']],float);b.plot(M,y,marker='o',ms=2.5,lw=1.2,color=col,label=lab)
b.set_xticks(M);b.set_xticklabels(list('JFMAMJJASOND'));b.set_ylabel('effort-corrected mean latitude (deg)');b.legend(fontsize=5.5,loc='best');b.set_title('(b) Seasonal latitude shift (GBIF)',fontsize=8);b.grid(alpha=.3)
plt.tight_layout();plt.savefig('../report/fig1.png',dpi=300);print('ok')
