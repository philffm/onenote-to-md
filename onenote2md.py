#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow==13.0.0"]
# ///
"""onenote2md: turn OneNote sections downloaded from OneDrive into Markdown + images. Works offline.

  onenote2md.py Download.zip -o Export          (also accepts .one files and folders)

Reads the OneDrive download format (MS-ONESTORE 2.8 / MS-FSSHTTPB). The input is never changed and an
existing export is never overwritten. The same input and Pillow version give byte-identical output.
"""
import sys,os,re,io,json,time,struct,mmap,argparse,shutil,tempfile,zipfile,uuid,datetime as dt,traceback
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from PIL import Image,ImageDraw,ImageChops
FORMAT_ONEDRIVE=uuid.UUID('638de92f-a6d4-4bc1-9a36-b3fc2511a5b7')
class R:
    def __init__(s,b,p,e): s.b=b; s.p=p; s.e=e
    def take(s,n):
        if n<0 or s.p+n>s.e: raise ValueError('overrun at %d'%s.p)
        v=s.b[s.p:s.p+n]; s.p+=n; return v
    def cu(s):
        f=s.b[s.p]
        if f==0: s.p+=1; return 0
        n=(f&-f).bit_length()
        if n==8: return int.from_bytes(s.take(9)[1:],'little')
        return int.from_bytes(s.take(n),'little')>>n
    def xg(s):
        f=s.b[s.p]
        if f==0: s.p+=1; return None
        if f&7==4: v=s.take(1)[0]>>3
        elif f&63==32: v=int.from_bytes(s.take(2),'little')>>6
        elif f&127==64: v=int.from_bytes(s.take(3),'little')>>7
        elif f==128: v=int.from_bytes(s.take(5)[1:],'little')
        else: raise ValueError('exguid %x at %d'%(f,s.p))
        return (s.take(16),v)
    def cell(s): return (s.xg(),s.xg())
    def sn(s):
        if s.b[s.p]==0: s.p+=1
        else: s.take(25)
    def head(s):
        f=s.b[s.p]; k=f&3
        if k==0:
            h=int.from_bytes(s.take(2),'little'); return ('S',(h>>3)&63,h>>9)
        if k==2:
            h=int.from_bytes(s.take(4),'little'); n=h>>17
            if n==32767: n=s.cu()
            return ('S',(h>>3)&0x3fff,n)
        if k==1: s.p+=1; return ('E',f>>2,0)
        return ('E',int.from_bytes(s.take(2),'little')>>2,0)
