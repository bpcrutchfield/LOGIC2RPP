"""Experimental Logic 9 to REAPER converter. Standard library only."""
import argparse, collections, json, math, re, struct, uuid
from pathlib import Path
from logic2rpp_v70 import load,u,tempo_map,seconds,arrangements
MARK=(b'\xf1\0\xff\xff\xff\xff\xff\x3f',b'\0\0\0\0\xff\xff\xff\x3f')
def txt(d,p,n):
 s=d[p:p+n].split(b'\0')[0].decode('mac_roman').strip();return s if s and s.isprintable() else ''
def q(s):return s.replace('"',"'").replace('\n',' ')
def events(d,p):
 ev=[];last=-1
 for _ in range(100000):
  if p<0 or p+8>len(d):return None
  if d[p:p+8] in MARK:return tuple(sorted(ev))
  b=d[p:p+32];t=u(d,p+4)-38400;typ=b[0]&240
  if len(b)<32 or not 0<=t<10000000 or t<last or b[8:11]!=b'\0'*3 or b[12]>127 or b[11]>127:return None
  if typ==144 and b[11] and b[22:24]==b'\0\x89' and 0<u(d,p+28)<491520:
   ev.extend([(t,1,b[0],b[12],b[11]),(t+u(d,p+28),0,128+(b[0]&15),b[12],0)]);p+=32
  elif typ in (176,224) and b[13:16]==b'\0'*3:ev.append((t,2,b[0],b[12],b[11]));p+=16
  else:return None
  last=t
 return None
