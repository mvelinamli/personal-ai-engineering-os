import {readFile,writeFile} from 'node:fs/promises'
import {copy} from '../src/copy.js'

const base=process.env.ORBIT_SITE_URL ? new URL(process.env.ORBIT_SITE_URL) : null
if(base){
  if(!/^https?:$/.test(base.protocol)||base.search||base.hash||base.username||base.password)
    throw Error('Use an http(s) site URL without credentials, query or fragment')
  if(!base.pathname.endsWith('/'))base.pathname+='/'
}
const url=file=>base ? new URL(file,base).href : './'+file
const write=(file,content)=>writeFile('dist/'+file,content)
const original=await readFile('dist/index.html','utf8')
const languages=['tr','en']
for(const lang of languages){
  const tr=lang==='tr', c=copy[lang]
  const title=tr?'aios — Yapay zekâ ajanlarınız, tek merkezde':'aios — Your AI coding agents in one hub'
  const description=tr?'Claude, Codex ve yerel modellerle kodlama görevlerini planlayın. Git çalışma ağaçları, bağımsız denetim ve AI Lab ile tanışın.':'Plan coding tasks with Claude, Codex and local models. Explore isolated Git worktrees, independent review and AI Lab in an interactive demo.'
  const page=url(lang+'.html')
  const image=url('orbit-'+lang+'.png')
  const docs='https://github.com/mvelinamli/personal-ai-engineering-os/blob/main/README'+(tr?'.tr':'')+'.md'
  const meta=`<title>${title}</title>
<meta name="description" content="${description}">
<link rel="canonical" href="${page}">
${languages.map(l=>'<link rel="alternate" hreflang="'+l+'" href="'+url(l+'.html')+'">').join('\n')}
<link rel="alternate" hreflang="x-default" href="${url('tr.html')}">
<meta property="og:type" content="website">
<meta property="og:title" content="${title}">
<meta property="og:description" content="${description}">
<meta property="og:locale" content="${tr?'tr_TR':'en_US'}">
<meta property="og:url" content="${page}">
<meta property="og:image" content="${image}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="${title}">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:image" content="${image}">
<meta name="twitter:title" content="${title}">
<meta name="twitter:description" content="${description}">`
  const summary=`<noscript>
<style>body> :not(noscript){display:none!important}body{padding:6vw;background:#050508;color:white;font:18px/1.65 sans-serif}noscript{display:block;max-width:760px;margin:auto}noscript p{max-width:none;color:#c5cbe0}noscript h1,noscript h2{font-size:clamp(26px,4vw,50px)}noscript a{display:inline;color:#9abbff}</style>
<a href="./tr.html">Türkçe</a> · <a href="./en.html">English</a>
<h1>${title}</h1><p>${description} ${c.intro}</p>
<h2>ASK · DESIGN · BUILD</h2>
<p>${tr?'Sohbette kodunuzu sorun, Eleştiri ile öneriyi değerlendirin ve görevi Build’e aktarın. Planı siz onaylarsınız. Ajanlar ayrı Git çalışma ağaçlarında çalışır. Yerel testlerden sonra değişiklikleri inceleyip birleştirmeye siz karar verirsiniz.':'Ask about your code in Chat, request a critique and send the task to Build for plan approval. Agents work in separate Git worktrees. After local checks, review the changes and decide whether to merge.'}</p>
<p>${c.trust[1]}</p><a href="${docs}">${c.guide} ↗</a>
<h2>${c.faq}</h2>${c.questions.map(([q,a])=>'<details><summary>'+q+'</summary><p>'+a+'</p></details>').join('')}
</noscript>`
  const html=original.replace('<html lang="tr">','<html lang="'+lang+'">')
    .replace(/<title>.*?<\/title>/,meta).replace('<body>','<body>'+summary)
    .replace('<h1></h1><p></p>','<h1>'+c.title+'</h1><p>'+c.intro+'</p>')
  await write(lang+'.html',html)
  if(tr)await write('index.html',html)
}
if(base)await write('sitemap.xml','<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'+languages.map(l=>'<url><loc>'+url(l+'.html').replaceAll('&','&amp;')+'</loc></url>').join('')+'</urlset>')
await write('robots.txt','User-agent: *\nAllow: /\n'+(base?'Sitemap: '+url('sitemap.xml')+'\n':''))
