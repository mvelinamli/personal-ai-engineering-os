// Run from checkout with ui dependencies installed, Playwright Core and Chrome.
// PLAYWRIGHT_ROOT points to a directory containing node_modules/playwright-core.
import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'
import { createServer } from '../../ui/node_modules/vite/dist/node/index.js'
const {chromium}=createRequire(resolve(process.env.PLAYWRIGHT_ROOT||'.','package.json'))('playwright-core')
const ui=fileURLToPath(new URL('../../ui',import.meta.url))
const out=fileURLToPath(new URL('../public/img',import.meta.url))
process.chdir(ui)
const vite=await createServer({root:ui,server:{host:'127.0.0.1',port:5278,hmr:false}})
await vite.listen()
const browser=await chromium.launch({channel:'chrome'})
const date='2026-12-16T12:00:00Z'
const files=['theme.css','Toggle.tsx','theme.test.ts']
const ids=['theme','toggle','checks']
const changes=[
  ['  --label: #333;','  --label: #eee;'],
  ['const dark = false;', 'const dark = localStorage.getItem("theme") === "dark";'],
  ['', 'expect(contrast(label, background)).toBeGreaterThanOrEqual(4.5);']
]
try {
for(const tr of [false,true])for(const stage of ['plan','ide','contrast','run','lab','search']){
  const t=(a,b)=>tr?a:b
  const titles=[t('Koyu renk paletini tanımla','Define the dark palette'),t('Tema seçimini hatırla','Remember the theme choice'),t('Kontrastı ve tercihi doğrula','Verify contrast and persistence')]
  const request=t('Karanlık mod ekle','Add dark mode')
  const state=({plan:'AWAITING_PLAN_APPROVAL',ide:'EXECUTING_TASKS',contrast:'ESCALATED'})[stage]||'AWAITING_MERGE_APPROVAL'
  const project={id:'orbit',path:'/demo/orbit',name:'orbit',added_at:date}
  const plan={summary:t('Karanlık mod için palet ve arayüz paralel hazırlanır. İki görev bitince testler çalışır.','Build the dark palette and theme switch in parallel. Run checks after both tasks finish.'),tasks:ids.map((task_id,i)=>({task_id,title:titles[i],objective:titles[i],assigned_profile:i===1?'Codex':'Claude',task_category:'feature',allowed_paths:[files[i]],acceptance_criteria:[],depends_on:i===2?ids.slice(0,2):[]}))}
  const tasks=ids.map((task_id,i)=>({task_id,attempt:1,state:stage==='plan'?'PENDING':stage==='ide'?(i===2?'PENDING':'WORKING'):stage==='contrast'&&i===2?'ESCALATED':'APPROVED',fingerprints:[],telemetry_event_ids:[]}))
  const snapshot={run_id:'darkmode',project_id:project.id,state,request,base_commit:'d2bf45a',created_at:date,updated_at:date,last_seq_id:1,task_count:3,tasks,plan}
  const models=['Claude','Codex','Local'].map((provider,i)=>({provider,role:'worker',model_name:'Model '+'ABC'[i],success_rate:[.94,.89,.78][i],calls:100,avg_duration_ms:[42000,31000,18000][i],median_duration_ms:[39000,29000,17000][i],tokens_in:25000+i*1400,tokens_out:7050+i*140,verify_tiers:{skip:10,light:25,full:65}}))
  const items=ids.map((task_id,i)=>({...models[i===1?1:0],event_id:task_id,started_at:date,project_name:'orbit',run_id:'darkmode',task_id,attempt:i===2?2:1,duration_ms:31000+i*3100,lines_added:1,lines_deleted:i===2?0:1,gate_passed:true,verifier_approved:true,failure_tag:'none'}))
  const page=await browser.newPage({viewport:{width:1440,height:900},deviceScaleFactor:2,timezoneId:'UTC'})
  page.on('pageerror',e=>console.error(e.message))
  await page.routeWebSocket('**/*',ws=>{
    if(stage==='contrast')ws.send(JSON.stringify({seq_id:1,timestamp:date,run_id:'darkmode',event_type:'run.escalation_needed',payload:{detail:t('theme.test.ts · Etiket kontrastı düşük (#333).','theme.test.ts · Label contrast too low (#333).')}}))
  })
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url())
    const path=url.pathname
    if(url.origin!=='http://127.0.0.1:5278')return route.abort()
    if(!path.startsWith('/api/'))return route.continue()
    let json=[]
    if(path==='/api/projects')json=[project]
    if(path.endsWith('/snapshot'))json=snapshot
    if(path==='/api/runs')json=[snapshot]
    if(path.endsWith('/health'))json={server_time:date,providers:[]}
    if(path.endsWith('/tree'))json={entries:files.map(name=>({name,path:name,kind:'file'})),truncated:false}
    if(path.endsWith('/search'))json={matches:['[data-theme=dark] {',changes[1][1]].map((text,i)=>({text,path:files[i],line:1,column:text.indexOf('dark')+1})),truncated:false}
    if(path.endsWith('/models'))json={models}
    if(path.endsWith('/executions'))json={items,total:3}
    if(path.endsWith('/diff')){
      const i=ids.indexOf(path.split('/').at(-2)), f=files[i], [old,line]=changes[i]
      json={files:[{path:f,added:1,deleted:old?1:0}],truncated:false,diff:['diff --git a/'+f+' b/'+f,'--- a/'+f,'+++ b/'+f,'@@ -1,'+Number(!!old)+' +1 @@',...(old?['-'+old]:[]),'+'+line].join('\n')}
    }
    return route.fulfill({json})
  })
  await page.goto('http://127.0.0.1:5278/')
  await page.evaluate(async({stage,request,tr})=>{
    const {default:{createElement:h}}=await import('/node_modules/.vite/deps/react.js')
    const {default:{createRoot}}=await import('/node_modules/.vite/deps/react-dom_client.js')
    const {Shell}=await import('/src/App.tsx')
    const {ShellProvider}=await import('/src/layout/shellState.ts')
    const {runTab,mergeTab}=await import('/src/layout/tabs.ts')
    const {ApiContext}=await import('/src/hooks.ts')
    const {ApiClient}=await import('/src/api/client.ts')
    const {applyLocale,I18nProvider}=await import('/src/i18n/index.ts')
    applyLocale(tr?'tr':'en')
    const tabs=[runTab('orbit','darkmode',request)]
    if(stage==='run')tabs.push(mergeTab('orbit','darkmode',tr?'Birleştirme':'Merge'))
    const initial={tabs,activity:stage==='search'?'search':'explorer',activeProjectId:'orbit',activeTabId:tabs.at(-1).id,view:stage==='lab'?'lab':'workspace',mode:'build',activeRunId:'darkmode',agentOpen:false}
    const value=new ApiClient({baseUrl:location.origin,token:()=>'fixture'})
    const node=document.createElement('div')
    node.id='root'
    document.getElementById('root').replaceWith(node)
    createRoot(node).render(h(I18nProvider,null,h(ApiContext.Provider,{value},h(ShellProvider,{initial},h(Shell,{gen:0})))))
  },{stage,request,tr})
  if(stage==='search')await page.locator('input[type=search]').first().fill('dark',{timeout:4000})
  await page.getByText(request,{exact:true}).first().waitFor({timeout:5000})
  await page.waitForTimeout(650)
  const content=await page.locator('body').innerText()
  console.log(stage,content.slice(0,620))
  if(!content.includes(stage==='lab'?'Model A':stage==='run'?'#eee':stage==='contrast'?'#333':stage==='search'?'dark':titles[0]))throw Error('Unexpected capture: '+stage)
  await page.screenshot({path:resolve(out,stage+(tr?'-tr':'')+'.png')})
  await page.close()
}
}finally{await browser.close();await vite.close()}
