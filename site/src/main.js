import './metrics.js'
import "@fontsource-variable/inter"
import './style.css'
import 'lenis/dist/lenis.css'
import Lenis from 'lenis'
import gsap from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

import { copy } from './copy.js'
import { mountDemo } from './demo.js'

gsap.registerPlugin(ScrollTrigger)
let reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
const lenis = new Lenis({ smoothWheel: !reduced })
lenis.on('scroll', ScrollTrigger.update)
const $ = selector => document.querySelector(selector)
const panels = [...document.querySelectorAll('section')]
const updateDemo = mountDemo(panels.slice(2,10), i => navigate('#'+panels[i].id))
const last = panels.length-1
const repo = 'https://github.com/mvelinamli/personal-ai-engineering-os'
const commands = [
  'git clone '+repo+'.git\ncd personal-ai-engineering-os',
  'cd daemon && uv sync && uv run aios bootstrap && uv run aios doctor',
  'uv run aios serve',
  'cd ui && npm ci && npm run dev'
]
let render, active = -1, progress = 0, mock = 0, step = 0, timer, text

const end = () => $('main').offsetHeight-innerHeight
let touring=false, paused=false, elapsed=0, phase=-1, moving=false
const urlLang=()=>new URLSearchParams(location.search).get('lang') || location.pathname.match(/\/(en|tr)\.html$/)?.[1]
function setURL(hash, push=false){
  const url=new URL(location.href)
  const lang=document.documentElement.lang
  if(/\/(en|tr)\.html$/.test(url.pathname)){
    url.pathname=url.pathname.replace(/(en|tr)\.html$/,lang+'.html')
    url.searchParams.delete('lang')
  } else url.searchParams.set('lang',lang)
  url.hash=hash
  if(url.href!==location.href)history[push?'pushState':'replaceState'](null,'',url)
}

async function loadScene(){
  const canvas=$('canvas')
  const fallback=$('.fallback')
  canvas.addEventListener('webglcontextlost',()=>{
    render=null
    fallback.hidden=false
    canvas.hidden=true
  })
  try {
    const {createScene}=await import('./scene.js')
    render=createScene(canvas)
    render(progress,0)
    fallback.hidden=true
  } catch(error){
    render=null
    canvas.hidden=true
    console.warn('WebGL',error)
  }
}

function controls(container,labels,selected,choose) {
  const row = document.createElement('div')
  row.className = 'options'
  labels.forEach((label,i)=>{
    const button = document.createElement('button')
    button.textContent = label
    button.onclick = () => {
      choose(i)
      select(i)
    }
    row.append(button)
  })
  function select(n) {
    Array.from(row.children).forEach((b,i)=>b.setAttribute('aria-pressed',i===n))
  }
  select(selected)
  container.append(row)
  choose(selected)
}

$('.terminal button').onclick = async ()=>{
  const status=$('#kurulum small')
  const code=$('.terminal code')
  try {
    await navigator.clipboard.writeText(code.textContent)
    status.textContent=text.clipboard[1]
  } catch {
    getSelection().selectAllChildren(code)
    status.textContent=text.clipboard[2]
  }
  clearTimeout(timer)
  timer=setTimeout(setup,2500)
}

