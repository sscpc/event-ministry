/* Light Mode daytime sky (WebGL, no libraries) + moon/sun theme toggle. */
(function(){
var d=document,r=d.documentElement,T=window.EMTheme;if(!T)return;
var l=d.createElement('link');l.rel='stylesheet';l.href='/assets/css/day-sky.css';d.head.appendChild(l);
var b=d.createElement('button');b.type='button';b.className='sky-toggle';var nav=d.querySelector('.site-header .nav'),burger=nav&&nav.querySelector('.nav__toggle');
function place(){if(!nav){b.classList.add('sky-toggle--float');d.body.appendChild(b);}else if(burger&&getComputedStyle(burger).display!=='none')nav.insertBefore(b,burger);else nav.appendChild(b);}
l.onload=place;addEventListener('resize',place);place();
function label(){var x=T.get()==='light';b.setAttribute('role','switch');b.setAttribute('aria-checked',x);b.setAttribute('aria-label','Light mode');}
b.onclick=function(){if(d.startViewTransition&&!matchMedia('(prefers-reduced-motion: reduce)').matches)d.startViewTransition(function(){T.toggle()});else T.toggle();};
var sc;label();
var c=d.createElement('canvas');c.id='day-sky';c.setAttribute('aria-hidden','true');d.body.prepend(c);
sc=d.createElement('canvas');sc.id='day-sun';sc.setAttribute('aria-hidden','true');c.after(sc);
function loadSun(){if(asked)return;asked=1;import('/assets/js/sun-bundle.js').then(function(m){return m.mount(sc,'/assets/models/sun.glb')}).then(function(f){sun=f;r.classList.add('has-sun3d');sync();}).catch(function(e){console.warn('3D sun unavailable',e)});}
var still=matchMedia('(prefers-reduced-motion: reduce)'),gl,uR,uT,uD,sun,asked,raf=0,last=0;
var FS='precision mediump float;uniform vec2 r;uniform float t;uniform float d3;'+
'float h(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}'+
'float n(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h(i),h(i+vec2(1,0)),f.x),mix(h(i+vec2(0,1)),h(i+1.),f.x),f.y);}'+
'float fb(vec2 p){float s=0.,a=.5;for(int i=0;i<5;i++){s+=a*n(p);p=p*2.03+17.;a*=.5;}return s;}'+
'void main(){vec2 u=gl_FragCoord.xy/r;float as=r.x/r.y;vec2 p=vec2(u.x*as,u.y);vec2 s=vec2(as*.86,.82);'+
'vec3 col=mix(vec3(.93,.97,1.),vec3(.45,.69,.93),smoothstep(0.,1.,u.y));'+
'float q=distance(p,s);col+=vec3(1.,.86,.55)*(.55*exp(-q*7.));'+
'float disc=1.-smoothstep(.052,.058,q);disc*=1.-d3;col=mix(col,mix(vec3(1.,.99,.92),vec3(1.,.86,.45),smoothstep(0.,.056,q)),disc);'+
'for(int i=0;i<3;i++){float k=float(i);vec2 v=p*(3.4-k*.8)+vec2(t*(.006+.004*k)+k*7.3,k*3.1);v.y*=1.7;'+
'float m=fb(v),e=smoothstep(.56,.76,m);'+
'float lit=clamp((m-fb(v+normalize(s-p)*.22))*3.+.65,0.,1.);'+
'vec3 cc=mix(vec3(.72,.79,.89),vec3(1.,.99,.96),lit);'+
'col=mix(col,cc,e*(.6+.15*k)*smoothstep(.2,.6,u.y)*smoothstep(.07,.2,q));}'+
'gl_FragColor=vec4(col,1.);}';
function init(){
 gl=c.getContext('webgl',{antialias:false,alpha:false,powerPreference:'low-power'});if(!gl)return false;
 var p=gl.createProgram();
 [[35633,'attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}'],[35632,FS]].forEach(function(x){var s=gl.createShader(x[0]);gl.shaderSource(s,x[1]);gl.compileShader(s);gl.attachShader(p,s);});
 gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))return false;gl.useProgram(p);
 gl.bindBuffer(34962,gl.createBuffer());gl.bufferData(34962,new Float32Array([-1,-1,3,-1,-1,3]),35044);
 gl.enableVertexAttribArray(0);gl.vertexAttribPointer(0,2,5126,false,0,0);
 uR=gl.getUniformLocation(p,'r');uT=gl.getUniformLocation(p,'t');uD=gl.getUniformLocation(p,'d3');return true;
}
function draw(ms){
 var k=innerWidth<721?.5:.66,w=Math.round(innerWidth*k),h=Math.round(innerHeight*k);
 if(c.width!==w||c.height!==h){c.width=w;c.height=h;gl.viewport(0,0,w,h);}
 gl.uniform2f(uR,w,h);gl.uniform1f(uT,ms/1000);gl.uniform1f(uD,sun?1:0);gl.drawArrays(4,0,3);if(sun)sun(still.matches?0:ms);
}
function loop(ms){raf=requestAnimationFrame(loop);if(ms-last>32){last=ms;draw(ms);}}
var ok=null;
function sync(){
 label();cancelAnimationFrame(raf);
 if(T.get()!=='light'||d.hidden)return;
 if(ok===null)ok=init();
 if(!ok||gl.isContextLost())return;
 r.classList.add('has-day-sky');loadSun();draw(performance.now());
 if(!still.matches)raf=requestAnimationFrame(loop);
}
c.addEventListener('webglcontextlost',function(){cancelAnimationFrame(raf);r.classList.remove('has-day-sky');});
d.addEventListener('em:themechange',sync);d.addEventListener('visibilitychange',sync);
addEventListener('resize',sync);still.addEventListener('change',sync);sync();
})();
