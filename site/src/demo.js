import { mountGallery } from './gallery.js'
import './demo.css'

// Only this in-memory example changes. No provider or repository is contacted.
const initial = () => ({
  agent:0, mode:0, task:0, approved:false, test:0, reviewed:false,
  failure:'', metric:0, policy:0, diff:false, decision:''
})

export function mountDemo(panels, go) {
  const manual = initial()
  let state = manual
  const galleries = []
  const cards = panels.map((section,i) => {
    section.classList.add('demo',i>=6?'paired':i%2?'west':'east')
    const article = document.createElement('article')
    section.append(article)
    if(i>=6){
      const gallery = document.createElement('div')
      gallery.className='gallery'
      section.append(gallery)
      galleries.push(mountGallery(gallery,i===6?'lab':'control'))
    }
    return article
  })

  let lang
  const t = (tr,en) => lang==='tr'?tr:en
  const button = (label,key,value,active) =>
    `<button type="button" data-key="${key}" data-val="${value}" ${active===undefined?'':`aria-pressed="${active}"`}>${label}</button>`
  const jump = (i,label) => button(label+' →','go',i)
  const tabs = (key,items) => `<div class="pills">${items.map((label,i)=>button(label,key,i,i===state[key])).join('')}</div>`
  const info = text => '<div class="result" role="status">'+text+'</div>'

  function draw(){
    const {agent,mode,task,approved,test,reviewed,metric,policy,diff,decision}=state
    const {failure} = state
    const stage = decision ? 5 : reviewed ? 4 : test===2 ? 3 : test ? 2 : approved ? 1 : 0
    Object.assign(document.body.dataset,{agent,task,decision,approved,test,reviewed,stage,mode,failure})
    document.dispatchEvent(new Event('orbit-state'))
    const providers=['Claude','Codex','Antigravity',t('Yerel','Local')]
    const tasks=[t('Tema','Theme'),t('Arayüz','UI'),t('Testler','Tests')]
    const workers=['Claude','Codex','Claude']
    const paths=['theme.css','Toggle.tsx','theme.test.ts']
    const card=(i,name,title,body,content) => {
      cards[i].innerHTML=`<div class="tag">${String(i+3).padStart(2,'0')} / ${name} · ${t('Simülasyon','Simulation')}</div>
        <h2>${title}</h2><p>${body}</p>${content}`
    }

    card(0,t('Sağlayıcılar','Providers'),t('Modellerinizi <span>bir araya getirin.</span>','Bring your <span>models together.</span>'),
      t('“Karanlık mod ekle.” Bu isteği hangi model planlasın? Mevcut CLI aboneliklerinizi veya yerel bir modeli kullanabilirsiniz.',
        '“Add dark mode.” Which model should plan this request? Use your existing CLI subscriptions or a local model.'),
      tabs('agent',providers)+info([
        t('Claude Code · Abonelik limitleri geçerli.','Claude Code · Subscription limits apply.'),
        t('Codex CLI · Abonelik limitleri geçerli.','Codex CLI · Subscription limits apply.'),
        t('Antigravity CLI · Yalnızca salt okunur roller.','Antigravity CLI · Read-only roles only.'),
        'Ollama · LM Studio · llama.cpp'
      ][agent])+jump(3,t('İsteği incele','Explore the request')))

    card(1,'ASK / DESIGN / BUILD',t('Sorudan <span>koda.</span>','From question <span>to code.</span>'),
      t('Sohbette sorun, ⋯ menüsünden Eleştiri isteyin ve görevi Build’e aktarın.','Ask in Chat, request a critique from the ⋯ menu and send the task to Build.'),
      tabs('mode',['ASK','DESIGN','BUILD'].map((m,i)=>'<strong>'+m+'</strong><em>'+[t('İncele','Explore'),t('Tasarla','Plan'),t('Uygula','Apply')][i]+'</em>'))+info([
        t('Renkler nerede? Salt okunur inceleme, theme.css içindeki sabit renkleri buldu.','Where are the colors? A read-only scan found hardcoded colors in theme.css.'),
        t('Tema değişkenleri ve bir anahtar kullanın. İkinci model, tercihi kaydetmeyi önerdi.','Use theme variables and a toggle. A second model suggested saving the preference.'),
        t('Tercihi hatırlayan karanlık mod ekle. Planlayıcı: ','Add dark mode and remember the preference. Planner: ')+providers[agent]
      ][mode])+(mode===2?jump(4,t('Planı incele','See the plan')):button(['DESIGN →','BUILD →'][mode],'mode',mode+1)))

    const approve = button(t('Planı onayla','Approve plan')+' →','approve',1)
    card(2,t('Görevler','Tasks'),t('Bir istek, <span>üç görev.</span>','One request, <span>three tasks.</span>'),
      providers[agent]+t(' karanlık mod isteğini üçe böldü. Görevlere göz atıp planı onaylayın.',' split the dark mode request into three tasks. Inspect them and approve the plan.'),
      '<div class="tree">'+tabs('task',tasks.map((name,i)=>name+'<em>'+workers[i]+'</em>'))+'</div>'+info(workers[task]+' · '+paths[task]+'<br>'+[
        t('Açık ve koyu paletleri tanımla.','Define light and dark palettes.'),
        t('Tema seçimini hatırlayan düğmeyi ekle.','Add a toggle that remembers the theme.'),
        t('Kontrastı ve tercihin korunduğunu doğrula.','Check contrast and persistence.')
      ][task])+(approved?jump(5,t('Onaylandı · Çalışma alanları','Approved · Workspaces')):approve))

    card(3,t('İzolasyon','Isolation'),t('Her ajana <span>ayrı bir alan.</span>','A workspace <span>for every agent.</span>'),
      t('Her ajan kendi Git çalışma ağacında çalışır. Tema ve düğme paralel ilerler. Testler ikisini de bekler.',
        'Each agent works in a separate Git worktree. Palette and toggle run in parallel. Tests wait for both.'),
      tabs('task',tasks)+info((approved?'✓ ':t('Plan · ','Plan · '))+workers[task]+' · '+['theme','toggle','checks'][task]+'/'+paths[task])+
      (approved?jump(6,t('Kontrolleri çalıştır','Run checks')):jump(4,t('Planı onaylamaya git','Review the plan'))))

    const pending = !approved ? jump(4,t('Planı onayla','Approve the plan')) :
      test<2 ? jump(6,test ? t('Kontrastı düzelt','Fix contrast') : t('Testleri çalıştır','Run tests')) :
      jump(7,t('Denetimi başlat','Run review'))
    const escalated = failure==='retry'
    const message = escalated ? t('2/2 · Aynı hata tekrarlandı. Çalışma durdu ve size devredildi.','2/2 · Same error. Work stopped for your intervention.') :
      failure ? t('Sağlayıcı yanıt vermedi. Devre kesici açık. İstekler durdu.','Provider unavailable. Circuit open. Requests paused.') : [
        t('Kontrast testi bekliyor.','Contrast test pending.'),
        t('1/2 · Etiket çok koyu. Denetçi çağrılmadı.','1/2 · Label too dark. No reviewer called.'),
        t('Kayıtlar sıkıştırıldı. Denetim düzeyi · Atla / Hafif / <strong>Tam ✓</strong>','Logs compressed. Review level · Skip / Light / <strong>Full ✓</strong>')
      ][test]
    const check = !approved ? pending :
      failure ? button(escalated?t('Yeni koşu başlat','Start a new run'):t('Bağlantıyı düzelt ve yeniden başlat','Restore provider and restart'),'recover',0) :
      test===0 ? button(t('Testleri çalıştır','Run tests'),'test',1) :
      test===1 ? button(t('Düzelt ve tekrar dene','Fix and retry'),'test',2)+button(t('Aynı hata','Repeat error'),'failure','retry')+button(t('Sağlayıcı hatası','Provider outage'),'failure','provider') :
      jump(7,t('Denetime geç','Continue to review'))
    const pipeline=['Lint',t('Tip','Types'),t('Kontrast','Contrast'),t('Denetim','Review')].map((name,i)=>{
      const mark=test===0?'○':i<2?'✓':i===2?(test===1?'✕':'✓'):reviewed?'✓':'○'
      return '<b class="'+(mark==='✕'?'fail':mark==='✓'?'pass':'')+'">'+mark+' '+name+'</b>'
    }).join('')
    card(4,t('Yerel kontroller','Local checks'),t('Her adımda <span>AI gerekmez.</span>','Some steps <span>need no AI.</span>'),
      t('Ön kontrol ve otomatik düzeltmeden sonra yerel testler çalışır. Hata varsa model denetimi bekler.',
        'After prechecks and autofix, local tests run. A failure pauses model review.'),
      '<div class="pipeline">'+pipeline+'</div>'+info((failure?'<strong>ESCALATED</strong> · ':'')+message)+check)

    const review = !approved||test<2?pending:reviewed?jump(8,t('AI Lab’a geç','Explore AI Lab')):button(t('Denetimi başlat','Start review'),'reviewed',1)
    card(5,t('Bağımsız denetim','Independent review'),t('Biri yazar, <span>diğeri denetler.</span>','One writes, <span>another reviews.</span>'),
      t('Yeni bir ajan kodu salt okunur kipte inceler. Bu örnekte isteğe bağlı çapraz aile denetimi açık.',
        'A fresh agent reviews the code in read-only mode. This demo enables the optional cross-family review policy.'),
      info(reviewed?t('✓ Codex paleti, Claude düğmeyi doğruladı. Sayfa yenilendiğinde karanlık mod korunuyor.',
        '✓ Codex verified the palette, Claude the toggle. Dark mode survives a reload.'):test===2?t('Yerel kontroller geçti. Tam denetim hazır.','Local checks passed. Full review ready.'):t('Önce yerel kontrolleri tamamlayın.','Complete local checks first.'))+review)

    const data=[[[94,42],[89,31],[78,18]],[[88,36],[96,27],[80,16]],[[82,39],[86,33],[90,21]]][metric]
    const chart=data.map(([score,time],i)=>`<div class="stat"><b>Model ${'ABC'[i]}</b><i style="--score:${score}%"></i>${score}% · ${time} s</div>`).join('')
    card(6,'AI Lab',t('Hangi model <span>daha iyi?</span>','Which model <span>fits best?</span>'),
      t('Gölge A/B deneyi · Örnek başarı oranı ve süre. Yönlendirme için onayınız gerekir.','Shadow A/B test · Sample success rates and times. Routing changes need your approval.'),
      tabs('metric',tasks)+(diff?info('routing_policy.yaml<br>− '+tasks[metric]+' → Model X<br>+ '+tasks[metric]+' → Model '+'ABC'[metric]):chart)+
      (policy & (1<<metric)?info(t('✓ Sonraki görev için onaylandı.','✓ Approved for a future task.')):button(diff?t('Öneriyi onayla','Approve proposal'):t('Politika farkı','Policy diff'),'policy',metric+1))+
      jump(9,t('Son karar','Final call')))

    const result = decision==='merge'?t('✓ Karanlık mod örnek projeye eklendi.','✓ Dark mode merged into the sample project.'):t('Değişiklik reddedildi. Örnek proje aynı kaldı.','Rejected. Sample project unchanged.')
    card(7,t('Birleştirme','Merge'),t('Son karar <span>sizin.</span>','You make <span>the final call.</span>'),
      decision?result:t('Karanlık mod · Üç dosya. Örnek kod farkını inceleyin. Bu seçim deponuzu değiştirmez.',
        'Dark mode · Three files. Review the sample diff. Your repository stays untouched.'),
      info(`<div class="patch"><code>theme.css</code><b class="swatch">− #333</b><b class="swatch fixed">+ #eee</b></div>
        <div>Toggle.tsx · + ${t('Tema anahtarı','Theme switch')}</div>
        <div>theme.test.ts · + ${t('Kontrast testi','Contrast test')}</div>`)+
      (decision?button(t('Yeniden dene','Restart demo'),'reset',0)+jump(10,t('Veri kontrolü','Data control')):
      reviewed?button(t('Birleştir','Merge'),'decision','merge')+button(t('Reddet','Reject'),'decision','reject'):
      pending))
  }

  cards.forEach(card=>card.addEventListener('click',e=>{
    const el=e.target.closest('button[data-key]')
    if(!el)return
    const {key,val}=el.dataset
    if(key==='go')return go(Number(val))
    if(key==='reset') Object.assign(state,initial())
    else if(key==='failure')state.failure=val
    else if(key==='recover')Object.assign(state,{failure:'',test:0})
    else if(key==='approve') state.approved=true
    else if(key==='policy'){
      if(state.diff)state.policy|=1<<state.metric
      state.diff=!state.diff
    } else if(key==='decision')state.decision=val
    else {
      if(key==='agent'&&state.agent!==Number(val))Object.assign(state,initial())
      if(key==='metric')state.diff=false
      state[key]=Number(val)
    }
    draw()
    if(key==='approve'||key==='reset')go(key==='approve'?5:2)
    else (card.querySelector(`[data-key="${key}"][data-val="${val}"]`)||card.querySelector(':scope > button'))?.focus({preventScroll:true})
  }))
  function tour(index,phase=0){
    if(index===null||index<0)state=manual
    else {
      const step=index+(phase?.5:0)
      state={...initial(),mode:step>=3.5?2:0,approved:step>=4.5,
        test:step>=6.5?2:step>=6?1:0,reviewed:step>=7.5,
        diff:step===8,policy:step>=8.5?1:0,decision:step>=9.5?'merge':''}
    }
    draw()
  }
  window.addEventListener('orbit-tour',({detail})=>tour(detail.index,detail.phase))
  const update=language=>{
    lang=language
    galleries.forEach(update=>update(lang))
    draw()
  }
  update.tour=tour
  return update
}