def convert(path,out,media='Audio Files',origin=34560):
 d=load(path);tempo=tempo_map(d);a=arrangements(d)
 if not a:raise ValueError('No arrangement records')
 i=len(a)-1
 while i and a[i]['offset']-a[i-1]['offset']<=1000:i-=1
 a=a[i:]; ar=[r for r in a if r['type']==36]; pools=[m.start() for m in re.finditer(b'LFUA',d)]
 def audio(o,r):
  j=o+621+712*r['region'];rate=u(d,o+476) if o+512<len(d) else 0
  if rate not in (22050,32000,44100,48000,88200,96000,192000) or j+595>len(d) or r['region']>=u(d,o+508) or not u(d,j-21):return None
  name=txt(d,j,31);file=txt(d,o+10,256)
  if not name or not file:return None
  if u(d,j+591)!=r['region'] and not (name.endswith('.'+str(r['region'])) and name.startswith(file.rsplit('.',1)[0][:15])):return None
  return name,file,u(d,j-37)/rate,u(d,j-21)/rate,(u(d,j-29)/rate-3600)
 groups=collections.defaultdict(list)
 for r in ar:groups[r['slot']].append(r)
 def pool_at(k,r):return audio(pools[k],r) if 0<=k<len(pools) else None
 scores=[(sum(sum(pool_at(k+slot//4,r) is not None for r in rs)/len(rs) for slot,rs in groups.items()),k) for k in range(len(pools))] if groups else []
 best=max(scores,default=(0,0));base=best[1];ordinal_pool=bool(scores and any(pool_at(base+r['slot']//4,r) and u(d,pools[base+r['slot']//4]+621+712*r['region']+591)!=r['region'] for r in ar));tracks=collections.defaultdict(list);audit=[];names=collections.defaultdict(collections.Counter);sec=lambda t:seconds(tempo,t/960)
 for m in re.finditer(b'\xba\x03\x20',d):
  p=m.end()
  if p+37<=len(d):
   name=txt(d,p,32);k=u(d,p+33)
   if name and 0<k<10000 and k%4==0:names[k][name]+=1
 # Prefer a complete late physical pool when it contains an otherwise missing
 # full-length backing source and covers the arrangement slots. This is a
 # heuristic, not a decoded source-reference table.
 late=[o for o in pools if o>a[-1]['offset'] and o+520<len(d) and u(d,o+500) and u(d,o+508)]
 late_map={};late_mode=False
 if late and groups and 0 in groups and max(groups)//4<=len(late):
  for slot,rs in groups.items():
   k=slot//4
   opts=[(j,o) for j,o in enumerate(late) if abs(j-k)<=2 and all(audio(o,r) for r in rs)]
   if opts:
    def rank(pair):
     j,o=pair;vs=[audio(o,r) for r in rs];exact=sum(abs(v[4]+v[2]-sec(r['tick']-origin))<.002 for v,r in zip(vs,rs))
     return (exact,-abs(j-k),j)
    late_map[slot]=max(opts,key=rank)[1]
  first=groups[0][0];v=audio(late_map[0],first) if 0 in late_map else None
  old=pool_at(base,first)
  if len(late_map)==len(groups) and v and v[1].lower().endswith('.mp3') and (not old or v[3]>old[3]*4):late_mode=True
 # Secondary evidence: named tracks and adjacent source runs, only when the
 # primary pool is incomplete. Keep the original mapping for coherent pools.
 repair=best[0]<len(groups)*0.85
 overrides={}
 if repair:
  for slot,rs in groups.items():
   votes=collections.Counter()
   for r in rs:votes.update(names[r['reference']])
   labels=[n.casefold() for n in votes if not re.fullmatch(r'Audio \d+',n,re.I)]
   matching=[o for o in pools if any(txt(d,o+10,256).rsplit('.',1)[0].casefold().startswith(n) for n in labels) and all(audio(o,r) for r in rs)]
   if len({txt(d,o+10,256) for o in matching})==1:overrides[slot]=matching[-1]
  named_anchors=dict(overrides)
  # Find exact timestamp anchors for contiguous secondary runs.
  anchors=collections.defaultdict(set)
  for slot,rs in groups.items():
   for r in rs:
    for k,o in enumerate(pools):
     v=audio(o,r)
     if v and abs(v[4]+v[2]-sec(r['tick']-origin))<.002:anchors[k-slot//4].add(slot)
  for shift,slots in sorted(anchors.items(),key=lambda x:len(x[1]),reverse=True):
   if len(slots)<2:continue
   for slot,rs in groups.items():
    k=shift+slot//4
    if min(slots)<=slot<=max(slots) and 0<=k<len(pools) and all(audio(pools[k],r) for r in rs):overrides.setdefault(slot,pools[k])
  # A missing slot immediately before a matching pair of long edited files
  # may be a deleted entry in the ordinal table. Require full coverage.
  for slot,rs in groups.items():
   if any(pool_at(base+slot//4,r) for r in rs) or slot in overrides or len(rs)<10:continue
   k=base+slot//4+1
   if 0<=k<len(pools) and all(audio(pools[k],r) for r in rs):overrides[slot]=pools[k]
  # A named source can anchor a nearby source-ID sequence. Only use it
  # to fill a missing slot or resolve a duplicate file assigned to two slots.
  for slot,rs in groups.items():
   current=overrides.get(slot)
   if current is None and all(pool_at(base+slot//4,r) for r in rs):continue
   if current is not None and sum(o==current for o in overrides.values())<2:continue
   candidates=set()
   for anchor,o in named_anchors.items():
    if abs(anchor-slot)>40:continue
    target=u(d,o+512)+(slot-anchor)//4
    for z in pools:
     if u(d,z+512)==target and all(audio(z,r) for r in rs):candidates.add(z)
   if len(candidates)==1:overrides[slot]=candidates.pop()
  # Isolated edits on a track with one overwhelmingly dominant source
  # can retain a stale slot number. Require the same region index to exist.
  dominant={}
  for r in ar:
   slot=r['slot'];v=audio(overrides[slot],r) if slot in overrides else pool_at(base+slot//4,r)
   if v:dominant.setdefault(r['track'],collections.Counter())[v[1]]+=1
 if late_mode:
  overrides=late_map;repair=False;ordinal_pool=True
 refs={r['reference'] for r in a if r['type']==32};hits=collections.defaultdict(list)
 for ref in refs:
  for m in re.finditer(re.escape(struct.pack('<I',ref)),d):
   p=m.start()
   if p+24<=len(d):hits[ref,u(d,p+20)].append(p)
 for r in a:
  tr=r['track'];t=r['tick']-origin;ref=r['reference'];body=[];length=0;name='';status='unresolved';detail='';extra=[];midi_info={}
  if t<0:status='negative position'
  elif r['type']==36:
   x=audio(overrides[r['slot']],r) if r['slot'] in overrides else pool_at(base+r['slot']//4,r) if scores else None
   if repair and r['track'] in dominant:
    votes=dominant[r['track']];file,count=votes.most_common(1)[0]
    if count>=10 and count>=.95*sum(votes.values()) and (not x or x[1]!=file):
     opts=[audio(o,r) for o in pools if txt(d,o+10,256)==file and audio(o,r)]
     if opts:x=opts[-1]
   # Exact recording-time match can disambiguate a source, but edited regions may move.
   exact={}
   for o in pools:
    v=audio(o,r)
    if v and abs(v[4]+v[2]-sec(t))<0.002:exact[v[:4]]=v
   if len(exact)==1:
    v=next(iter(exact.values()))
    if (not ordinal_pool and not repair) or not x or x[1].rsplit('#',1)[0]==v[1].rsplit('#',1)[0]:x=v
   if x:
    name,file,off,length,stamp=x;extra=[f'      SOFFS {off:.12f}'];body=['      <SOURCE '+('MP3' if file.lower().endswith('.mp3') else 'WAVE'),f'        FILE "{q(str(Path(media)/file).replace(chr(92),"/"))}"','      >'];status='audio provisional pool mapping';detail=file
  else:
   candidates={}
   for h in hits[ref,t]:
    for shift in (0,40,-54):
     p=h+128+shift;e=events(d,p)
     if e is not None and (e or (shift==0 and p-272>=0 and 0<u(d,p-272)<983040)):
      candidates.setdefault(e,[]).append((h,p,shift))
   if len(candidates)>1:
    late={e:[v for v in loc if v[0]>a[0]['offset']] for e,loc in candidates.items()};late={e:loc for e,loc in late.items() if loc}
    if len(late)==1:candidates=late
   if len(candidates)==1:
    e,loc=next(iter(candidates.items()));h,p,shift=max(loc);end=max((x[0] for x in e),default=0);cand=u(d,h-144) if h>=144 else 0;dur=r['duration'];l=dur if 0<dur<0x3fffffff else cand if 0<cand<983040 and cand>=end and cand%480==0 else max(3840,math.ceil(end/3840)*3840)
    # Explicit arrangement length is an edit boundary, not a minimum.
    # Keep the underlying MIDI data even when the item hides its tail.
    explicit=0<dur<0x3fffffff
    if not explicit and end>l:l=end
    if not explicit and not (0<cand<983040 and cand>=end and cand%480==0):l=max(3840,math.ceil(end/3840)*3840)
    period=None;raw_event_count=len(e)
    if u(d,r['offset']+12)&512 and e:
     period=cand if 0<cand<983040 and cand%480==0 and abs(end-cand)<=960 else max(3840,round(end/3840)*3840)
     if period<l:
      expanded=[]
      for start in range(0,l,period):
       active=collections.Counter()
       for tick,order,st,k,v in e:
        at=start+tick;key=(st&15,k);typ=st&240
        if typ==144 and v and at<l:expanded.append((at,order,st,k,v));active[key]+=1
        elif typ==128 and active[key]:expanded.append((min(at,l),order,st,k,v));active[key]-=1
        elif typ not in (128,144) and at<l:expanded.append((at,order,st,k,v))
       for (ch,k),count in active.items():expanded.extend([(l,0,128+ch,k,0)]*count)
      e=tuple(sorted(expanded))
    length=sec(t+l)-sec(t);name=txt(d,h-183,39) or 'MIDI region';body=['      <SOURCE MIDI','        HASDATA 1 960 QN'];last=0
    for tick,_,st,k,v in e:body.append(f'        E {tick-last} {st:02x} {k:02x} {v:02x}');last=tick
    if not e:body.append(f'        E {l} b0 7b 00')
    body.append('      >');status='MIDI recovered';detail=f'{len(e)} events; length {l} ticks; loop period inferred if flagged';midi_info=dict(event_count=len(e),last_event_tick=max((x[0] for x in e),default=0),length_ticks=l,explicit_length=explicit,header_length_candidate=cand,header_shift=shift,raw_event_count=raw_event_count,loop_period_ticks=period,loop_flag=bool(u(d,r['offset']+12)&512),hidden_tail=any(x[0]>l for x in e),leading_silence_ticks=min((x[0] for x in e),default=0))
   elif candidates:status='ambiguous MIDI'
  if body and length>0:
   tracks[tr].append((t,ref,['    <ITEM',f'      POSITION {sec(t):.12f}',f'      LENGTH {length:.12f}','      LOOP 0','      BEAT 0',f'      IGUID {{{uuid.uuid4()}}}',f'      NAME "{q(name)}"',*extra,*body,'    >']))
  audit.append(dict(**r,status=status,name=name,detail=detail,seconds=sec(t),length=length,source_offset=off if r['type']==36 and body else None, mapping_warning=('Inferred audio source; verify recording and edit' if r['type']==36 and body else None), flag_warning=('Nonzero arrangement flags; playback semantics unknown' if r['flags'] else None),**midi_info))
 lines=['<REAPER_PROJECT 0.1 "7.0" 0',f'  TEMPO {tempo[0]["bpm"]} 4 4','  TIMELOCKMODE 1','  <TEMPOENVEX','    ACT 1 -1','    VIS 1 0 1','    ARM 0','    DEFSHAPE 1 -1 -1']
 for r in tempo:lines.append(f'    PT {r["seconds"]:.12f} {r["bpm"]} 1 262148 0 0 0')
 lines.append('  >')
 for tr,items in sorted(tracks.items()):
  votes=collections.Counter()
  for _,ref,_ in items:votes.update(names[ref])
  name=votes.most_common(1)[0][0] if votes else f'Track {tr}'
  lines.extend([f'  <TRACK {{{uuid.uuid4()}}}',f'    NAME "{q(name)}"','    BEAT -1'])
  for _,_,item in sorted(items,key=lambda x:x[0]):lines.extend(item)
  lines.append('  >')
 lines.append('>');out=Path(out);out.write_text('\n'.join(lines)+'\n',encoding='utf-8');report=dict(project=str(path),arrangement=len(a),exported=sum(map(len,tracks.values())),tracks=len(tracks),pool_score=best[0],late_pool_selected=late_mode,flagged_regions=sum(bool(r['flags']) for r in a),pool_candidates=sorted(scores,reverse=True)[:5],status=dict(collections.Counter(r['status'] for r in audit)),warnings=['Audio source bindings are inferred, not guaranteed. Flagged arrangement records are included; their flags are not interpreted.', 'Experimental: audio mappings provisional; MIDI loop periods inferred; 4/4 assumed; origin inferred from prior tests; plugins and fades not recovered.'],regions=audit);out.with_suffix('.json').write_text(json.dumps(report,indent=2),encoding='utf-8');return report
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('project');p.add_argument('-o','--output',required=True);p.add_argument('--media',default='Audio Files');p.add_argument('--origin',type=int,default=34560);a=p.parse_args();r=convert(a.project,a.output,a.media,a.origin);print({k:v for k,v in r.items() if k!='regions'})