const trial = [
  commands[0],
  `cd daemon
export AIOS_TRY_HOME="$(mktemp -d)"
export UV_CACHE_DIR="$(uv cache dir)"
HOME="$AIOS_TRY_HOME" uv run aios bootstrap &&
cp ../examples/config.mock.example.yaml "$AIOS_TRY_HOME/.aios/config.yaml" &&
HOME="$AIOS_TRY_HOME" uv run aios doctor`,
  'HOME="$AIOS_TRY_HOME" uv run aios serve',
  commands[3]
]
function setup() {
  clearTimeout(timer)
  const code = $('.terminal code')
  code.textContent = (mock ? trial : commands)[step]
  code.scrollTop = 0
  $('#kurulum small').textContent = (mock && text.mock[step-1]) || text.hints[step]
}
const pad = n => String(n).padStart(2,'0')
const menu = $('#chapters')
$('#menu').onclick = () => menu.showModal()
function status(){
  const stage=Number(document.body.dataset.stage || 0)
  const steps=$('#steps')
  steps.hidden=touring||active<2||active>9
  steps.innerHTML=text.stages.map((name,i)=>
    '<a href="#'+panels[[4,5,6,7,9][i]].id+'" '+(stage===i?'aria-current="step"':'')+'>'+(i<stage?'✓ ':'')+name+'</a>').join('')
  $('#tourbar').hidden=!touring
  $('#pause').textContent=paused?text.resume:text.pause
  $('#exit').textContent=text.exit
}
function highlight(){
  status()
  $('footer em').textContent=text.scenes[active]
  document.body.dataset.scene=active

  $('footer div b').textContent = pad(active+1)
  $('footer a').href = active===last ? '#faq' : '#'+panels[active+1].id
  $('footer a b').textContent = active===last ? (document.documentElement.lang==='tr'?'SSS':'FAQ') : text.next
  document.querySelectorAll('nav a,aside a,#chapters a').forEach(a=>{
    a.setAttribute('aria-current',a.hash==='#'+panels[active]?.id?'step':'false')
  })
}
function motion(){
  document.documentElement.dataset.motion = reduced?'off':'on'
  lenis.options.smoothWheel = !reduced
  const button = $('#motion')
  button.title = reduced ? text.play : text.motion
  button.setAttribute('aria-label',button.title)
  button.setAttribute('aria-pressed',String(reduced))
  button.querySelector('path').setAttribute('d',reduced?'M6 4l13 8-13 8z':'M8 5v14M16 5v14')
}
$('#motion').onclick = () => {
  reduced = !reduced
  try { localStorage.setItem('orbit.reduced',String(reduced)) } catch {}
  motion()
  update(progress)
}
function translate(lang){
  document.documentElement.lang = lang
  text = copy[lang]
  document.title=lang==='tr'?'aios — Yapay zekâ ajanlarınız, tek merkezde':'aios — Your AI coding agents in one hub'
  $('#site-name').textContent=document.title
  $('#faq').setAttribute('aria-label',text.faq)
  $('#steps').setAttribute('aria-label',lang==='tr'?'Görev ilerlemesi':'Task progress')
  $('#tourbar').setAttribute('aria-label',text.tour)
  $('nav').setAttribute('aria-label',text.menu)
  try { localStorage.setItem('orbit.lang',lang) } catch {}
  document.querySelectorAll('.languages button').forEach(b=>{
    b.setAttribute('aria-pressed',b.lang===lang)
    b.onclick = ()=>{translate(b.lang);setURL(location.hash)}
  })
  motion()
  $('.skip').textContent = text.skip
  $('#menu').title = text.menu
  $('#menu').setAttribute('aria-label',text.menu)
  menu.setAttribute('aria-label',text.menu)
  menu.querySelector('button').setAttribute('aria-label',text.close)
  $('.docs b').textContent = text.docs
  $('.docs').setAttribute('aria-label',text.docs)
  $('#kurulum .primary b').textContent = text.guide
  const docs = repo+'/blob/main/README'+(lang==='tr'?'.tr':'')+'.md'
  $('.docs').href = $('#kurulum .primary').href = docs
  $('#giris h1').innerHTML = text.title
  $('#giris p').textContent = text.intro
  $('.badges').textContent = text.badges
  $('#giris .primary b').textContent = text.start
  $('nav').replaceChildren()
  $('footer aside').replaceChildren()
  menu.querySelector('div').replaceChildren()
  text.scenes.forEach((label,i)=>{
    const link = document.createElement('a')
    link.href = '#'+panels[i].id
    link.title = pad(i+1)+' · '+label
    link.setAttribute('aria-label',link.title)
    $('footer aside').append(link)
    const chapter = link.cloneNode()
    chapter.textContent = link.title
    menu.querySelector('div').append(chapter)
    if([2,4,8,11].includes(i)){
      const navLink = link.cloneNode()
      navLink.textContent = label
      $('nav').append(navLink)
    }
  })
  for(const [i,[title,body]] of [[1,text.problem],[10,text.trust],[11,text.setup]]){
    const target = i===last ? $('#kurulum article') : panels[i]
    target.innerHTML = '<div class="tag">'+pad(i+1)+' / '+text.scenes[i]+'</div><h2>'+title+'</h2><p>'+body+'</p>'
  }
  $('#tour').textContent = text.tour+' · 54s'
  $('#direct').textContent = text.scenes[last]
  panels[1].innerHTML+='<table>'+text.comparison.map((row,i)=>'<tr>'+row.map(label=>i?'<td>'+label+'</td>':'<th scope="col">'+label+'</th>').join('')+'</tr>').join('')+'</table><a href="#providers">'+text.scenes[2]+' →</a>'
  panels.forEach((panel,i)=>panel.setAttribute('aria-label',text.scenes[i]))
  updateDemo(lang)
  controls($('#kurulum article'),text.paths,mock,i=>{mock=i;setup()})
  controls($('#kurulum article'),text.steps,step,i=>{step=i;setup()})
  $('.terminal button').setAttribute('aria-label',text.clipboard[0])
  $('#faq').innerHTML = '<h2>'+text.faq+'</h2>'+ text.questions.map(([q,a])=>'<details><summary>'+q+'</summary><p>'+a+'</p></details>').join('')+
    '<div><a href="#giris">↑ '+text.back+'</a><a href="'+repo+'">GitHub ↗</a><a href="'+docs+'">'+text.docs+' ↗</a><a href="'+repo+'/blob/main/LICENSE">MIT ↗</a></div>'
  if(active>=0) highlight()
}
let language = 'tr'
try {
  language = localStorage.getItem('orbit.lang') || language
  const preference = localStorage.getItem('orbit.reduced')
  if(preference!==null) reduced = preference==='true'
} catch {}
translate((urlLang()||language)==='en'?'en':'tr')
history.scrollRestoration='manual'
function update(p){
  progress=p
  const index=Math.round(p*last)
  if(active!==index){
    active=index
    $('#site-name').hidden=index===0
    panels.forEach((panel,i)=>panel.inert=i!==index)
    highlight()
  }
  if(reduced)render?.(index/last,0)
}
update(0)
ScrollTrigger.create({start:0,end,onUpdate:self=>update(self.progress)})

