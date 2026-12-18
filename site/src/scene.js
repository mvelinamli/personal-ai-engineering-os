import * as T from 'three'
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js'

const tau = Math.PI * 2
const ease = T.MathUtils.smoothstep
const mix = T.MathUtils.lerp
const additive = { transparent: true, blending: T.AdditiveBlending, depthWrite: false }
function geometry(vertices, colors) {
  const geo = new T.BufferGeometry()
  geo.setAttribute('position', new T.Float32BufferAttribute(vertices, 3))
  if (colors) geo.setAttribute('color', new T.Float32BufferAttribute(colors, 3))
  return geo
}

function haloTexture() {
  const surface = document.createElement('canvas')
  surface.width = surface.height = 128
  const ctx = surface.getContext('2d')
  const g = ctx.createRadialGradient(64,64,0,64,64,64)
  for (const [r,a] of [[0,1],[.1,.8],[.24,.32],[.55,.085],[1,0]]) {
    g.addColorStop(r, 'rgba(255,255,255,'+a+')')
  }
  ctx.fillStyle = g
  ctx.fillRect(0,0,128,128)
  return new T.CanvasTexture(surface)
}

// Winding strands share a wave, with different phases around the tube.
function orbit(mobile, random, glow) {
  const root = new T.Group()
  const paths = [], colors = [], dust = [], dustColors = []
  const strands = mobile ? 310 : 760
  const samples = mobile ? 118 : 196
  for (let i=0; i<strands; i++) {
    const phase = tau*random()
    const width = .07 + .23*random()**2
    const offset = (random()-.5)**3 * 1.6
    const intensity = .19 + random()**4*.81
    let previous, last
    for (let j=0; j<=samples; j++) {
      const a = tau*j/samples
      const v = phase + 3*a + .65*Math.sin(a*2)
      const r = .98 + offset + width*Math.cos(v) + .065*Math.sin(a*3)
      const x = r*Math.cos(a)
      const y = r*Math.sin(a)
      const z = width*Math.sin(v) + .23*Math.sin(2*a+.6)
      const point = [x,y,z]
      const violet = .5 + .5*Math.cos(a-.4)
      const light = intensity*(.42 + .58*Math.sin(2*a+phase*.22)**2)
      const color = [(.065+.49*violet)*light, (.43-.36*violet)*light, light]
      if (previous) {
        paths.push(...previous,...point)
        colors.push(...last,...color)
      }
      previous = point
      last = color
      if (random()<.041) {
        const d = random()**3*.55
        dust.push(...point.map(k=>k+d*(random()-.5)))
        dustColors.push(.24+.5*violet,.52-.2*violet,1)
      }
    }
  }
  const lines = new T.LineSegments(geometry(paths,colors), new T.LineBasicMaterial({
    ...additive, vertexColors:true
  }))
  const sparks = new T.Points(geometry(dust,dustColors), new T.PointsMaterial({
    ...additive, vertexColors:true, map:glow, size:.019
  }))
  root.add(lines,sparks)
  for (let i=0;i<36;i++) {
    const a = tau*i/36
    const flare = new T.Sprite(new T.SpriteMaterial({
      ...additive, map:glow, color:Math.cos(a)>.2 ? 0x6b20ff : 0x125eff
    }))
    flare.position.set(Math.cos(a),Math.sin(a),.23*Math.sin(2*a+.6))
    flare.scale.setScalar(1.65)
    root.add(flare)
  }
  root.rotation.order='ZXY'
  return (scene, time, opacity) => {
    if (!root.parent) scene.add(root)
    root.visible = opacity>0
    root.rotation.set(.87+.08*Math.sin(time*.24),0,.55)
    lines.rotation.z = sparks.rotation.z = .13*Math.sin(time*.28)
    for (const child of root.children) {
      child.material.opacity = opacity*(child===lines ? (mobile?.135:.063) : child===sparks ? .95 : .16)
    }
  }
}

