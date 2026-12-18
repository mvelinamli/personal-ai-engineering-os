import './metrics.css'

// Keep totals in memory. No URLs, timestamps, IDs or event logs.
const faq = document.querySelector('#faq')
const scenes = new Set()
const privacy = navigator.globalPrivacyControl || navigator.doNotTrack === '1'
let enabled = !privacy
try { enabled &&= sessionStorage.getItem('orbit.optOut') !== '1' } catch {}
const counts = {
  scenes: 0, tourStarts: 0, tourCompletions: 0, merges: 0, rejections: 0,
  modelCopyClicks: 0, trialCopyClicks: 0, githubClicks: 0, docsClicks: 0
}
const words = {
  tr: {
    title: 'Bu oturumda neleri denedim?',
    note: 'Yalnızca bu sayfa açıkken sayılır. Yenilemek sayaçları sıfırlar. Kimlik oluşturulmaz ve veriler gönderilmez.',
    labels: ['Farklı sahne', 'Başlatılan tur', 'Tamamlanan tur', 'Birleştirme', 'Ret', 'Kopyala · kendi modellerim', 'Kopyala · modelsiz', 'GitHub tıklaması', 'Kılavuz tıklaması'],
    reset: 'Sıfırla', export: 'JSON indir', toggle: 'Yerel sayaçlar', blocked: 'Tarayıcı gizlilik tercihi nedeniyle kapalı.'
  },
  en: {
    title: 'What did I try in this session?',
    note: 'Counts only while this page is open. Reloading clears the totals. No identifiers are created and no data is sent.',
    labels: ['Distinct scenes', 'Tours started', 'Tours completed', 'Merges', 'Rejections', 'Copy clicks · my models', 'Copy clicks · trial', 'GitHub clicks', 'Guide clicks'],
    reset: 'Reset', export: 'Download JSON', toggle: 'Local counters', blocked: 'Disabled by your browser privacy setting.'
  }
}

let values = []
function refresh() {
  Object.values(counts).forEach((value,i) => { if(values[i]) values[i].textContent = value })
}
function reset() {
  scenes.clear()
  for (const key of Object.keys(counts)) counts[key] = 0
  refresh()
}
function count(key) {
  if (!enabled) return
  counts[key]++
  refresh()
}
function mount() {
  if (!faq.lastElementChild || faq.querySelector('.metrics')) return
  const text = words[document.documentElement.lang] || words.en
  const panel = document.createElement('details')
  panel.className = 'metrics'
  panel.innerHTML = `<summary>${text.title}</summary><p>${text.note}</p>
    <label><input type="checkbox"> ${text.toggle}</label>
    <dl>${text.labels.map(label=>'<dt>'+label+'</dt><dd></dd>').join('')}</dl>
    <button>${text.reset}</button><button>${text.export}</button>`
  const input = panel.querySelector('input')
  const [clear, save] = panel.querySelectorAll('button')
  values = [...panel.querySelectorAll('dd')]
  function sync() {
    input.checked = enabled
    clear.disabled = save.disabled = !enabled
    refresh()
  }
  if (privacy) {
    input.disabled = true
    panel.querySelector('p').textContent = text.blocked
  }
  input.onchange = () => {
    enabled = input.checked
    try { sessionStorage.setItem('orbit.optOut',enabled?'0':'1') } catch {}
    reset()
    sync()
  }
  clear.onclick = reset
  save.onclick = () => {
    const link = document.createElement('a')
    link.download = 'orbit.json'
    link.href = URL.createObjectURL(new Blob([JSON.stringify(counts,null,2)],{type:'application/json'}))
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),1000)
  }
  sync()
  faq.lastElementChild.before(panel)
}
new MutationObserver(mount).observe(faq,{childList:true})
new MutationObserver(()=>{
  if (!enabled) return
  scenes.add(document.body.dataset.scene)
  counts.scenes = scenes.size
  refresh()
}).observe(document.body,{attributeFilter:['data-scene']})

window.addEventListener('orbit-tour',({detail})=>{
  if (detail.index===0 && detail.phase===0) count('tourStarts')
})
window.addEventListener('orbit-tour-complete',()=>count('tourCompletions'))
document.addEventListener('click',event=>{
  if (!enabled || event.defaultPrevented) return
  const control = event.target.closest('button,a')
  if (!control) return
  if (control.matches('[data-key="decision"]')) count(control.dataset.val==='merge'?'merges':'rejections')
  if (control.matches('.terminal button')) {
    const trial = document.querySelector('#kurulum .options button:nth-child(2)')
    count(trial?.getAttribute('aria-pressed')==='true'?'trialCopyClicks':'modelCopyClicks')
  }
  if (control.matches('a[href^="https://github.com/"]')) count(control.href.includes('README')?'docsClicks':'githubClicks')
})