class Store:
    def __init__(s,path):
        s.f=open(path,'rb'); s.b=mmap.mmap(s.f.fileno(),0,access=mmap.ACCESS_READ)
        s.cellmap={}; s.revmap={}; s.cellman={}; s.rev={}; s.group={}; s.blob={}; s.roots=[]; s.stat=Counter(); s.unknown=Counter()
        r=R(s.b,68,len(s.b)); h=r.head(); s.first=h; r.p+=h[2]
        cur=None; ty=None; done=False
        while r.p<r.e:
            k,t,n=r.head()
            if k=='E':
                if t==0x01: cur=None; ty=None
                if t==0x15: done=True; break          # end of the data element package
                if t==0x7a: break
                continue
            end=r.p+n; q=R(s.b,r.p,end)
            if t==0x01:
                cur=q.xg(); q.sn(); ty=q.cu(); s.stat[ty]+=1
                if ty==5: s.group[cur]=[[],[]]
                if ty==4: s.rev[cur]={'groups':[],'roots':{}}
            elif t==0x0e: c=q.cell(); s.cellmap[c]=q.xg()
            elif t==0x0d: v=q.xg(); s.revmap[v]=q.xg()
            elif t==0x07: a=q.xg(); s.roots.append((a,q.cell()))
            elif t==0x0b: s.cellman[cur]=q.xg()
            elif t==0x1a: s.rev[cur]['id']=q.xg(); s.rev[cur]['base']=q.xg()
            elif t==0x0a: a=q.xg(); s.rev[cur]['roots'][a]=q.xg()
            elif t==0x19: s.rev[cur]['groups'].append(q.xg())
            elif t==0x18: o=q.xg(); s.group[cur][0].append((o,q.cu(),None))
            elif t==0x05: o=q.xg(); bl=q.xg(); s.group[cur][0].append((o,q.cu(),bl))
            elif t in(0x16,0x1c):
                refs=[q.xg() for _ in range(q.cu())]; cells=[q.cell() for _ in range(q.cu())]
                if t==0x16: m=q.cu(); s.group[cur][1].append((refs,cells,(q.p,m)))
                else: s.group[cur][1].append((refs,cells,q.xg()))
            elif t==0x02:
                m=q.cu(); s.blob[cur]=(q.p,m)
            elif t not in(0x15,0x1d,0x1e,0x0c,0x11): s.unknown[t]+=1
            r.p=end
        s.end=r.p
        if not done: raise ValueError('file is incomplete, download it again')
    def space(s,cell):
        """objects of the cell's current revision: {id:{partition:(refs,cells,data)}}, roots"""
        man=s.cellmap.get(cell); cur=s.cellman.get(man); objs={}; roots={}; seen=set()
        while cur is not None and cur not in seen:
            seen.add(cur); rv=s.rev.get(s.revmap.get(cur))
            if rv is None: raise ValueError('missing revision')
            for a,o in rv['roots'].items(): roots.setdefault(a[1],o)
            here={}
            for g in rv['groups']:
                de,da=s.group[g]
                if len(de)!=len(da): raise ValueError('group mismatch')
                for (o,p,bl),d in zip(de,da): here.setdefault(o,{})[p]=d
            for o,v in here.items(): objs.setdefault(o,v)
            cur=rv['base']
        return objs,roots
    def raw(s,d):
        if d is None: return None
        x=d[2]
        if x is None: return None
        if isinstance(x[0],bytes): x=s.blob.get(x)
        return None if x is None else s.b[x[0]:x[0]+x[1]]
    def jcid(s,o):
        b=s.raw(o.get(4)); return struct.unpack('<I',b[:4])[0] if b and len(b)>=4 else None
    def props(s,o):
        d=o.get(1)
        if d is None: return {}
        b=s.raw(d); p=0; cnt=[0,0,0]
        h=struct.unpack_from('<I',b,p)[0]; p+=4; cnt[0]=h&0xffffff; p+=4*cnt[0]
        ext=h>>30&1; nos=h>>31
        if not nos:
            h=struct.unpack_from('<I',b,p)[0]; p+=4; cnt[1]=h&0xffffff; p+=4*cnt[1]; ext=h>>30&1
            if ext: h=struct.unpack_from('<I',b,p)[0]; p+=4+4*(h&0xffffff)
        it=iter(d[0]); ic=iter(d[1])
        def ps(p):
            n=struct.unpack_from('<H',b,p)[0]; p+=2
            ids=struct.unpack_from('<%dI'%n,b,p); p+=4*n; out={}
            for i in ids:
                t=i>>26&31; k=i&0x7fffffff
                if t==1: v=True
                elif t==2: v=bool(i>>31)
                elif t in(3,4,5,6): z=1<<(t-3); v=b[p:p+z]; p+=z
                elif t==7: z=struct.unpack_from('<I',b,p)[0]; v=b[p+4:p+4+z]; p+=4+z
                elif t==8: v=next(it,None)
                elif t==9: z=struct.unpack_from('<I',b,p)[0]; p+=4; v=[next(it,None) for _ in range(z)]
                elif t in(10,12): v=next(ic,None)
                elif t in(11,13): z=struct.unpack_from('<I',b,p)[0]; p+=4; v=[next(ic,None) for _ in range(z)]
                elif t==16:
                    z=struct.unpack_from('<I',b,p)[0]; p+=4; v=[]
                    if z:
                        p+=4
                        for _ in range(z): x,p=ps(p); v.append(x)
                elif t==17: v,p=ps(p)
                else: raise ValueError('prop type %d'%t)
                out[k]=v
            return out,p
        return ps(p)[0]
Image.MAX_IMAGE_PIXELS=None
OPT={'quality':80,'max_size':2200}
ST={}; MASK={}
I=lambda b:int.from_bytes(b,'little')
def mask(n):
    if n not in MASK:
        s=store(n); X=Counter()
        for c in s.cellmap:
            o,r=s.space(c); wg={}; S={}
            for i,x in o.items():
                j=s.jcid(x)
                if j==0x20057:
                    b=s.props(x).get(0x1c0035df,b'')
                    for a in range(0,len(b)-19,20): wg.setdefault(b[a:a+16],set()).add(I(b[a+16:a+20]))
                elif j==0x20047: S.setdefault(i[0],set()).add(i[1])
            for g,k in wg.items():
                for h,v in S.items():
                    if k&v: X[I(g)^I(h)]+=len(k&v)
            if X and X.most_common(1)[0][1]>300: break
        MASK[n]=X.most_common(1)[0][0] if X else 0
    return MASK[n]
def store(n):
    if n not in ST: ST.clear(); ST[n]=Store(n)
    return ST[n]
u16=lambda b:(b or b'').decode('utf-16le','replace').split('\0')[0]
fl=lambda p,k,z=None: struct.unpack('<f',p[k])[0] if k in p and len(p[k])==4 else z
isref=lambda v:isinstance(v,tuple) and len(v)==2 and isinstance(v[0],bytes)
def safe(t,n=80):
    t=re.sub(r'[\x00-\x1f/\\:*?"<>|#^\[\]%]+',' ',t); return re.sub(r'\s+',' ',t).strip(' .')[:n].strip(' .') or 'Untitled'
