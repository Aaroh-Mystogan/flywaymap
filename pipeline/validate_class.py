"""Robustness of the migrant/resident classification: split-half over countries, plus sanity check on well-known species."""
import json, numpy as np, pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import cohen_kappa_score
sp=pd.read_csv('../top500_gbif/species_top500.csv',dtype={'speciesKey':str})
c0=pd.read_csv('../top500_gbif/monthly_country_counts.csv',dtype={'speciesKey':str})
cent=pd.read_csv('../site/centroids.csv',encoding='utf-8-sig').drop_duplicates('ISO').set_index('ISO')
extra={'HK':22.3,'MO':22.2,'TW':23.7,'XK':42.6,'AX':60.2,'EH':24.5}
c0['lat']=c0.country.map(lambda i:cent.latitude.get(i,extra.get(i,np.nan)));c0=c0.dropna(subset=['lat']);c0=c0[c0['count']>=5]
def classify(c):
    eff=c.groupby(['country','month'])['count'].sum().rename('eff').reset_index();c=c.merge(eff,on=['country','month']);c['rel']=c['count']/c['eff']
    rows=[]
    for k,g in c.groupby('speciesKey'):
        la=[float(np.average(h.lat,weights=h.rel)) if h.rel.sum()>0 else np.nan for m in range(1,13) for h in [g[g.month==m]]]
        cv=[];w=[]
        for iso,h in g.groupby('country'):
            v=np.zeros(12);v[h.month.values-1]=h.rel.values
            if h['count'].sum()>=200 and v.sum()>0: cv.append(v.std()/v.mean());w.append(h['count'].sum())
        if cv and np.isfinite(la).any(): rows.append((k,np.average(cv,weights=w),np.nanmax(la)-np.nanmin(la)))
    R=pd.DataFrame(rows,columns=['k','seas','amp']).dropna()
    km=KMeans(3,n_init=10,random_state=0).fit(StandardScaler().fit_transform(R[['seas','amp']]));R['cl']=km.labels_
    o=R.groupby('cl').seas.mean().sort_values().index.tolist();R['cls']=R.cl.map({o[0]:0,o[1]:1,o[2]:2});return R.set_index('k').cls
full=classify(c0);rng=np.random.default_rng(0);countries=c0.country.unique();acc=[];kap=[];bin_acc=[]
for r in range(20):
    pick=rng.permutation(countries)[:len(countries)//2];h=classify(c0[c0.country.isin(pick)]);i=full.index.intersection(h.index)
    acc.append((full[i]==h[i]).mean());kap.append(cohen_kappa_score(full[i],h[i]));bin_acc.append(((full[i]==2)==(h[i]==2)).mean())
known_mig=['Hirundo rustica','Cuculus canorus','Sterna paradisaea','Apus apus','Ficedula hypoleuca','Setophaga striata','Ciconia ciconia','Riparia riparia','Delichon urbicum','Phylloscopus trochilus','Sylvia borin','Luscinia megarhynchos','Oenanthe oenanthe','Pandion haliaetus']
known_res=['Passer domesticus','Columba livia','Pica pica','Parus major','Cyanistes caeruleus','Corvus corone','Streptopelia decaocto','Cyanocitta cristata','Zenaida macroura','Dryocopus pileatus','Thryothorus ludovicianus','Poecile atricapillus','Cardinalis cardinalis','Sitta europaea']
name2k=dict(zip(sp.scientificName,sp.speciesKey));
def ev(names,pos):
    ks=[(n,name2k[n]) for n in names if n in name2k and name2k[n] in full.index];ok=[(full[k]>=1) if pos else (full[k]==0) for n,k in ks];return len(ks),int(sum(ok)),[(n,int(full[k])) for n,k in ks if not ((full[k]>=1) if pos else (full[k]==0))]
nm,okm,badm=ev(known_mig,True);nr,okr,badr=ev(known_res,False)
out=dict(species_classified=int(len(full)),class_counts=full.value_counts().sort_index().to_dict(),splithalf_agreement_mean=round(float(np.mean(acc)),3),splithalf_agreement_sd=round(float(np.std(acc)),3),
 splithalf_kappa_mean=round(float(np.mean(kap)),3),splithalf_strong_migrant_binary_agreement=round(float(np.mean(bin_acc)),3),
 sanity_known_migrants=dict(n=nm,correct=okm,missed=badm),sanity_known_residents=dict(n=nr,correct=okr,missed=badr))
json.dump(out,open('../clean/validation_class.json','w'),indent=1,default=int);print(json.dumps(out,indent=1,default=int))
