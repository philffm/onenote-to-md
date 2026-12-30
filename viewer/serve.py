#!/usr/bin/env python3
"""Browse and edit a onenote2md export like a notebook app. Standard library only.

  python3 viewer/serve.py ~/Documents/"OneNote Export"

Listens on 127.0.0.1 only. Edits are written straight to the Markdown files.
"""
import sys,os,re,json,base64,binascii,argparse,tempfile,threading,webbrowser,datetime as dt
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit,parse_qs,unquote
HERE=os.path.join(os.path.dirname(os.path.abspath(__file__)),'static')
LINE=re.compile(r'^( *)- \[(.*)\]\(<(.+\.md)>\)(?: · (\S+))?$')
INLINE={'.webp':'image/webp','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.gif':'image/gif','.pdf':'application/pdf'}
CSP="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
LOCK=threading.Lock()
unesc=lambda t:re.sub(r'\\([\\`*_\[\]<>])',r'\1',t)
class Library:
    def __init__(s,root): s.root=os.path.realpath(root); s.cache={}
    def notebooks(s):
        return sorted((d.name for d in os.scandir(s.root) if d.is_dir() and not d.name.startswith('.') and os.path.isfile(os.path.join(d.path,'README.md'))),key=str.lower)
    def pages(s,nb):
        d=os.path.join(s.root,nb); have={f for f in os.listdir(d) if f.endswith('.md') and f!='README.md' and not f.startswith('.')}; out=[]
        for l in s.read(os.path.join(d,'README.md')).splitlines():
            m=LINE.match(l)
            if m and m[3] in have: have.discard(m[3]); out.append({'file':m[3],'title':unesc(m[2]),'level':len(m[1])//2,'date':m[4] or ''})
        return out+[{'file':f,'title':f[:-3],'level':0,'date':''} for f in sorted(have)]
    def read(s,p):
        """cached by modification time"""
        st=os.stat(p); k=(st.st_mtime_ns,st.st_size); c=s.cache.get(p)
        if not c or c[0]!=k:
            with open(p,encoding='utf-8') as f: c=s.cache[p]=(k,f.read())
        return c[1]
    def page(s,nb,file):
        if nb not in s.notebooks() or file not in {p['file'] for p in s.pages(nb)}: raise LookupError
        return os.path.join(s.root,nb,file)
    def write(s,p,text):
        fd,t=tempfile.mkstemp(dir=os.path.dirname(p),prefix='.tmp-')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f: f.write(text)
            os.chmod(t,0o644); os.replace(t,p)
        except BaseException: os.path.exists(t) and os.unlink(t); raise
    def create(s,nb,title):
        if nb not in s.notebooks(): raise LookupError
        title=' '.join(title.split())[:120] or 'Untitled'; d=os.path.join(s.root,nb)
        n=max([int(m[1]) for m in (re.match(r'(\d+) ',f) for f in os.listdir(d)) if m],default=0)+1
        name=re.sub(r'[\x00-\x1f/\\:*?"<>|#^\[\]%]+',' ',title); file='%03d %s.md'%(n,' '.join(name.split())[:80].strip(' .') or 'Untitled'); now=dt.datetime.now(dt.timezone.utc)
        e=re.sub(r'([\\`*_\[\]<>])',r'\\\1',title)
        with open(os.path.join(d,file),'x',encoding='utf-8') as f: f.write('---\ntitle: %s\nnotebook: %s\ncreated: %s UTC\n---\n\n# %s\n\n'%(json.dumps(title,ensure_ascii=False),json.dumps(nb,ensure_ascii=False),now.strftime('%Y-%m-%d %H:%M'),e))
        r=os.path.join(d,'README.md'); s.write(r,s.read(r).rstrip('\n')+'\n- [%s](<%s>) · %s\n'%(e,file,now.strftime('%Y-%m-%d'))); return file
    def rename(s,nb,file,title):
        """new title in the page and the page list; the file keeps its name so links stay valid"""
        p=s.page(nb,file); title=' '.join(title.split())[:120] or 'Untitled'; e=re.sub(r'([\\`*_\[\]<>])',r'\\\1',title); t=s.read(p)
        m=re.match(r'(---\n.*?\n---\n\s*)?(# .*\n+)?',t,re.S if t.startswith('---\n') else 0); fm=m[1] or ''; rest=t[len(fm):]
        fm=re.sub(r'^title: .*$',lambda _:'title: '+json.dumps(title,ensure_ascii=False),fm,count=1,flags=re.M); rest=re.sub(r'\A# .*\n+','',rest)
        s.write(p,fm+'# '+e+'\n\n'+rest); r=os.path.join(s.root,nb,'README.md'); out=[]
        for l in s.read(r).splitlines():
            k=LINE.match(l); out.append('%s- [%s](<%s>)%s'%(k[1],e,file,' · '+k[4] if k[4] else '') if k and k[3]==file else l)
        s.write(r,'\n'.join(out)+'\n'); return title
    def add_image(s,nb,file,data):
        s.page(nb,file); b=base64.b64decode(data,validate=True)
        ext='png' if b[:8]==b'\x89PNG\r\n\x1a\n' else 'jpg' if b[:3]==b'\xff\xd8\xff' else 'gif' if b[:4]==b'GIF8' else 'webp' if b[:4]==b'RIFF' and b[8:12]==b'WEBP' else None
        if not ext: raise ValueError
        rel='assets/'+(re.sub(r'[^A-Za-z0-9._-]+','-',file[:-3]).strip('-.')[:44] or 'page'); d=os.path.join(s.root,nb,rel); os.makedirs(d,exist_ok=True); n=1
        while True:
            try:
                with open(os.path.join(d,'added-%03d.%s'%(n,ext)),'xb') as f: f.write(b)
                return '%s/added-%03d.%s'%(rel,n,ext)
            except FileExistsError: n+=1
    def search(s,q,limit=80):
        words=q.lower().split(); out=[]
        if not words: return out
        def snip(t):
            i=t.lower().find(words[0]); a=max(0,i-50); return ('…' if a else '')+' '.join(t[a:i+110].split())
        for nb in s.notebooks():
            for p in s.pages(nb):
                t=s.read(os.path.join(s.root,nb,p['file'])); body=re.sub(r'\A---\n.*?\n---\n','',t,flags=re.S)
                plain=unesc(re.sub(r'\]\([^)]*\)','',re.sub(r'!\[[^\]]*\]\([^)]*\)','',body))); hit=dict(nb=nb,file=p['file'],title=p['title']); low=plain.lower()
                if all(w in low for w in words):
                    lines=[l for l in plain.split('\n') if words[0] in l.lower()]; ink=bool(lines) and all(l.startswith('> ✍️') for l in lines)
                    rank=0 if all(w in p['title'].lower() for w in words) else 1
                    out.append((rank,{**hit,'kind':'handwriting' if ink else 'text','snippet':'' if not rank else snip(re.sub(r'^> ✍️ \*[^*]*\*','',lines[0]) if lines else plain)}))
                m=re.search(r'\]\((assets/[^/)]+)/',body); f=m and os.path.join(s.root,nb,m[1],'text-in-images.md')
                if f and os.path.isfile(f):
                    for sec in s.read(f).split('\n## '):
                        name,_,txt=sec.partition('\n')
                        if all(w in txt.lower() for w in words): out.append((2,{**hit,'kind':'image','image':name.replace('## ','').strip(),'snippet':snip(txt)}))
        out.sort(key=lambda x:x[0]); return [x for _,x in out[:limit]]
class H(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(s,*a): pass
    def send(s,code,body,ctype='application/json; charset=utf-8',**h):
        if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
        s.send_response(code); s.send_header('Content-Type',ctype); s.send_header('Content-Length',str(len(body))); s.send_header('X-Content-Type-Options','nosniff')
        s.send_header('Content-Security-Policy',CSP); s.send_header('Referrer-Policy','no-referrer')
        for k,v in {'Cache-Control':'no-cache',**{k.replace('_','-'):v for k,v in h.items()}}.items(): s.send_header(k,v)
        s.end_headers(); s.wfile.write(body)
    def guard(s):
        """only this app's own pages may talk to the server (no DNS rebinding, no other website)"""
        host=s.headers.get('Host',''); ok=host in s.server.hosts and s.headers.get('Origin') in (None,'http://'+host)
        if s.command!='GET': ok=ok and s.headers.get('Content-Type')=='application/json'
        if not ok: s.close_connection=True; s.send(403,{'error':'forbidden'})
        return ok
    def do_GET(s):
        if not s.guard(): return
        u=urlsplit(s.path); q={k:v[0] for k,v in parse_qs(u.query).items()}; L=s.server.lib; path=unquote(u.path)
        try:
            if path=='/api/tree': return s.send(200,[{'name':n,'pages':L.pages(n)} for n in L.notebooks()])
            if path=='/api/search': return s.send(200,L.search(q.get('q','')))
            if path=='/api/page':
                p=L.page(q.get('nb'),q.get('file')); t=L.read(p); return s.send(200,{'text':t,'version':str(L.cache[p][0][0])})
            if path.startswith('/files/'):
                nb,_,rel=path[7:].partition('/'); base=os.path.join(L.root,nb,'assets'); p=os.path.realpath(os.path.join(L.root,nb,rel))
                if nb not in L.notebooks() or not p.startswith(base+os.sep) or not os.path.isfile(p): raise LookupError
                with open(p,'rb') as f: b=f.read()
                t=INLINE.get(os.path.splitext(p)[1].lower())
                return s.send(200,b,t,Cache_Control='private, max-age=3600') if t else s.send(200,b,'application/octet-stream',Content_Disposition='attachment')
            p=os.path.realpath(os.path.join(HERE,path.lstrip('/') or 'index.html'))
            if not p.startswith(HERE+os.sep) or not os.path.isfile(p): raise LookupError
            t={'.js':'text/javascript','.css':'text/css','.html':'text/html'}.get(os.path.splitext(p)[1],'text/plain')
            with open(p,'rb') as f: s.send(200,f.read(),t+'; charset=utf-8')
        except (LookupError,FileNotFoundError,ValueError): s.send(404,{'error':'not found'})
    def body(s):
        n=int(s.headers.get('Content-Length') or 0)
        if not 0<n<=40_000_000: raise ValueError
        d=json.loads(s.rfile.read(n))
        if not isinstance(d,dict) or not all(isinstance(v,str) for v in d.values()): raise ValueError
        return d
    def do_PUT(s):
        if not s.guard(): return
        try:
            d=s.body(); L=s.server.lib
            with LOCK:
                p=L.page(d['nb'],d['file']); L.read(p)
                if str(L.cache[p][0][0])!=d['version']: return s.send(409,{'error':'The file was changed outside this window.'})
                L.write(p,d['text']); L.read(p); s.send(200,{'version':str(L.cache[p][0][0])})
        except LookupError: s.send(404,{'error':'not found'})
        except ValueError: s.close_connection=True; s.send(400,{'error':'bad request'})
    def do_POST(s):
        if not s.guard(): return
        try:
            d=s.body()
            L=s.server.lib
            with LOCK:
                if s.path=='/api/page': return s.send(201,{'file':L.create(d['nb'],d.get('title',''))})
                if s.path=='/api/image': return s.send(201,{'path':L.add_image(d['nb'],d['file'],d['data'])})
                if s.path=='/api/rename':
                    p=L.page(d['nb'],d['file']); L.read(p)
                    if str(L.cache[p][0][0])!=d['version']: return s.send(409,{'error':'The file was changed outside this window.'})
                    t=L.rename(d['nb'],d['file'],d['title']); x=L.read(p); return s.send(200,{'title':t,'text':x,'version':str(L.cache[p][0][0])})
            raise LookupError
        except LookupError: s.send(404,{'error':'not found'})
        except ValueError: s.close_connection=True; s.send(400,{'error':'bad request'})
def main():
    ap=argparse.ArgumentParser(description='Browse a onenote2md export in the browser.'); ap.add_argument('export'); ap.add_argument('--port',type=int,default=4180); ap.add_argument('--no-open',action='store_true'); a=ap.parse_args()
    lib=Library(a.export) if os.path.isdir(a.export) else sys.exit('No such folder: '+a.export)
    if not lib.notebooks(): sys.exit('No exported notebooks in '+a.export)
    try: srv=ThreadingHTTPServer(('127.0.0.1',a.port),H)
    except OSError: sys.exit('Port %d is in use, choose another with --port'%a.port)
    srv.lib=lib; srv.daemon_threads=True; srv.hosts={'127.0.0.1:%d'%a.port,'localhost:%d'%a.port}; url='http://localhost:%d'%a.port; print('Notebooks at %s (Ctrl+C stops)'%url,flush=True)
    if not a.no_open: webbrowser.open(url)
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
if __name__=='__main__': main()