def slug(t): return re.sub(r'[^A-Za-z0-9._-]+','-',t).strip('-.')[:60] or 'file'
def ints(b):
    out=[];v=s=0
    for c in b:
        v|=(c&127)<<s; s+=7
        if not c&128: out.append(-(v>>1) if v&1 else v>>1); v=s=0
    return out
URL=re.compile(r'(https?://[^\s<>]+)')
def esc(t):
    return ''.join(x if i%2 else re.sub(r'([\\`*_\[\]<>])',r'\\\1',x) for i,x in enumerate(URL.split(t)))
class Page:
    def __init__(s,n,cell,outdir,stem):
        s.st=store(n); s.mask=mask(n); s.dir=outdir; s.stem=stem; s.assets='assets/'+stem; s.c=Counter(); s.used=set(); s.ocr=[]
        o,r=s.st.space(cell); s.o=o; s.r=r; s.p={k:s.st.props(x) for k,x in o.items()}; s.j={k:s.st.jcid(x) for k,x in o.items()}
        s.words={}; s.seenimg=0
    def path(s,name):
        os.makedirs(os.path.join(s.dir,s.assets),exist_ok=True); b,e=os.path.splitext(name); i=2; x=name
        while x.lower() in s.used: x='%s-%d%s'%(b,i,e); i+=1
        s.used.add(x.lower()); return s.assets+'/'+x
    def write(s,name,data):
        p=s.path(name); open(os.path.join(s.dir,p),'wb').write(data); return p
    def data(s,ref):
        x=s.o.get(ref); return s.st.raw(x.get(2)) if x else None
    # ---- text
    def text(s,i):
        p=s.p[i]; s.c['text']+=1
        if 0x1c001c22 in p: raw=p[0x1c001c22]; cut=lambda a,b:raw[2*a:2*b].decode('utf-16le','replace'); n=len(raw)//2
        elif 0x1c003498 in p: t0=p[0x1c003498].decode('cp1252','replace'); cut=lambda a,b:t0[a:b]; n=len(t0)
        else: return ''
        idx=p.get(0x1c001e12,b''); pos=[0]+list(struct.unpack('<%dI'%(len(idx)//4),idx))+[n]; f=p.get(0x24001e13,[])
        runs=[]
        for k in range(len(pos)-1):
            t=cut(pos[k],pos[k+1]).replace('\0','')
            if not t: continue
            q=s.p.get(f[k],{}) if k<len(f) and f[k] else {}
            fm=(q.get(0x8001c04,False),q.get(0x8001c05,False),q.get(0x8001c07,False))
            if runs and runs[-1][1]==fm and '\ufddf' not in t: runs[-1][0]+=t
            else: runs.append([t,fm])
        full=''.join(x[0] for x in runs); s.c['chars']+=len(full)
        sty=u16(s.p.get(p.get(0x2000342c),{}).get(0x1c00345a)); head=re.fullmatch('h([1-6])',sty)
        out='';url=None
        for t,(b,i_,x) in runs:
            m=re.match('\ufddfHYPERLINK "([^"]*)"(.*)',t,re.S)
            if m: url=m[1]; t=m[2]
            if not t: continue
            core=t.strip(); 
            if not core: out+=t; continue
            a=t[:len(t)-len(t.lstrip())]; z=t[len(t.rstrip()):]; e=esc(core)
            if url: e='<%s>'%url if core==url else '[%s](<%s>)'%(re.sub(r'\\?([\[\]])',r'\\\1',e),url); url=None
            if not head:
                if '\x0b' not in e and '\n' not in e:
                    if b and i_: e='***%s***'%e
                    elif b: e='**%s**'%e
                    elif i_: e='*%s*'%e
                    if x: e='~~%s~~'%e
            out+=a+e+z
        out=out.replace('****','').replace('\r','\n').replace('\x0b','\n').strip(' \n')
        if head: out='#'*min(6,int(head[1])+1)+' '+out.replace('\n',' ') if out else ''
        else: out='\n'.join(re.sub(r'^(\s*)([#+>-]|\d+[.)])(\s)',r'\1\\\2\3',l) for l in out.split('\n'))
        for tag in p.get(0x40003489,[]):
            d=s.p.get(tag.get(0x20003488),{}); lab=u16(d.get(0x1c003468))
            if lab and out: out='**[%s]** '%lab+out
        return out
    # ---- media
    def ext(s,b):
        return 'png' if b[:4]==b'\x89PNG' else 'jpg' if b[:2]==b'\xff\xd8' else 'gif' if b[:4]==b'GIF8' else 'bin'
    def image(s,i,ink=()):
        p=s.p[i]; b=s.data(p.get(0x20001c3f)); s.seenimg+=1; nm='img-%03d'%s.seenimg
        if not b: s.c['image_missing']+=1; return '*[image missing in the original file]*'
        s.c['images']+=1; s.c['image_bytes']+=len(b); t=u16(p.get(0x1c001c22)) or u16(p.get(0x1c001e58))
        im=Image.open(io.BytesIO(b)); 
        if t.strip(): s.ocr.append((nm,t.strip()))
        if s.ext(b)=='gif' and getattr(im,'n_frames',1)>1: pth=s.write(nm+'.gif',b); base=im.convert('RGB')
        else:
            trans=im.mode in('RGBA','LA') or 'transparency' in im.info; im=im.convert('RGBA' if trans else 'RGB')
            if trans and im.getchannel('A').getextrema()[0]==255: im=im.convert('RGB')
            small=im.copy(); small.thumbnail((OPT['max_size'],)*2,Image.LANCZOS); f=io.BytesIO(); small.save(f,'WEBP',quality=OPT['quality'],method=4)
            if len(f.getvalue())<len(b): pth=s.write(nm+'.webp',f.getvalue())
            else: pth=s.write(nm+'.'+s.ext(b),b)
            if im.mode=='RGBA': bg=Image.new('RGB',im.size,'white'); bg.paste(im,mask=im.getchannel('A')); base=bg
            else: base=im
        alt=re.sub(r'\s+',' ',re.sub(r'[\[\]\\<>`*_|!]',' ',u16(p.get(0x1c001dd7)))).strip()[:80] or nm
        if not ink: return '![%s](%s)'%(alt,pth)
        x,y,w,h=s.rect(i); bx=[x,y,x+w,y+h]
        for k in ink: bx=[min(bx[0],k['b'][0]),min(bx[1],k['b'][1]),max(bx[2],k['b'][2]),max(bx[3],k['b'][3])]
        sc=max(1100/max(w,h),min(max(base.size),2000)/max(w,h)); sc=min(sc,3600/max(bx[2]-bx[0],bx[3]-bx[1]))
        cv=Image.new('RGB',(max(1,round((bx[2]-bx[0])*sc)),max(1,round((bx[3]-bx[1])*sc))),'white')
        cv.paste(base.resize((max(1,round(w*sc)),max(1,round(h*sc))),Image.LANCZOS),(round((x-bx[0])*sc),round((y-bx[1])*sc)))
        s.draw(cv,ink,bx,sc); f=io.BytesIO(); cv.save(f,'WEBP',quality=OPT['quality'],method=4); s.c['annotated']+=1
        a=s.write(nm+'-annotated.webp',f.getvalue())
        return '![%s](%s)\n\n[without annotations](%s)%s'%(alt,a,pth,s.hand(ink))
    def attach(s,i):
        p=s.p[i]; b=s.data(p.get(0x20001d9b)); name=u16(p.get(0x1c001d9c)) or 'attachment'
        if b is None: s.c['file_missing']+=1; return '*[attachment missing: %s]*'%esc(name)
        s.c['files']+=1; s.c['file_bytes']+=len(b); stem,e=os.path.splitext(name)
        return '📎 [%s](%s)'%(esc(name),s.write(slug(stem)+e.lower(),b))
    def rect(s,i):
        p=s.p[i]; w=fl(p,0x14001c1b) or fl(p,0x140034cd) or 1; h=fl(p,0x14001c1c) or fl(p,0x140034ce) or 1
        return fl(p,0x14001c14,0.),fl(p,0x14001c15,0.),w,h
    # ---- ink
    def strokes(s,i,ox=0.,oy=0.,sx=1.,sy=1.):
        p=s.p[i]; ox+=fl(p,0x14001c14,0.)*sx; oy+=fl(p,0x14001c15,0.)*sy; sx*=fl(p,0x14001c46,1.); sy*=fl(p,0x14001c47,1.); out=[]
        d=s.p.get(p.get(0x20003415),{}) if s.j[i]!=0x2003b else p
        for q in d.get(0x24003416,[]):
            k=s.p.get(q); 
            if not k: continue
            v=ints(k[0x1c00340b]); pen=s.p[k[0x20003409]]; dm=max(2,len(pen.get(0x1c00340a,b''))//32); m=(len(v)-1)//dm; v=v[1:]
            X=[];Y=[];a=b=0
            for z in v[:m]: a+=z; X.append(ox+a*sx/1270)
            for z in v[m:2*m]: b+=z; Y.append(oy+b*sy/1270)
            if not X: s.c['stroke_empty']+=1; continue
            c=pen.get(0x1400340f,b'\0\0\0\0'); ph=fl(pen,0x1400340c,50.)*sy/1270; pw=fl(pen,0x1400340d,50.)*sx/1270
            s.c['strokes']+=1
            out.append({'id':q,'x':X,'y':Y,'c':tuple(c[:3]),'hl':pen.get(0xc003412)==b'\x01','w':pw,'h':ph,'b':(min(X)-pw/2,min(Y)-ph/2,max(X)+pw/2,max(Y)+ph/2)})
        for q in (p.get(0x24001c1f) or [])+(p.get(0x24001c20) or []):
            if s.j.get(q)==0x60014: out+=s.strokes(q,ox,oy,sx,sy)
        return out
    def draw(s,cv,ink,bx,sc):
        def pts(k,m):
            out=[]
            for x,y in zip(k['x'],k['y']):
                a=((x-bx[0])*sc*m,(y-bx[1])*sc*m)
                if not out or abs(a[0]-out[-1][0])+abs(a[1]-out[-1][1])>=1.2: out.append(a)
            return out
        hl=[k for k in ink if k['hl']]; pn=[k for k in ink if not k['hl']]
        if hl:
            L=Image.new('RGB',cv.size,'white'); d=ImageDraw.Draw(L)
            for k in hl:
                P=pts(k,1); w=max(1,k['w']*sc/2); h=max(1,k['h']*sc/2); c=k['c']
                for x,y in P: d.rectangle((x-w,y-h,x+w,y+h),fill=c)
                for (a,b),(e,f) in zip(P,P[1:]):
                    d.polygon([(a,b-h),(e,f-h),(e,f+h),(a,b+h)],fill=c); d.polygon([(a-w,b),(e-w,f),(e+w,f),(a+w,b)],fill=c)
            cv.paste(ImageChops.multiply(cv,L))
        by={}
        for k in pn: by.setdefault(k['c'],[]).append(k)
        for c,ks in by.items():
            x0,y0,x1,y1=0,0,*cv.size; M=Image.new('L',(cv.size[0]*2,cv.size[1]*2),0); d=ImageDraw.Draw(M)
            for k in ks:
                P=pts(k,2); w=max(3,round(max(k['w'],k['h'])*sc*2)); r=w/2
                if len(P)>1: d.line(P,fill=255,width=w,joint='curve')
                for x,y in (P[0],P[-1]): d.ellipse((x-r,y-r,x+r,y+r),fill=255)
            cv.paste(c,(0,0),M.resize(cv.size,Image.BOX))
    def loadwords(s):
        s.lines=[]
        def rec(i,seen):
            if i in seen or i not in s.p: return
            seen.add(i); ch=s.p[i].get(0x240035d9,[]); ws=[c for c in ch if s.j.get(c)==0x20057]
            if ws:
                L=[]
                for w in ws:
                    q=s.p[w]; t=u16(q.get(0x1c0035da)); b=q.get(0x1c0035df,b''); L.append((t,{((I(b[a:a+16])^s.mask).to_bytes(16,'little'),I(b[a+16:a+20])) for a in range(0,len(b)-19,20)}))
                s.lines.append(L)
            for c in ch:
                if s.j.get(c)!=0x20057: rec(c,seen)
        seen=set()
        for i in s.p:
            if i in s.live and s.j.get(i)==0x20054: rec(i,seen)
    def hand(s,ink):
        ids={k['id'] for k in ink}; L=[]
        for l in s.lines:
            t=' '.join(w for w,g in l if w and g&ids); s.c['words']+=len(t.split())
            if t: L.append(t)
        return '\n\n> ✍️ *Handwriting (auto-recognised):* '+' / '.join(esc(x) for x in L) if L else ''
    def drawing(s,ink):
        bx=[min(k['b'][0] for k in ink)-.2,min(k['b'][1] for k in ink)-.2,max(k['b'][2] for k in ink)+.2,max(k['b'][3] for k in ink)+.2]
        sc=min(80,3000/max(bx[2]-bx[0],bx[3]-bx[1])); cv=Image.new('RGB',(max(2,round((bx[2]-bx[0])*sc)),max(2,round((bx[3]-bx[1])*sc))),'white')
        s.draw(cv,ink,bx,sc); f=io.BytesIO(); cv.save(f,'WEBP',quality=OPT['quality'],method=4); s.c['drawings']+=1
        return '![handwriting](%s)%s'%(s.write('ink-%03d.webp'%s.c['drawings'],f.getvalue()),s.hand(ink))
    # ---- structure
    def content(s,i):
        j=s.j.get(i)
        if j==0x6000e:
            t=s.text(i); refs=[]
            def f(v):
                if isref(v): refs.append(v)
                elif isinstance(v,list): [f(z) for z in v]
                elif isinstance(v,dict): [f(z) for z in v.values()]
            f(s.p[i].get(0x24003458)); k=[z for q in refs if s.j.get(q)==0x2003b for z in s.strokes(q)]
            if k: t=(t.replace('\ufffc','').strip()+'\n\n'+s.drawing(k)).strip(); s.c['inline_ink']+=1
            return t
        if j==0x60011: return s.image(i)
        if j==0x60035: return s.attach(i)
        if j==0x60022: return s.table(i)
        if j==0x60058: s.c['videos']+=1; return '🎬 <%s>'%u16(s.p[i].get(0x1c0035f3))
        if j==0x60014: 
            k=s.strokes(i); return s.drawing(k) if k else ''
        s.c['unhandled %s'%hex(j or 0)]+=1; return ''
    def table(s,i):
        s.c['tables']+=1; rows=[]
        for r in s.p[i].get(0x24001c20,[]):
            rows.append([re.sub(r'\n+','<br>','\n'.join(s.block(c)).strip()).replace('|','\\|') for c in s.p[r].get(0x24001c20,[])])
        n=max(map(len,rows),default=0)
        if not n: return ''
        rows=[r+['']*(n-len(r)) for r in rows]
        return '\n'.join(['| '+' | '.join(rows[0])+' |','|'+' --- |'*n]+['| '+' | '.join(r)+' |' for r in rows[1:]])
    def block(s,i,depth=0,nested=False):
        out=[]
        for c in s.p[i].get(0x24001c20,[]):
            j=s.j.get(c)
            if j==0x60019: out+=s.block(c,depth,nested); continue
            if j!=0x6000d:
                t=s.content(c); 
                if t: out+=[t,'']
                continue
            p=s.p[c]; mk=None
            for v in p.values():
                for z in v if isinstance(v,list) else [v]:
                    if isref(z) and s.j.get(z)==0x60012: mk='1. ' if '\ufffd' in u16(s.p[z].get(0x1c001c1a)) else '- '
            t='\n\n'.join(x for x in (s.content(q) for q in p.get(0x24001c1f,[])) if x)
            if mk is None and nested and t and not re.match(r'[!📎🎬|]',t): mk='- '
            if t:
                if mk:
                    pad='    '*depth; L=t.split('\n'); out.append(pad+mk+L[0]); out+=[(pad+'    '+l) if l else '' for l in L[1:]]
                else:
                    if out and out[-1]!='': out.append('')
                    out+=[('    '*depth+l) if l and depth else l for l in t.split('\n')]+['']
            sub=s.block(c,depth+1 if t and mk else depth,nested or bool(t))
            out+=sub
            if sub and depth==0 and out[-1]!='': out.append('')
        return out
    def run(s):
        s.live=set(); st=[v for v in s.r.values() if v]
        def add(v):
            if isref(v): st.append(v)
            elif isinstance(v,list): [add(z) for z in v]
            elif isinstance(v,dict): [add(z) for z in v.values()]
        while st:
            i=st.pop()
            if i in s.live or i not in s.p: continue
            s.live.add(i); add(list(s.p[i].values()))
        man=[i for i in s.p if i in s.live and s.j[i]==0x60037]
        s.loadwords(); el=[]; ink=[]; titles=[]
        for m in man:
            for pg in s.p[m].get(0x24001c1f,[]):
                for c in s.p[pg].get(0x24001c20,[])+[x for x in s.p[pg].get(0x24001d5f,[]) if s.j.get(x)==0x6002c]:
                    if c not in s.p: continue
                    if s.j[c]==0x60014: ink+=s.strokes(c)
                    elif s.j[c]==0x6002c: titles.append(c)
                    else: el.append((fl(s.p[c],0x14001c15,0.),fl(s.p[c],0x14001c14,0.),len(el),c))
        imgs=[(c,s.rect(c)) for *_,c in el if s.j[c]==0x60011]; on={}; rest=[]
        for k in ink:
            a,b,c,d=k['b']; best=None; bs=0; mx,my=(a+c)/2,(b+d)/2
            for i,(x,y,w,h) in imgs:
                v=max(0,min(c,x+w)-max(a,x))*max(0,min(d,y+h)-max(b,y))
                if v>bs: bs=v; best=i
            if best is None:
                near=[(max(x-mx,mx-x-w),i) for i,(x,y,w,h) in imgs if h>3 and y<=my<=y+h and max(x-mx,mx-x-w)<max(w*.8,6)]
                if near: best=min(near)[1]
            (on.setdefault(best,[]) if best else rest).append(k)
        for i,(x,y,w,h) in imgs:            # keep a margin note whole: pull in handwriting that touches it
            fr=[k for k in on.get(i,()) if k['b'][0]<x or k['b'][2]>x+w]
            while fr and rest:
                nx=[k for k in rest if y-2<=(k['b'][1]+k['b'][3])/2<=y+h+2 and any(k['b'][0]-q['b'][2]<1.2 and q['b'][0]-k['b'][2]<1.2 and k['b'][1]-q['b'][3]<.6 and q['b'][1]-k['b'][3]<.6 for q in fr)]
                if not nx: break
                z={k['id'] for k in nx}; rest=[k for k in rest if k['id'] not in z]; on[i]+=nx; fr=nx; s.c['joined']+=len(nx)
        rest.sort(key=lambda k:k['b'][1]); cl=[]; low=-1e9
        for k in rest:
            if k['b'][1]-low>1.5: cl.append([]); low=-1e9
            cl[-1].append(k); low=max(low,k['b'][3])
        items=el+[(g[0]['b'][1],min(k['b'][0] for k in g),1e6+n,g) for n,g in enumerate(cl)]; items.sort(key=lambda e:e[:3])
        out=[]
        for *_,c in items:
            if isinstance(c,list): t=s.drawing(c)
            elif s.j[c]==0x6000c: t='\n'.join(s.block(c)).strip('\n')
            elif s.j[c]==0x60011: t=s.image(c,on.get(c,()))
            else: t=s.content(c)
            if t: out.append(t)
        if s.ocr: 
            s.write('text-in-images.md',('\n\n'.join('## %s\n\n%s'%(a,b.replace('\r','\n')) for a,b in s.ocr)+'\n').encode())
        # completeness: everything reachable must have been emitted
        T=set(); 
        def tt(i):
            if i in T or i not in s.p: return
            T.add(i); [tt(c) for k in(0x24001c20,0x24001c1f) for c in s.p[i].get(k,[]) if c]
        for t in titles: tt(t)
        tk=[]
        for i in [i for i in s.p if i in T and s.j[i]==0x6000e]:
            for q in s.p[i].get(0x24003458,[]):
                if s.j.get(q)==0x2003b: tk+=s.strokes(q)
        if tk: out.insert(0,s.drawing(tk)); s.c['title_ink']+=1
        s.c['title_extra']=0
        for i in T:
            if s.j[i] in(0x60011,0x60035,0x60014): s.c['title_extra']+=1
        s.c['titletext']=sum(s.j[i]==0x6000e for i in T)
        for nm,j in(('text',0x6000e),('images',0x60011),('files',0x60035),('strokes',0x20047)): s.c['have_'+nm]=sum(s.j[i]==j for i in s.live)
        s.c['dead_text']=sum(s.j[i]==0x6000e and bool(s.p[i].get(0x1c001c22) or s.p[i].get(0x1c003498)) for i in s.p if i not in s.live)
        return '\n\n'.join(out)
def pages(path):
    """current pages in notebook order, plus titles whose content is missing from the file"""
    s=store(path); sec=[c for a,c in s.roots if a[1]==2][0]; o,r=s.space(sec); res=[]; gone=[]; i=0
    for ps in s.props(o[r[1]]).get(0x24001c20,[]):
        q=s.props(o[ps]); found=set(); lost=0
        for c in q.get(0x2c001d63,[]):
            i+=1; po,pr=s.space(c); m={}
            if pr.get(2) in po: m=s.props(po[pr[2]])
            if not po: lost+=1; continue
            found.add(m.get(0x1c001c30)); ts=m.get(0x18001c65); d=''
            if ts: d=(dt.datetime(1601,1,1)+dt.timedelta(microseconds=int.from_bytes(ts,'little')//10)).strftime('%Y-%m-%d %H:%M')
            res.append((i,c,u16(m.get(0x1c001cf3)).strip() or 'Untitled',d,int.from_bytes(m.get(0x14001dff,b'\1'),'little')))
        if lost:
            names=[u16(m.get(0x1c001cf3)).strip() or 'Untitled' for m in (s.props(o[z]) for z in q.get(0x24003442,[]) if z in o) if m.get(0x1c001c30) not in found]
            gone+=names if len(names)==lost else ['%d page(s), possibly: %s'%(lost,', '.join(names))]
    return res,gone
def job(a):
    path,name,out,opt,(i,c,t,d,lv)=a; OPT.update(opt)
    try:
        fn='%03d %s'%(i,safe(t)); p=Page(path,c,out,'%03d-%s'%(i,slug(t)[:40])); body=p.run()
        fm='---\ntitle: %s\nnotebook: %s\ncreated: %s UTC\n---\n\n# %s\n\n'%(json.dumps(t,ensure_ascii=False),json.dumps(name,ensure_ascii=False),d,esc(t))
        with open(os.path.join(out,fn+'.md'),'w',encoding='utf-8') as f: f.write(fm+re.sub(r'\n{3,}','\n\n',body)+'\n')
        return fn,dict(p.c),None
    except Exception: return None,{},traceback.format_exc()[-900:]
def check(out):
    """every relative link resolves and every image opens"""
    bad=[]
    for m in sorted(os.listdir(out)):
        if m.endswith('.md'):
            for a,b in re.findall(r'\]\((?:<([^>]+)>|([^)\s]+))\)',open(os.path.join(out,m),encoding='utf-8').read()):
                l=a or b
                if not re.match(r'[a-z][a-z0-9+.-]*:',l,re.I) and not os.path.exists(os.path.join(out,l)): bad.append('%s -> %s'%(m,l))
    for x,_,fs in os.walk(out):
        for f in sorted(fs):
            if re.search(r'\.(webp|png|jpg|gif)$',f):
                try:
                    with Image.open(os.path.join(x,f)) as im: im.verify()
                except Exception as e: bad.append('%s: %r'%(f,e))
    return bad
def sources(inputs,tmp):
    """[(display path relative to the output folder, file)]"""
    out=[]
    for k,p in enumerate(inputs):
        if os.path.isdir(p):
            for x,ds,fs in os.walk(p):
                ds.sort(); out+=[(os.path.relpath(os.path.join(x,f),p),os.path.join(x,f)) for f in fs if f.lower().endswith('.one')]
        elif p.lower().endswith('.zip'):
            with zipfile.ZipFile(p) as z:
                for n,i in enumerate(z.infolist()):
                    if i.is_dir() or not i.filename.lower().endswith('.one'): continue
                    f=os.path.join(tmp,'%d-%d.one'%(k,n))
                    with z.open(i) as a,open(f,'wb') as b: shutil.copyfileobj(a,b,1<<20)
                    out.append((i.filename,f))
        elif p.lower().endswith('.one'): out.append((os.path.basename(p),p))
        else: sys.exit('Not a .zip, .one or folder: '+p)
    res=[]
    for rel,f in out:
        parts=[safe(x) for x in re.split(r'[/\\]',os.path.splitext(rel)[0]) if x not in('','.','..')]
        res.append((os.path.join(*parts),f))
    return sorted(res)
def main():
    ap=argparse.ArgumentParser(description='Convert OneNote sections downloaded from OneDrive to Markdown with images.')
    ap.add_argument('input',nargs='+',help='.zip from OneDrive, .one file, or folder'); ap.add_argument('-o','--output',required=True,help='folder for the export')
    ap.add_argument('--quality',type=int,default=80,help='WebP quality, 1-100 (default 80)'); ap.add_argument('--max-size',type=int,default=2200,help='longest image side in pixels (default 2200)')
    ap.add_argument('--workers',type=int,default=max(1,min(6,(os.cpu_count() or 2)-2))); a=ap.parse_args()
    opt={'quality':a.quality,'max_size':a.max_size}; fail=False; os.makedirs(a.output,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='onenote2md-') as tmp, ProcessPoolExecutor(a.workers) as ex:
        src=sources(a.input,tmp)
        if not src: sys.exit('No .one files found.')
        if len({r.lower() for r,_ in src})<len(src): sys.exit('Two sections have the same name; convert them into separate folders.')
        for rel,f in src:
            out=os.path.join(a.output,rel); name=os.path.basename(rel)
            if os.path.lexists(out): print('SKIPPED  %s: already exists, not overwritten'%rel); fail=True; continue
            with open(f,'rb') as h: b=h.read(64)
            if len(b)<64 or uuid.UUID(bytes_le=b[48:64])!=FORMAT_ONEDRIVE:
                print('FAILED   %s: not in the OneDrive download format (desktop/backup files are not supported)'%rel); fail=True; continue
            part=out+'.partial'
            if os.path.lexists(part): print('SKIPPED  %s: leftover from an interrupted run, remove %s first'%(rel,part)); fail=True; continue
            try: P,gone=pages(f)
            except Exception as e: print('FAILED   %s: cannot read (%r)'%(rel,e)); fail=True; continue
            ST.clear(); os.makedirs(part); tot=Counter(); idx=[]; err=[]
            for (i,c,t,d,lv),(fn,n,e) in zip(P,ex.map(job,[(f,name,part,opt,x) for x in P])):
                tot.update(n)
                if e: err.append({'page':'%03d %s'%(i,t),'error':e})
                else: idx.append('  '*(max(1,lv)-1)+'- [%s](<%s.md>)%s'%(esc(t),fn,' · '+d[:10] if d else ''))
            with open(os.path.join(part,'README.md'),'w',encoding='utf-8') as h: h.write('# %s\n\n%s\n'%(name,'\n'.join(idx)))
            tot['text']+=tot.pop('titletext',0); cnt={k:{'in_source':tot['have_'+k],'exported':tot[k]} for k in('text','images','files','strokes')}
            unk={k:v for k,v in tot.items() if k.startswith('unhandled')}; bad=check(part)
            ok=not(err or bad or gone or unk) and all(v['in_source']==v['exported'] for v in cnt.values())
            rp={'section':name,'complete':ok,'pages':len(idx),'counts':cnt,'pages_missing_from_source':gone,'failed_pages':err,'broken_output':bad,'unsupported_content':unk,'deleted_text_left_out':tot['dead_text'],'settings':opt}
            with open(os.path.join(part,'migration-report.json'),'w',encoding='utf-8') as h: json.dump(rp,h,indent=2,ensure_ascii=False,sort_keys=True); h.write('\n')
            os.rename(part,out); fail|=not ok
            print('%-8s %s: %d pages, %d images, %d attachments, %d ink strokes%s'%('OK' if ok else 'CHECK',rel,len(idx),tot['images'],tot['files'],tot['strokes'],'' if ok else ' (see migration-report.json)'),flush=True)
            for g in gone: print('         content not in the download: '+g)
    return 1 if fail else 0
if __name__=='__main__': sys.exit(main())
