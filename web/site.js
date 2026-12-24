'use strict';
const $=s=>document.querySelector(s);
const reduced=matchMedia('(prefers-reduced-motion: reduce)');
const screenImage=$('#screen');
let change=0;
for(const tab of document.querySelectorAll('[data-page]')){
  tab.addEventListener('click',async()=>{
    const next=new Image(), id=++change;
    next.src='assets/'+tab.dataset.page+'.png';
    try{await next.decode()}catch{return}
    if(id!==change)return;
    for(const btn of document.querySelectorAll('[data-page]'))btn.setAttribute('aria-pressed',btn===tab);
    screenImage.src=next.src;
    screenImage.alt=tab.textContent+'预览';
    if(!reduced.matches)screenImage.animate([{opacity:.2,transform:'translateY(10px) scale(.98)'},{opacity:1,transform:'none'}],{duration:390,easing:'cubic-bezier(.17,.8,.32,1)'});
  });
}
const observer=new IntersectionObserver(items=>items.forEach(item=>{
  if(item.isIntersecting){item.target.classList.add('visible');observer.unobserve(item.target)}
}),{threshold:.12});
document.querySelectorAll('.reveal').forEach(el=>observer.observe(el));
async function boot(){
  const response=await fetch('web/rover.wasm');
  if(!response.ok)throw Error('Model unavailable');
  const {instance}=await WebAssembly.instantiate(await response.arrayBuffer(),{});
  const {memory,render}=instance.exports;
  const canvas=$('#robot'),ctx=canvas.getContext('2d',{alpha:true});
  const rotate=$('#rotate'),explode=$('#explode'),demo=$('#demo');
  let yaw=-.79,pitch=.32,spread=0,desired=0,spin=false,phase=0,playing=false,drag=null;
  let raf=0,last=0,visible=true,dirty=true,high=false;
  const ease=x=>{x=Math.max(0,Math.min(1,x));return x*x*(3-2*x)};
  function paint(moving){
    const size=Math.min(moving?480:1200,Math.ceil(canvas.clientWidth*(moving?1:Math.max(devicePixelRatio,1.55))));
    if(!size)return;
    if(canvas.width!==size)canvas.width=canvas.height=size;
    const t=Math.min(phase,8-phase);
    const arm=.425+.575*ease(t/1.5)-.675*ease((t-2.2)/1.55);
    const ptr=render(size,yaw,pitch,arm,spread,playing?ease((t-1.5)/.7):-1);
    if(!ptr)throw Error('Cannot render');
    ctx.putImageData(new ImageData(new Uint8ClampedArray(memory.buffer,ptr,size*size*4),size,size),0,0);
    $('#angle').textContent=String((Math.round(yaw*180/Math.PI)+360000)%360).padStart(3,'0')+'°';
    high=!moving;
  }
  function schedule(){if(!raf&&visible&&!document.hidden)raf=requestAnimationFrame(tick)}
  function tick(now){
    raf=0;
    if(!visible||document.hidden)return;
    const dt=last?Math.min(.08,(now-last)/1000):.016;
    last=now;
    if(spin&&!drag)yaw+=dt*.55;
    if(playing){
      phase+=dt;
      if(phase>=8){playing=false;phase=0;demo.setAttribute('aria-pressed','false');dirty=true}
    }
    if(spread!==desired){
      const delta=desired-spread;
      spread+=delta*(1-Math.exp(-8*dt));
      if(Math.abs(delta)<.006||reduced.matches)spread=desired;
      dirty=true;
    }
    const running=spin||playing||spread!==desired;
    if(dirty||running||!high)paint(running||!!drag);
    dirty=false;
    if(running)schedule();
  }
  function update(){dirty=true;schedule()}
  function toggleSpin(value){
    spin=value;
    rotate.setAttribute('aria-pressed',spin);
    update();
  }
  rotate.onclick=()=>toggleSpin(!spin);
  explode.onclick=()=>{
    desired=desired?0:1;
    phase=0;playing=false;
    demo.setAttribute('aria-pressed','false');
    explode.setAttribute('aria-pressed',!!desired);
    update();
  };
  demo.onclick=()=>{
    desired=spread=0;
    phase=0;playing=!playing;
    explode.setAttribute('aria-pressed','false');
    demo.setAttribute('aria-pressed',playing);
    update();
  };
  canvas.onpointerdown=e=>{
    if(e.button!==0)return;
    toggleSpin(false);
    drag={x:e.clientX,y:e.clientY,yaw,pitch};
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove=e=>{
    if(!drag)return;
    yaw=drag.yaw-(e.clientX-drag.x)*.012;
    pitch=Math.max(-.6,Math.min(1.2,drag.pitch+(e.clientY-drag.y)*.007));
    update();
  };
  canvas.onlostpointercapture=()=>{drag=null;update()};
  canvas.onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight','Home'].includes(e.key))return;
    e.preventDefault();toggleSpin(false);
    if(e.key==='Home'){yaw=-.79;pitch=.32}else yaw+=(e.key==='ArrowLeft'?1:-1)*Math.PI/12;
    update();
  };
  canvas.hidden=false;
  paint(false);
  $('#poster').hidden=true;
  $('.tools').hidden=false;
  $('#hint').textContent='拖动旋转  ·  虚拟演示，不连接实车';
  new ResizeObserver(update).observe(canvas);
  new IntersectionObserver(entries=>{
    visible=entries[0].isIntersecting;
    if(visible){last=0;schedule()}
  }).observe(canvas);
  document.addEventListener('visibilitychange',()=>{last=0;schedule()});
}
boot().catch(()=>{
  $('#robot').hidden=true;
  $('#poster').hidden=false;
  $('.tools').hidden=true;
  $('#hint').textContent='AKA-00  /  静态模型预览';
});