function navigate(hash,instant=false,record=true){
  const index=panels.findIndex(panel=>'#'+panel.id===hash)
  const faq=hash==='#faq'
  if(index<0&&!faq)return
  if(record)setURL(hash,true)
  moving=true
  const target=faq?$('#faq'):panels[index]
  lenis.scrollTo(faq?end()+innerHeight:index/last*end(),{
    immediate:instant||reduced,duration:touring?.65:.9,
    onComplete:()=>{
      moving=false
      if(!touring){
        target.tabIndex=-1
        target.focus({preventScroll:true})
      }
    }
  })
}

// Tour samples have their own state, restored on exit.
function sample(index,part=0){
  window.dispatchEvent(new CustomEvent('orbit-tour',{detail:{index,phase:part}}))
}
function advance(delta){
  elapsed+=delta
  if(elapsed>=54000){
    window.dispatchEvent(new Event('orbit-tour-complete'))
    return stop()
  }
  const next=Math.floor(elapsed/2250)
  if(next!==phase){
    phase=next
    const i=Math.floor(phase/2)
    sample(i,phase%2)
    if(!(phase%2))navigate('#'+panels[i].id,false,false)
  }
  const clock=$('#tourbar time')
  const remaining='0:'+pad(Math.ceil((54000-elapsed)/1000))
  if(clock.textContent!==remaining)clock.textContent=remaining
}
function stop(){
  if(!touring)return
  touring=false
  sample(-1)
  status()
  setURL('#'+panels[active].id)
}
$('#tour').onclick=()=>{
  if(touring)return
  touring=true
  paused=false
  elapsed=0
  phase=-1
  status()
  advance(0)
  $('#pause').focus()
}
$('#pause').onclick=()=>{paused=!paused;status()}
$('#exit').onclick=stop
function interrupt(){
  moving=false
  stop()
}
for(const event of ['wheel','touchmove'])addEventListener(event,interrupt,{passive:true})
document.addEventListener('click',e=>{
  if(touring&&e.target.closest('main, #menu, nav, footer, .brand')&&!e.target.closest('#tour')){
    stop()
    if(e.target.closest('.demo article button')){e.preventDefault();e.stopPropagation()}
  }
},true)
document.addEventListener('click',e=>{
  const link=e.target.closest('a[href^="#"]')
  if(!link||e.defaultPrevented||e.metaKey||e.ctrlKey)return
  e.preventDefault()
  menu.close()
  navigate(link.hash)
})
document.addEventListener('keydown',e=>{
  if($('dialog[open]')||e.altKey||e.metaKey||e.ctrlKey)return
  if(e.key==='Escape')return stop()
  if(e.key==='ArrowDown'||e.key==='ArrowUp')interrupt()
  if(!['ArrowLeft','ArrowRight','PageDown','PageUp'].includes(e.key)||scrollY>end()+2||e.target.closest('code'))return
  e.preventDefault()
  interrupt()
  const i=Math.max(0,active+(['ArrowRight','PageDown'].includes(e.key)?1:-1))
  navigate(i>last?'#faq':'#'+panels[i].id)
})
function restore(){
  if(touring){touring=false;sample(-1);status()}
  if(urlLang()==='tr'||urlLang()==='en')translate(urlLang())
  navigate(location.hash||'#giris',true,false)
}
addEventListener('popstate',restore)
requestAnimationFrame(()=>{
  navigate(location.hash||'#giris',true,false)
  setURL(location.hash)
  loadScene()
})
addEventListener('resize',()=>{if(reduced)update(progress)})
const stateObserver=new MutationObserver(()=>{
  status()
  if(reduced)render?.(active/last,0)
})
stateObserver.observe(document.body,{attributes:true,attributeFilter:['data-agent','data-task','data-decision','data-stage','data-mode','data-test','data-failure','data-reviewed','data-approved']})
stateObserver.observe(document.documentElement,{attributeFilter:['lang']})
let settle, lastOffset=scrollY, direction=0
addEventListener('scroll',()=>{
  direction=Math.sign(scrollY-lastOffset)
  lastOffset=scrollY
  clearTimeout(settle)
  settle=setTimeout(()=>{
    if(touring||moving||$('dialog[open]'))return
    const offset=scrollY-end()
    if(offset>2){
      if(offset>innerHeight*.5)setURL('#faq')
      return
    }
    setURL('#'+panels[active].id)
    const y=active/last*end()
    // Only help the current gesture reach its destination, never pull it backwards.
    if(!reduced&&direction*(y-scrollY)>3&&Math.abs(y-scrollY)<innerHeight*.24)lenis.scrollTo(y,{duration:.35})
  },280)
},{passive:true})
const story = $('main'), faqRegion = $('#faq'), footer = $('footer'), setupPanel = $('#kurulum')
let previousOffset
gsap.ticker.add((time,delta)=>{
  if(document.hidden)return
  if(touring&&!paused)advance(delta)
  lenis.raf(time*1000)
  const after=Math.max(0,scrollY-end())
  if(after!==previousOffset){
    setupPanel.style.translate='0 -'+after+'px'
    previousOffset=after
  }
  if(footer.hidden!==(after>20))footer.hidden=after>20
  const inFAQ=after>=innerHeight*.85
  if(story.inert!==inFAQ){
    if(inFAQ)story.inert=true
    faqRegion.setAttribute('role',inFAQ?'main':'region')
    if(!inFAQ)story.inert=false
  }
  if(!reduced&&after<innerHeight)render?.(progress,time)
})
