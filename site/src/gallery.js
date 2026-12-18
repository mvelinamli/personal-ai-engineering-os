import './gallery.css'

// Coordinates in the matching 16:10 product captures.
const details = {
  run:[.91,.20,'Birleştirme kararı','Merge controls'],
  lab:[.49,.39,'Model istatistikleri','Model statistics'],
  settings:[.3,.26,'Ortam denetimi','Environment check'],
  ide:[.40,.52,'Paralel görevler','Parallel tasks'],
  plan:[.35,.39,'Plan onayı','Plan approval'],
  contrast:[.49,.21,'Kontrast hatası','Contrast failure'],
  search:[.14,.36,'Arama sonuçları','Search results']
}

const labels = {
  tr: {
    lab: 'AI Lab', settings: 'Sistem sağlığı', run: 'Birleştirme',
    plan:'Plan', ide: 'Görevler', contrast:'Hata', search: 'Arama', open: 'Ekranı büyüt', close: 'Kapat',
    zoom: 'Yakınlaştır', fit: 'Sığdır', views: 'aios ekranları'
  },
  en: {
    lab: 'AI Lab', settings: 'System health', run: 'Merge',
    plan:'Plan', ide: 'Tasks', contrast:'Error', search: 'Search', open: 'Expand screenshot', close: 'Close',
    zoom: 'Zoom in', fit: 'Fit', views: 'aios screens'
  }
}

export function mountGallery(element, kind) {
  const screens = kind === 'lab' ? ['lab', 'settings'] : ['run', 'plan', 'ide', 'contrast', 'search']
  let current = screens[0]
  let language = 'tr'
  element.innerHTML = `
    <button type="button" class="shot-preview" aria-haspopup="dialog">
      <img width="2880" height="1800" decoding="async">
      <i class="focus-point" aria-hidden="true"></i><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6"/></svg>
    </button>
    <div class="shot-tabs" role="group"></div><div class="shot-caption"></div>`
  const preview = element.querySelector('.shot-preview')
  const image = preview.querySelector('img')
  const tabs = element.querySelector('.shot-tabs')
  const modal = document.createElement('dialog')
  modal.className = 'shot-dialog'
  modal.setAttribute('data-lenis-prevent', '')
  modal.innerHTML = `<div class="shot-tools"><strong></strong><button class="shot-zoom"></button>
    <button class="shot-close" autofocus>×</button></div>
    <div class="shot-scroll" tabindex="0"><img></div>`
  document.body.append(modal)
  const zoom = modal.querySelector('.shot-zoom')
  const close = modal.querySelector('.shot-close')
  const scroller = modal.querySelector('.shot-scroll')
  const full = scroller.querySelector('img')

  const section = element.closest('section')
  function loadActiveImage() {
    if (section.inert) return
    const path = import.meta.env.BASE_URL + 'img/' + current + (language === 'tr' ? '-tr' : '') + '.png'
    if (image.getAttribute('src') !== path) image.src = path
  }
  new MutationObserver(loadActiveImage).observe(section, { attributes:true, attributeFilter:['inert'] })

  function setZoom(active) {
    scroller.classList.toggle('zoomed', active)
    zoom.textContent = labels[language][active ? 'fit' : 'zoom']
    const [x,y] = details[current]
    scroller.scrollLeft = active ? scroller.scrollWidth*x-scroller.clientWidth/2 : 0
    scroller.scrollTop = active ? scroller.scrollHeight*y-scroller.clientHeight/2 : 0
  }
  zoom.onclick = () => setZoom(!scroller.classList.contains('zoomed'))
  close.onclick = () => modal.close()
  modal.onclick = event => {
    if (event.target === modal) modal.close()
  }
  preview.onclick = () => {
    full.onload = () => { if (modal.open) setZoom(scroller.classList.contains('zoomed')) }
    full.src = image.src
    full.alt = image.alt
    modal.showModal()
    setZoom(true)
  }
  const buttons = screens.map(screen => {
    const button = document.createElement('button')
    button.type = 'button'
    button.onclick = () => {
      current = screen
      update(language)
    }
    tabs.append(button)
    return button
  })

  function update(lang) {
    language = lang
    const text = labels[lang]
    const name = text[current]
    const [x,y,tr,en]=details[current]
    const detail = lang==='tr'?tr:en
    const marker = preview.querySelector('.focus-point')
    marker.style.left=x*100+'%'
    marker.style.top=y*100+'%'
    preview.title=detail
    element.querySelector('.shot-caption').textContent = (lang==='tr'?'Gerçek arayüz · Örnek veriler · ':'Real UI · Sample data · ')+detail
    loadActiveImage()
    image.alt = 'aios · ' + name
    preview.setAttribute('aria-label', text.open + ' · ' + name)
    tabs.setAttribute('aria-label', text.views)
    modal.setAttribute('aria-label', name)
    modal.querySelector('strong').textContent = detail
    close.setAttribute('aria-label', text.close)
    buttons.forEach((button, i) => {
      button.textContent = text[screens[i]]
      button.setAttribute('aria-pressed', String(screens[i] === current))
    })
  }
  return update
}
