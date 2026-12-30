import {html,render,useState,useEffect,useRef,useCallback} from '/vendor/preact-htm.js'
import {Marked} from '/vendor/marked.js'

const api=async(path,opt)=>{const r=await fetch(path,opt&&{...opt,headers:{'Content-Type':'application/json'},body:JSON.stringify(opt.body)}),d=await r.json();if(!r.ok)throw Object.assign(new Error(d.error),{status:r.status});return d}
const enc=encodeURIComponent, esc=s=>s.replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))
const go=(nb,file)=>{location.hash=enc(nb)+'/'+enc(file)}
const here=()=>{try{const[a,b]=location.hash.slice(1).split('/').map(decodeURIComponent);return{nb:a||'',file:b||''}}catch{return{nb:'',file:''}}}
// front matter and title stay out of the editor, and go back untouched on save
const split=t=>{const m=t.match(/^(---\n[\s\S]*?\n---\n\s*)?(# .*\n+)?/);return{head:m[0],body:t.slice(m[0].length),created:(m[1]?.match(/created: (.*)/)||[])[1]||''}}

function markdown(text,nb){
  const url=h=>/^assets\//.test(h)?'/files/'+enc(nb)+'/'+h:/^(https?:|mailto:)/i.test(h)?h:null
  const m=new Marked({breaks:true,gfm:true,renderer:{
    html:t=>/^<br\s*\/?>$/i.test(t.text.trim())?'<br>':esc(t.text),
    image(t){const u=url(t.href);return u?`<img loading="lazy" src="${esc(u)}" alt="${esc(t.text)}" data-img="${esc((t.href.match(/(img-\d+|ink-\d+)/)||[''])[0])}">`:esc(t.text)},
    link(t){const u=url(t.href),x=this.parser.parseInline(t.tokens);if(!u)return x;if(t.text==='without annotations')return`<button class="ink" data-clean="${esc(u)}" aria-pressed="true">Ink on</button>`;return`<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${x}</a>`}}})
  return m.parse(text)
}

function Search({onPick}){
  const[q,setQ]=useState(''),[res,setRes]=useState(null),[at,setAt]=useState(0),box=useRef()
  useEffect(()=>{const k=e=>{if((e.metaKey||e.ctrlKey)&&e.key==='k'){e.preventDefault();box.current.focus();box.current.select()}};addEventListener('keydown',k);return()=>removeEventListener('keydown',k)},[])
  useEffect(()=>{if(q.trim().length<2){setRes(null);return}let live=true;const t=setTimeout(()=>api('/api/search?q='+enc(q)).then(r=>{if(live){setRes(r);setAt(0)}}).catch(()=>{}),120);return()=>{live=false;clearTimeout(t)}},[q])
  const pick=r=>{if(!r)return;onPick(r);setRes(null);box.current.blur()}
  const key=e=>{if(e.key==='Escape'){setRes(null);box.current.blur()}else if(res&&e.key==='ArrowDown'){e.preventDefault();setAt(Math.min(at+1,res.length-1))}else if(res&&e.key==='ArrowUp'){e.preventDefault();setAt(Math.max(at-1,0))}else if(e.key==='Enter')pick(res?.[at])}
  const kinds={image:'in a picture',handwriting:'handwriting'}
  return html`<div class="search"><input ref=${box} id="q" type="search" placeholder="Search notes, handwriting and slides (⌘K)" aria-label="Search" value=${q} onInput=${e=>setQ(e.target.value)} onKeyDown=${key} onFocus=${()=>q.trim().length>1&&!res&&api('/api/search?q='+enc(q)).then(setRes)} onBlur=${()=>setTimeout(()=>setRes(null),180)}/>
    ${res&&html`<ul class="results">${res.length?res.map((r,i)=>html`<li key=${i} class=${i===at?'on':''} onMouseDown=${e=>{e.preventDefault();pick(r)}}><b>${r.title}</b><small>${r.nb}${kinds[r.kind]?' · '+kinds[r.kind]:''}</small>${r.snippet&&html`<span>${r.snippet}</span>`}</li>`):html`<li class="none">Nothing found for “${q}”</li>`}</ul>`}</div>`
}

function Page({nb,page,jump,onRename}){
  const[doc,setDoc]=useState(null),[err,setErr]=useState(''),[edit,setEdit]=useState(false),[state,setState]=useState(''),[zoom,setZoom]=useState(null)
  const cur=useRef(null),timer=useRef(),busy=useRef(Promise.resolve()),area=useRef(),view=useRef(),dlg=useRef()
  const save=useCallback(()=>{clearTimeout(timer.current);const c=cur.current;if(!c?.dirty)return busy.current;c.dirty=false;setState('Saving…')
    return busy.current=busy.current.then(async()=>{if(c.stop)return;try{c.version=(await api('/api/page',{method:'PUT',body:{nb:c.nb,file:c.file,text:c.head+c.body.trimEnd()+'\n',version:c.version}})).version;if(cur.current===c&&!c.dirty)setState('Saved')}
      catch(e){c.dirty=true;c.stop=e.status===409;setState(c.stop?'Not saved: this file was changed elsewhere. Copy your text, then reload.':'Not saved. Is the server still running?')}})},[])
  useEffect(()=>{let live=true;setDoc(null);setErr('');setEdit(false);setState('');cur.current=null
    api(`/api/page?nb=${enc(nb)}&file=${enc(page.file)}`).then(d=>{if(!live)return;const s=split(d.text);cur.current={nb,file:page.file,version:d.version,...s};setDoc(s);if(!s.body.trim())setEdit(true)}).catch(()=>live&&setErr('This page could not be opened.'))
    return()=>{live=false;save()}},[nb,page.file])
  useEffect(()=>{const k=e=>{if((e.metaKey||e.ctrlKey)&&e.key==='e'){e.preventDefault();toggle()}if((e.metaKey||e.ctrlKey)&&e.key==='s'){e.preventDefault();save()}},b=e=>{if(cur.current?.dirty){save();e.preventDefault()}};addEventListener('keydown',k);addEventListener('beforeunload',b);return()=>{removeEventListener('keydown',k);removeEventListener('beforeunload',b)}})
  const toggle=()=>{if(!cur.current)return;if(edit){save();setDoc({...cur.current})}setEdit(!edit)}
  const rename=async t=>{const c=cur.current;t=t.trim();if(!c||!t||t===page.title)return;await save();if(c.dirty)return
    try{const r=await api('/api/rename',{method:'POST',body:{nb,file:page.file,title:t,version:c.version}});c.version=r.version;c.head=split(r.text).head;setState('Saved');onRename()}catch{setState('The title could not be changed.')}}
  const typed=()=>{const c=cur.current;c.body=area.current.value;c.dirty=true;size();clearTimeout(timer.current);timer.current=setTimeout(save,800)}
  const images=async files=>{const a=area.current;for(const f of files){setState('Adding picture…')
    try{const data=await new Promise((ok,no)=>{const r=new FileReader;r.onload=()=>ok(r.result.split(',')[1]);r.onerror=no;r.readAsDataURL(f)}),{path}=await api('/api/image',{method:'POST',body:{nb,file:page.file,data}});if(area.current!==a)return;a.setRangeText(`\n![${(f.name||'picture').replace(/[^\w. -]/g,'')}](${path})\n`,a.selectionStart,a.selectionEnd,'end');typed()}catch{setState('That picture could not be added (PNG, JPEG, GIF or WebP up to 25 MB).')}}}
  const dropped=e=>{const f=[...(e.clipboardData||e.dataTransfer).files].filter(f=>f.type.startsWith('image/'));if(f.length){e.preventDefault();images(f)}}
  const size=()=>{const a=area.current;if(a){a.style.height='auto';a.style.height=a.scrollHeight+'px'}}
  useEffect(()=>{if(edit){size();area.current?.focus({preventScroll:true})}},[edit,doc])
  useEffect(()=>{if(doc&&!edit&&jump?.image&&jump.file===page.file){const i=view.current?.querySelector(`[data-img="${CSS.escape(jump.image)}"]`);if(i){view.current.querySelectorAll('img').forEach(x=>x.loading='eager');const f=()=>i.scrollIntoView({block:'center'});f();i.classList.add('found');const t=setTimeout(f,500);return()=>clearTimeout(t)}}},[doc,edit,jump])
  useEffect(()=>{if(zoom)dlg.current?.showModal()},[zoom])
  const click=e=>{const b=e.target.closest('.ink');if(b){const p=b.closest('p'),i=p.previousElementSibling?.querySelector('img');if(!i)return;const on=b.getAttribute('aria-pressed')==='true';i.dataset.inked??=i.getAttribute('src');i.src=on?b.dataset.clean:i.dataset.inked;b.setAttribute('aria-pressed',!on);b.textContent=on?'Ink off':'Ink on'}else if(e.target.tagName==='IMG')setZoom({src:e.target.src,alt:e.target.alt})}
  if(err)return html`<p class="empty">${err}</p>`
  return html`<article><header>${edit?html`<input id="title" class="title" aria-label="Page title" defaultValue=${page.title} onBlur=${e=>rename(e.target.value)} onKeyDown=${e=>e.key==='Enter'&&area.current.focus()}/>`:html`<h1>${page.title}</h1>`}<p class="meta">${doc?.created.replace(' UTC','')||page.date} <span role="status">${state}</span></p>${doc&&html`<button class="edit" onClick=${toggle}>${edit?'Done':'Edit'}</button>`}</header>
    ${doc&&(edit?html`<textarea ref=${area} id="body" aria-label="Page text in Markdown" placeholder="Start writing. Paste or drop pictures here." value=${cur.current?.body} onInput=${typed} onPaste=${dropped} onDrop=${dropped}></textarea>`
      :html`<div class="md" ref=${view} key=${page.file} onClick=${click} dangerouslySetInnerHTML=${{__html:markdown(doc.body,nb)}}></div>`)}
    ${zoom&&html`<dialog ref=${dlg} onClose=${()=>setZoom(null)} onClick=${()=>dlg.current.close()}><img src=${zoom.src} alt=${zoom.alt}/></dialog>`}</article>`
}

function App(){
  const[tree,setTree]=useState(null),[at,setAt]=useState(here()),[jump,setJump]=useState(null),[fail,setFail]=useState(false),[naming,setNaming]=useState(false),list=useRef(),main=useRef()
  const load=()=>api('/api/tree').then(t=>{setTree(t);return t})
  useEffect(()=>{load().catch(()=>setFail(true));const h=()=>setAt(here());addEventListener('hashchange',h);return()=>removeEventListener('hashchange',h)},[])
  const nb=tree?.find(n=>n.name===at.nb)||(at.nb?null:tree?.[0]),book=nb||tree?.[0],page=book?.pages.find(p=>p.file===at.file)||(at.file?null:book?.pages[0])
  useEffect(()=>{main.current&&(main.current.scrollTop=0);list.current?.querySelector('[aria-current]')?.scrollIntoView({block:'nearest'});if(page)document.title=page.title+' · '+book.name},[book?.name,page?.file])
  if(fail)return html`<p class="empty">The notebooks could not be loaded. Is the server running?</p>`
  if(!tree)return null
  const add=async e=>{e.preventDefault();const t=new FormData(e.target).get('title');try{const{file}=await api('/api/page',{method:'POST',body:{nb:book.name,title:t}});await load();setNaming(false);go(book.name,file)}catch{setNaming('The page could not be created.')}}
  const keys=e=>{const d={ArrowDown:1,ArrowUp:-1}[e.key];if(!d)return;e.preventDefault();const p=book.pages[book.pages.indexOf(page)+d];if(p){go(book.name,p.file);requestAnimationFrame(()=>list.current.querySelector(`[data-f="${CSS.escape(p.file)}"]`)?.focus())}}
  return html`<div class=${'app c'+tree.indexOf(book)%7+(at.file?' open':'')}>
    <div class="bar"><button class="back" onClick=${()=>location.hash=enc(book.name)}>Pages</button><strong>${book.name}</strong><${Search} onPick=${r=>{setJump(r);go(r.nb,r.file)}}/></div>
    <nav class="books" aria-label="Notebooks">${tree.map((n,i)=>html`<a key=${n.name} class=${'c'+i%7} href=${'#'+enc(n.name)} aria-current=${n===book?'true':undefined}><i></i><span>${n.name}</span></a>`)}</nav>
    <nav class="pages" aria-label="Pages" ref=${list} onKeyDown=${keys}>
      ${naming?html`<form onSubmit=${add}><input id="new-title" name="title" aria-label="Title of the new page" placeholder="Page title" autofocus ref=${e=>e?.focus()} onKeyDown=${e=>{e.stopPropagation();e.key==='Escape'&&setNaming(false)}}/><button>Add</button>${naming!==true&&html`<small>${naming}</small>`}</form>`:html`<button class="new" onClick=${()=>setNaming(true)}>+ Add page</button>`}
      ${book.pages.map(p=>html`<a key=${p.file} data-f=${p.file} class=${'l'+Math.min(p.level,2)} href=${'#'+enc(book.name)+'/'+enc(p.file)} aria-current=${p===page?'page':undefined}><span>${p.title}</span><small>${p.date}</small></a>`)}</nav>
    <main ref=${main}>${page?html`<${Page} key=${book.name+page.file} nb=${book.name} page=${page} jump=${jump} onRename=${load}/>`:html`<p class="empty">This page is not in the export.</p>`}</main></div>`
}
render(html`<${App}/>`,document.getElementById('app'))