export function createScene(canvas) {
  const renderer = new T.WebGLRenderer({canvas,alpha:true,antialias:true})
  const scene = new T.Scene()
  const camera = new T.PerspectiveCamera(47,1,.04,70)
  const mobile = matchMedia('(max-width: 760px), (pointer: coarse)').matches

  let seed = 754
  const random = () => ((seed = Math.imul(1664525,seed)+1013904223 >>> 0) / 4294967296)
  const glow = haloTexture()
  const focus = new T.Group()
  scene.add(focus)
  const animateOrbit = orbit(mobile,random,glow)
  const shell = new T.LineSegments(new T.WireframeGeometry(new T.IcosahedronGeometry(1,5)),
    new T.LineBasicMaterial({...additive,color:0x628aff}))
  const shards = shell.geometry.attributes.position
  const base = shards.array.slice()
  focus.add(shell)

  const room = new RoomEnvironment()
  const pmrem = new T.PMREMGenerator(renderer)
  scene.environment = pmrem.fromScene(room,.04).texture
  room.dispose()
  pmrem.dispose()
  const sphere = new T.Mesh(new T.SphereGeometry(.73,64,48),new T.MeshPhysicalMaterial({
    color:0x748bff,roughness:.08,transmission:.66,ior:1.48,thickness:1.4,
    clearcoat:1,iridescence:.75,transparent:true
  }))
  const shine = new T.Sprite(new T.SpriteMaterial({...additive,map:glow,color:0x5337ff}))
  shine.scale.setScalar(4)
  shine.position.z=-.8
  focus.add(sphere,shine)
  const light = new T.DirectionalLight(0x9884ff,4)
  light.position.set(-2,3,2)
  scene.add(light)

  function beacon(parent, color, size, ...position) {
    const sprite = new T.Sprite(new T.SpriteMaterial({...additive,map:glow,color}))
    sprite.position.set(...position)
    sprite.scale.setScalar(size)
    parent.add(sprite)
  }

  const network = new T.Group(), boxes = new T.Group(), review = new T.Group()
  focus.add(network, boxes, review)
  const edges = []
  const blue = 0x348cff, purple = 0x9c54ff
  for (let i=0; i<6; i++) {
    const a=i*tau/6+.21
    const joint = [.74*Math.cos(a),.74*Math.sin(a),.15*Math.sin(a*2)]
    edges.push(0,0,0,...joint)
    beacon(network,i%2 ? blue : purple,.86,...joint)
    beacon(network,0xffffff,.16,...joint)
    for (const sign of [-1,1]) {
      const b=a+.23*sign
      const end = [1.08*Math.cos(b),1.08*Math.sin(b),.18*sign]
      edges.push(...joint,...end)
      beacon(network,0xb8bcff,.24,...end)
    }
  }
  network.add(new T.LineSegments(geometry(edges),new T.LineBasicMaterial({...additive,color:0x7293ff})))
  const cube = new T.BoxGeometry(.62,.62,.62)
  const outline = new T.EdgesGeometry(cube)
  for(let i=0;i<3;i++){
    const box = new T.Group()
    boxes.add(box)
    const color = [blue,purple,0x6666ff][i]
    const glass = new T.Mesh(cube,new T.MeshPhysicalMaterial({
      transparent:true,color,roughness:.15,metalness:.25,depthWrite:false,side:T.DoubleSide
    }))
    const frame = new T.LineSegments(outline,new T.LineBasicMaterial({...additive,color:0xabcaff}))
    box.add(glass,frame)
    for (const scale of [.42,.52,.84]) {
      const inner = new T.LineSegments(outline,new T.LineBasicMaterial({...additive,color}))
      inner.scale.setScalar(scale)
      box.add(inner)
    }
    beacon(box,color,1.9,0,0,0)
    beacon(box,0xe4efff,.3,0,0,0)
  }
  for(const sign of [-1,1]){
    const orb = sphere.clone()
    orb.material = sphere.material.clone()
    const color = sign===1 ? purple : blue
    orb.material.color.setHex(color)
    orb.material.emissive.setHex(color).multiplyScalar(.17)
    orb.position.x=sign*.74
    orb.scale.setScalar(.47)
    review.add(orb)
    beacon(review,color,2.25,sign*.74,0,-.31)
    for (const slope of [-1,1]){
      const ring = new T.Mesh(new T.TorusGeometry(.46,.004,6,96),new T.MeshBasicMaterial({...additive,color}))
      ring.rotation.set(slope*.84,.44,.4)
      ring.position.x=sign*.74
      review.add(ring)
    }
  }
  // Each caption lives in the same coordinate space as its object.
  const captions = []
  function caption(parent, x,y,tr,en=tr,selected) {
    const el=document.createElement('canvas')
    el.width=384; el.height=84
    const ctx=el.getContext('2d')
    const map=new T.CanvasTexture(el)
    map.colorSpace=T.SRGBColorSpace
    const sprite=new T.Sprite(new T.SpriteMaterial({map,transparent:true,depthTest:false,depthWrite:false}))
    sprite.renderOrder=50
    sprite.position.set(x,y,0)
    parent.add(sprite)
    let language='',active
    captions.push((lang,size)=>{
      sprite.scale.set(size*384/84,size,1)
      const next=selected?.()
      if(language===lang && active===next)return
      active=next
      language=lang
      ctx.clearRect(0,0,384,84)
      const message=lang==='en'?en:tr
      ctx.font='600 37px system-ui'
      const width=Math.min(380,ctx.measureText(message).width+54)
      ctx.beginPath()
      ctx.roundRect((384-width)/2,2,width,80,40)
      ctx.fillStyle=active?'#2853c7':'#090b20e8'
      ctx.fill()
      ctx.strokeStyle=active?'#c1ddff':'#a5b8ff88'
      ctx.lineWidth=2
      ctx.stroke()
      ctx.textAlign='center'
      ctx.fillStyle='#e2ebff'
      ctx.fillText(message,192,55,width-42)
      map.needsUpdate=true
    })
  }
  const providers=new T.Group(), modes=new T.Group(), gates=new T.Group(), shield=new T.Group()
  const boxLabels=new T.Group(), planLabels=new T.Group()
  focus.add(providers,modes,gates,shield,boxLabels,planLabels)
  const hoop=new T.TorusGeometry(1,.008,6,96)
  function ring(parent,x,y,size,color){
    const mesh=new T.Mesh(hoop,new T.MeshBasicMaterial({...additive,color}))
    mesh.position.set(x,y,0)
    mesh.scale.setScalar(size)
    parent.add(mesh)
    return mesh
  }
  const routes=[]
  // Three stacked rhombi use the same silhouette as the header mark.
  const brand=new T.Group()
  focus.add(brand)
  for(let i=0;i<3;i++){
    const layer=new T.Shape()
    layer.moveTo(-.27,0)
    layer.lineTo(0,.135)
    layer.lineTo(.27,0)
    layer.lineTo(0,-.135)
    layer.closePath()
    const mesh=new T.Mesh(new T.ShapeGeometry(layer),new T.MeshBasicMaterial({
      color:[0xdaf7ff,0x74a5ff,0x9a66ff][i],transparent:true,depthWrite:false
    }))
    mesh.position.set(0,(1-i)*.118,.55-i*.012)
    mesh.renderOrder=10-i
    brand.add(mesh)
  }
  const pulses=[]
  const satellites=[]
  ;[['Claude'],['Codex'],['Antigravity'],['Yerel','Local']].forEach(([tr,en],i)=>{
    const x=i%2?.64:-.64,y=i<2?.61:-.61
    const color=i%2?purple:blue
    routes.push(0,0,0,x,y,0)
    pulses.push(ring(providers,x,y,.2,color))
    beacon(providers,color,1.2,x,y,0)
    beacon(providers,0xffffff,.25,x,y,0)
    caption(providers,x,y+Math.sign(y)*.32,tr,en,()=>Number(document.body.dataset.agent)===i)
    beacon(providers,0xb8caff,.22,0,0,0)
    satellites.push([providers.children.at(-1),x,y])
  })
  providers.add(new T.LineSegments(geometry(routes),new T.LineBasicMaterial({...additive,color:0x9cafff})))
  ;['ASK','DESIGN','BUILD'].forEach((name,i)=>{
    const y=(1-i)*.65
    const color=[blue,0x6666ff,purple][i]
    ring(modes,0,y,.84,color).rotation.x=1.24
    ring(modes,0,y,.75,color).rotation.x=1.24
    beacon(modes,color,1.5,0,y,0)
    caption(modes,0,y,name,name,()=>Number(document.body.dataset.mode)===i)
    const x=(i-1)*.69
    const names=[['Tema','Theme'],['Arayüz','UI'],['Testler','Tests']][i]
    caption(boxLabels,x,i===1?1:-.92,...names,()=>Number(document.body.dataset.task)===i)
    caption(planLabels,x,i===1?.88:-.68,...names,()=>Number(document.body.dataset.task)===i)
  })
  for(const side of [-1,1]){
    caption(review,side*.69,-.53,...(side===1?['Denetçi','Reviewer']:['Geliştirici','Builder']))
  }
  for(let i=0;i<5;i++){
    const color=i<2?blue:purple
    const x=(i-2)*.36
    ring(gates,x,0,.91-i*.15,color).rotation.y=1.26
    beacon(gates,color,.8,x,0,0)
  }
  caption(gates,-.62,-1.1,'Girdi','Input')
  caption(gates,.65,-.58,'Bağlam','Context')
  const contour=new T.Shape()
  contour.moveTo(0,1)
  contour.quadraticCurveTo(.45,.74,.84,.67)
  contour.bezierCurveTo(.84,-.5,.57,-.74,0,-1.06)
  contour.bezierCurveTo(-.57,-.74,-.84,-.5,-.84,.67)
  contour.quadraticCurveTo(-.45,.74,0,1)
  const boundary=new T.BufferGeometry().setFromPoints(contour.getPoints(48))
  for(let i=0;i<20;i++){
    const loop=new T.LineLoop(boundary,new T.LineBasicMaterial({...additive,color:i%3?0x3849ad:purple}))
    loop.scale.setScalar(1-i*.017)
    loop.position.z=-i*.022
    shield.add(loop)
  }
  shield.add(new T.Line(geometry([-.34,.05,0,-.09,-.21,0,.37,.31,0]),new T.LineBasicMaterial({...additive,color:0xc8e7ff})))
  beacon(shield,blue,2.6,0,0,-.4)
  beacon(shield,purple,1.4,0,-.55,-.2)
  function fade(group,amount) {
    group.visible = amount>0
    if(group.visible) group.traverse(obj=>{
      if(obj.material) obj.material.opacity=amount*(obj.geometry===cube ? .23 : 1)
    })
  }

  const count = mobile ? 380 : 1000
  const stars = Array.from({length:count},(_,i)=>{
    const a = tau*random(), z = random()*2-1, r = Math.sqrt(1-z*z)
    return {
      x:random()-.5,y:random()-.5,z:random()*10,
      shell:[r*Math.cos(a),r*Math.sin(a),z],
      lane:[Math.cos(i%32*tau/32),Math.sin(i%32*tau/32)],
      speed:random()
    }
  })
  const points = new T.Points(geometry(new Float32Array(count*3)),
    new T.PointsMaterial({...additive,map:glow,color:0xbccfff,size:.058}))
  const success=new T.Color(0x49ffcb), declined=new T.Color(0xff7995)
  const rays = new T.LineSegments(geometry(new Float32Array(count*6)),
    new T.LineBasicMaterial({...additive,color:0x725dff}))
  points.frustumCulled = rays.frustumCulled = false
  scene.add(points,rays)
  let decisionTime=0,priorDecision,gateClock=0
  let w,h,px=0,py=0,flow=0,lastTime=0
  window.addEventListener('pointermove',e=>{
    if(e.pointerType==='mouse') {
      px=e.clientX/innerWidth-.5
      py=.5-e.clientY/innerHeight
    }
  })
  return (p,t)=>{
    if (!t) { px=py=flow=0; camera.position.x=camera.position.y=0 }
    if (w!==innerWidth || h!==innerHeight) {
      w=innerWidth; h=innerHeight
      renderer.setPixelRatio(Math.min(devicePixelRatio,2))
      renderer.setSize(w,h,false)
      camera.aspect=w/h
      camera.updateProjectionMatrix()
    }
    const step = p*11
    const stage = i=>1-ease(Math.abs(step-i),.18,.87)
    const compact = w<=760 && h>=w
    p = Math.min(step,2)*.21 + ease(step,2,8)*.19 + ease(step,10,11)*.39
    const enter = ease(p,.015,.16), breakUp = ease(p,.27,.41)
    const core = ease(p,.31,.46), rush = ease(p,.67,.94)
    const travel = 2*ease(p,0,.3)+2*breakUp+10*rush
    camera.position.z=6-travel
    camera.position.x=mix(camera.position.x,px*.18*(1-rush),.06)
    camera.position.y=mix(camera.position.y,py*.18*(1-rush),.06)
    const height = 2*Math.tan(camera.fov*Math.PI/360)*(6-Math.min(4,travel))
    const width = height*w/h
    const radius = compact ? Math.min(.365*width,.174*height) : Math.min(.204*width,.37*height)
    const side=step<=2 ? .21-.42*breakUp : -.21*Math.cos(Math.PI*Math.min(5,step-2))
    const detail=ease(step,1,2)
    const scale=radius*(1-detail*(compact?.21:.09))
    focus.position.set(compact ? 0 : side*width,compact ? -(.19+.046*detail)*height : .01*height,0)
    const labelHeight=Math.min(.21,(compact?23:27)*height/(h*scale))
    for(const update of captions) update(document.documentElement.lang,labelHeight)
    focus.scale.setScalar(scale)
    animateOrbit(focus,t,1-enter)
    shell.visible = enter>0 && breakUp<1
    shell.material.opacity = .76*enter*(1-breakUp)
    shell.rotation.set(.2*t,.32*t,p*3)
    if(shell.visible) {
      for(let i=0;i<base.length;i+=6) {
        const k=breakUp*(1.5+Math.sin(i))
        for(let j=0;j<6;j++) shards.array[i+j]=base[i+j]+k*base[i+j%3]
      }
      shards.needsUpdate=true
    }
    const task = stage(4), isolated = stage(5), audit = stage(7), graph = stage(8)
    const provider=stage(2), mode=stage(3), gate=stage(6)
    const {agent,test,task:selected,approved,decision}=document.body.dataset
    const failed=test==='1'
    if(!t)gateClock=0
    if(!failed)gateClock+=Math.min(.1,Math.max(0,t-lastTime))
    if(decision!==priorDecision){decisionTime=t;priorDecision=decision}
    const resolution=t?ease(t-decisionTime,0,1.8):1
    const result=decision?stage(9):0
    const merging=decision==='merge'
    fade(brand,Math.max(provider,task,result*(merging?resolution:0)))
    brand.rotation.y=Math.sin(t*.7)*.34
    fade(providers,provider)
    pulses.forEach((pulse,i)=>{
      const active=i===Number(agent)
      pulse.scale.setScalar(active?1.34+.08*Math.cos(t*3):1)
      pulse.material.color.setHex(active?0xb3eaff:i%2?purple:blue)
      pulse.position.z=active?.15:0
    })
    for (const [dot,x,y] of satellites){
      const r=(t*.55+Math.abs(x+y))%1
      dot.position.set(x*r,y*r,0)
    }
    fade(modes,mode)
    fade(boxLabels,isolated)
    fade(planLabels,task)
    fade(gates,gate)
    gates.children.slice(0,10).forEach((node,i)=>{
      node.material.color.setHex(failed ? 0xff345a : test==='2'?0x39e1bd:i<4?blue:purple)
    })
    fade(shield,stage(10))
    shield.rotation.y=.3*Math.sin(t*.65)
    points.material.color.setHex(0xbccfff).lerp(decision==='merge'?success:declined,result).lerp(failed?declined:success,test==="0"?0:gate)
    fade(network,task)
    network.rotation.z=approved==='true'?t*.24:t*.045
    network.children.slice(0,24).forEach((node,i)=>{
      const active=Math.floor(i/4)%3===Number(selected)
      node.material.opacity=task*(active||approved==='true'?1:.54)
    })
    network.rotation.x=.24*Math.cos(t*.48)
    fade(boxes,isolated+result*(1-resolution*.8))
    boxes.children.forEach((box,i)=>{
      box.position.set((i-1)*.62,(i===1 ? .53 : -.38)+.075*Math.sin(t+i),0)
      const seed=(i-1)*.62
      box.scale.setScalar(i===Number(selected)?1.13:1)
      if(result){
        const distance=merging?1-resolution:1+resolution*2
        box.position.set(seed*distance,((i===1?.48:-.35)*distance)+(compact?1.5:0),-.24)
        box.scale.setScalar(.75*(1-resolution))
      }
      box.rotation.set(.52,t*.24+i*.8,.06)
    })
    fade(review,audit)
    review.rotation.z=.24+.09*Math.sin(t*.41)
    sphere.scale.setScalar(.54)
    sphere.visible = core*(task+provider)>0
    shine.visible = enter>0 && (step<2.87 || task>0)
    sphere.material.opacity=(task+provider)*core
    shine.material.opacity=enter*(1-ease(step,2.1,2.87))+task
    sphere.rotation.y=t*.3
    flow = (flow + T.MathUtils.clamp(t-lastTime,0,.1)*.3*(1-rush)) % 10
    lastTime=t
    const gather = ease(p,.01,.25)
    const spread = ease(step,10,10.75)
    const free = ease(step,1.5,2.35)
    const worldHeight = height/(6-Math.min(4,travel))
    const pos = points.geometry.attributes.position, tail = rays.geometry.attributes.position
    const spin = t*.18, cs=Math.cos(spin), sn=Math.sin(spin)
    for (let i=0;i<count;i++) {
      const s=stars[i], [a,b,c]=s.shell
      const d = radius*(1.06+.23*s.speed)*(1-breakUp)
      const depth = .45 + s.z
      const range = (.36+s.speed*.07)*height*spread
      let x=mix(mix(s.x*w/h*depth+.08*Math.sin(t*.27+i),focus.position.x+(a*cs-b*sn)*d,gather),range*s.lane[0],spread)
      let y=mix(mix(s.y*depth+.08*Math.cos(t*.24+i),focus.position.y+(a*sn+b*cs)*d,gather),range*s.lane[1],spread)
      let z=mix(mix(6-depth,c*d,gather),camera.position.z-((s.z+20-18*rush-flow)%10+10)%10,spread)
      const ambient = free*(1-spread)
      x=mix(x,s.x*worldHeight*w/h*depth,ambient)
      y=mix(y,s.y*worldHeight*depth,ambient)
      z=mix(z,camera.position.z-depth,ambient)
      if(mode){
        const theta=t*.41+i
        x=mix(x,focus.position.x+scale*.79*Math.cos(theta),mode)
        y=mix(y,focus.position.y+scale*((1-i%3)*.65+.25*Math.sin(theta)),mode)
        z=mix(z,0,mode)
      }
      if(gate){
        const u=(s.speed+gateClock*.23)%1
        const r=scale*(1-.91*u)
        x=mix(x,focus.position.x+scale*2.35*(u-.5),gate)
        y=mix(y,focus.position.y+r*(a*Math.sin(gateClock*.18)+b*Math.cos(gateClock*.18)),gate)
        z=mix(z,r*c*.6,gate)
      }
      if(result){
        const angle=t*.15+i
        const r=(.33+.22*s.speed+.035*Math.sin(6*angle+t))*(merging?1-.55*resolution:1+.48*resolution)
        x=mix(x,width*r*Math.cos(angle),result)
        y=mix(y,height*r*Math.sin(angle),result)
        z=mix(z,0,result)
      }
      if(isolated){
        const box=boxes.children[i%3]
        x=mix(x,focus.position.x+scale*(box.position.x+.52*a),isolated)
        y=mix(y,focus.position.y+scale*(box.position.y+.52*b),isolated)
        z=mix(z,scale*.52*c,isolated)
      }
      if(audit){
        const u=(s.speed+t*.33)%1-.5
        const v=.15*Math.sin(u*8+t*2+i%5)+.035*b
        const angle=review.rotation.z
        x=mix(x,focus.position.x+scale*(u*Math.cos(angle)-v*Math.sin(angle)),audit)
        y=mix(y,focus.position.y+scale*(u*Math.sin(angle)+v*Math.cos(angle)),audit)
        z=mix(z,radius*.12*c,audit)
      }
      if(graph){
        const column=i%32
        const level=.32+.17*Math.sin(column*.95+t)+.43*column/32
        x=mix(x,width*((column+.5+s.x*.67)/32-.5),graph)
        y=mix(y,height*((s.y+.5)*level-.42),graph)
        z=mix(z,0,graph)
      }
      pos.setXYZ(i,x,y,z)
      tail.setXYZ(i*2,x,y,z)
      tail.setXYZ(i*2+1,x,y,z-.14-1.5*Math.sin(rush*Math.PI))
    }
    pos.needsUpdate=tail.needsUpdate=true
    rays.visible=spread>0
    rays.material.opacity=.36*spread*(1-.7*rush)
    points.material.size=mix(.032,.024,gather)
    points.material.opacity=mix(.68,1,gather)*(1-.72*free*(1-spread)+.55*audit+.35*isolated+.65*gate+.65*mode+.65*result)
    renderer.render(scene,camera)
  }
}
