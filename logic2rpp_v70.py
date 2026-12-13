"""Shared Logic 9 binary inspection core. Not yet a complete arrangement exporter."""
import argparse, collections, json, re, struct, zipfile
from pathlib import Path
from bisect import bisect_right

def load(path):
    path=Path(path)
    if path.is_dir(): return (path/'LgDoc/documentData').read_bytes()
    with zipfile.ZipFile(path) as z:
        names=[n for n in z.namelist() if n.endswith('LgDoc/documentData') and not n.startswith('__MACOSX')]
        if len(names)!=1: raise ValueError('Expected exactly one Logic documentData')
        return z.read(names[0])

def u(d,p): return struct.unpack_from('<I',d,p)[0]
def tempo_map(d):
    hits=collections.defaultdict(list)
    for m in re.finditer(rb'\x7f\0\0\0....\0\0[\0\x40]\x88',d,re.S):
        p=m.start()
        if p<12 or p+16>len(d) or u(d,p-12)!=96: continue
        bpm=u(d,p+4)/10000
        if 20<=bpm<=400: hits[u(d,p-8),bpm,u(d,p+8),u(d,p+12)].append(p)
    rows=[]; elapsed=0
    for (tick,bpm,flag,stamp), offsets in sorted(hits.items()):
        if not rows: origin=tick; base=stamp
        else:
            prev=rows[-1]; elapsed+=(tick-prev['tick'])/960*60/prev['bpm']
        rows.append(dict(tick=tick,beat=(tick-origin)/960,bpm=bpm,flag=hex(flag),timestamp=stamp,seconds=elapsed,error=(stamp-base)/2000-elapsed,copies=len(offsets)))
    if not rows or any(abs(r['error'])>.001 for r in rows): raise ValueError('Unvalidated tempo map')
    return rows

def seconds(rows,beat):
    i=max(0,bisect_right([r['beat'] for r in rows],beat)-1); r=rows[i]
    return r['seconds']+(beat-r['beat'])*60/r['bpm']

def arrangements(d):
    rows=[]
    for m in re.finditer(rb'\x89\0\0\0\0',d):
        p=m.start()-23
        if p<0 or p+80>len(d):continue
        w=struct.unpack_from('<20I',d,p)
        if (w[0]&65535) not in (32,36) or w[5]>>24!=137 or w[6]!=0 or w[1]>10000000:continue
        rows.append(dict(offset=p,type=w[0]&65535,flags=w[0]>>16,tick=w[1],track=w[5]&255,reference=w[4],duration=w[7],region=w[10],slot=w[11]))
    return rows

def blocks(rows):
    # Contiguous 80-byte runs only; not a final-state selector.
    groups=[]
    for r in rows:
        if not groups or r['offset']-groups[-1][-1]['offset']!=80:groups.append([])
        groups[-1].append(r)
    return [dict(start=g[0]['offset'],end=g[-1]['offset'],count=len(g),audio=sum(r['type']==36 for r in g),midi=sum(r['type']==32 for r in g)) for g in groups]

def pools(d):
    result=[]
    for m in re.finditer(b'LFUA',d):
        p=m.start()
        if p+512>len(d):continue
        rate=u(d,p+476); count=u(d,p+508)
        if rate not in (22050,32000,44100,48000,88200,96000,176400,192000) or not 0<count<10000:continue
        name=d[p+10:p+266].split(b'\0')[0].decode('mac_roman')
        if not name or not all(c.isprintable() for c in name):continue
        valid=0
        for i in range(count):
            j=p+621+712*i
            if j+595>len(d):break
            if u(d,j+591)==i and u(d,j-21)>0:valid+=1
        result.append(dict(offset=p,name=name,rate=rate,declared_regions=count,valid_regions=valid))
    return result

def inspect(path):
    d=load(path); t=tempo_map(d); a=arrangements(d); p=pools(d)
    return dict(project=Path(path).name,bytes=len(d),tempo=t,arrangement_candidates=len(a),blocks=blocks(a),audio_pool_candidates=p,limitations=['Historical arrangement selection not implemented','Audio source binding and MIDI reconstruction not integrated','Meter defaults to 4/4'])

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('projects',nargs='+');parser.add_argument('--out',default='logic2rpp_v70_audit.json');args=parser.parse_args()
    reports=[inspect(p) for p in args.projects];Path(args.out).write_text(json.dumps(reports,indent=2));
    for r in reports:print(r['project'],[(t['beat'],t['bpm']) for t in r['tempo']],r['arrangement_candidates'],len(r['audio_pool_candidates']))
if __name__=='__main__':main()
