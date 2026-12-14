/* ==========================================================================
   EVENT MINISTRY — SPACE SCENE  (assets/js/scene.js)
   One fixed, full-viewport WebGL canvas behind the whole page:
     · a deep-space star sky (3 parallax layers, twinkle, faint emerald nebula haze)
     · the Earth. PRIMARY: the real NASA 3D model, rendered by assets/js/earth3d.js
       (Three.js, canvas #earth, layered above this one). This file keeps owning the
       scroll choreography and passes the pose to that module every frame, so the
       3D Earth rises as a horizon in the hero, then travels and spins through every
       section exactly as the old planet did.
       FALLBACK: if the 3D Earth cannot load, the built-in procedural planet below
       (blue oceans, continents, clouds, atmosphere) is drawn instead.
     · smaller planets at their own depths: Saturn (rings), Jupiter (bands),
       Mars, and a cratered moon
   UI palette: Obsidian Black #080A09, Emerald #047A4A, White, Vibrant Emerald
   #12A66A. Planets and stars keep natural colours (Earth is never recoloured).
   Optional map for the FALLBACK planet only: assets/textures/earth-color-2k.jpg.

   Fallbacks: no WebGL / lost context → 2D starfield + CSS horizon.
   prefers-reduced-motion → no twinkle, no idle spin, no intro; the planet
   still follows the scroll position (that motion is user-driven).
   ========================================================================== */
(() => {
  'use strict';

  const root   = document.documentElement;
  const canvas = document.getElementById('scene');
  if (!canvas) return;

  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
  const fail = () => { root.classList.remove('scene-ok'); root.classList.add('scene-failed'); };

  const gl = canvas.getContext('webgl', { alpha: false, antialias: false, powerPreference: 'high-performance' });
  if (!gl) { fail(); return; }

  /* ---------- Shaders ------------------------------------------------- */
  const VERT = 'attribute vec2 p;void main(){gl_Position=vec4(p,0.,1.);}';

  const FRAG = `
precision highp float;
uniform vec2  uRes;
uniform float uTime, uScroll, uIntro, uDpr, uQ;
uniform vec3  uP;            /* main planet: centre x, centre y (GL px), radius px */
uniform vec4  uM;            /* rot, tilt, detail, sea level */
uniform vec3  uL;            /* key light direction */
uniform vec4  uS[4];         /* secondary: cx, cy, R, type */
uniform vec4  uS2[4];        /* rot, ring tilt, ring rot, seed */
uniform vec2  uPtr;
uniform sampler2D uTex;
uniform sampler2D uEarth;
uniform float uHasEarth;
uniform float uMainOn;       /* 1 = draw the built-in planet (fallback), 0 = real 3D Earth is showing */

const vec3 EM = vec3(0.106, 0.490, 0.769);  /* natural atmosphere blue (fallback planet) */
const vec3 VB = vec3(0.220, 0.651, 0.910);  /* natural atmosphere blue, light            */
const vec3 AC = vec3(0.016, 0.478, 0.290);  /* #047A4A emerald: nebula haze accent       */
const vec3 OB = vec3(0.031, 0.039, 0.035);  /* #080A09 obsidian black                    */
const float PI = 3.14159265;

mat3 rotX(float a){float c=cos(a),s=sin(a);return mat3(1.,0.,0., 0.,c,s, 0.,-s,c);}
mat3 rotY(float a){float c=cos(a),s=sin(a);return mat3(c,0.,-s, 0.,1.,0., s,0.,c);}
mat3 rotZ(float a){float c=cos(a),s=sin(a);return mat3(c,s,0., -s,c,0., 0.,0.,1.);}

float hash21(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float hash(vec3 p){p=fract(p*0.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float vnoise(vec3 x){
  vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);
  return mix(mix(mix(hash(i),hash(i+vec3(1,0,0)),f.x),mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),f.x),f.y),
             mix(mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),f.x),mix(hash(i+vec3(0,1,1)),hash(i+vec3(1,1,1)),f.x),f.y),f.z);
}
float fbm(vec3 p){
  float a=.5,s=0.;
  for(int i=0;i<3;i++){s+=a*vnoise(p);p=p*2.03+7.1;a*=.5;}
  if(uQ>.5){s+=a*vnoise(p);}
  return s;
}
float heightAt(vec3 q){
  float lon=atan(q.z,q.x)/(2.*PI)+.5;
  float lat=asin(clamp(q.y,-1.,1.))/PI+.5;
  return texture2D(uTex,vec2(lon,lat)).r;
}

/* ---------- sky ---------- */
float stars(vec2 p,float cell,float seed,float size,float dens,out float tintK){
  vec2 g=floor(p/cell),f=fract(p/cell);
  float h=hash21(g+seed);
  tintK=0.;
  if(h>dens) return 0.;
  vec2 sp=vec2(hash21(g*1.7+seed+3.1),hash21(g*2.3+seed+7.7))*.8+.1;
  float d=length((f-sp)*cell);
  float b=hash21(g+seed+11.)*.75+.25;
  float tw=.72+.28*sin(uTime*(.8+b*2.6)+h*60.);
  tintK=step(.93,hash21(g+seed+5.));
  return exp(-d*d/(size*size))*b*tw;
}
vec3 sky(vec2 frag){
  vec3 col=OB;
  vec2 pr=uPtr*vec2(7.,5.)*uDpr;
  /* faint emerald nebula haze, slowly drifting with scroll */
  vec2 q=frag/uRes.y*1.5+vec2(0.,uScroll*.00022*uDpr);
  float n=fbm(vec3(q*1.7+3.,.5));
  float band=exp(-pow((dot(frag/uRes-.5,normalize(vec2(.75,.66)))+.04)*2.6,2.));
  col+=AC*smoothstep(.42,.85,n)*(.06+.09*band);
  /* three star layers */
  float tk;
  float s1=stars(frag-vec2(pr.x,-uScroll*.07*uDpr+pr.y)*.5,92.*uDpr,1.,1.15*uDpr,.34,tk);
  vec3 c1=mix(vec3(1.),vec3(.7,.85,1.),tk)*s1;
  float s2=stars(frag-vec2(pr.x,-uScroll*.15*uDpr+pr.y)*1.,58.*uDpr,9.,.95*uDpr,.30,tk);
  vec3 c2=mix(vec3(1.),vec3(.7,.85,1.),tk)*s2*.9;
  float s3=stars(frag-vec2(pr.x,-uScroll*.28*uDpr+pr.y)*1.8,31.*uDpr,23.,.8*uDpr,.22*(.45+.9*band),tk);
  vec3 c3=vec3(1.)*s3*.75;
  col+=c1*.9+c2*.8+c3;
  return col;
}

/* ---------- secondary planets ---------- */
void secondary(vec2 frag,vec4 S,vec4 S2,vec3 L,inout vec3 col){
  vec2 d=(frag-S.xy)/S.z;
  float dist=length(d);
  float type=S.w;
  float lim=(type<.5)?2.5:2.2;
  if(dist>lim) return;
  float dpx=(dist-1.)*S.z;

  /* soft atmosphere glow, lit side stronger */
  vec2 dn=d/max(dist,1e-3);
  float lf=clamp(dot(dn,normalize(L.xy+1e-4))*.5+.5,0.,1.);
  float glow=exp(-max(dpx,0.)/max(S.z*.22,7.))*(.10+.30*lf*lf)*(dist>1.?1.:0.);
  col+=((S.w<.5)?vec3(.8,.7,.5):((S.w<1.5)?vec3(.55,.62,.75):vec3(.85,.4,.25)))*glow*.55;

  float cov=clamp(-dpx/1.4+.5,0.,1.);
  vec3 pc=col;
  if(dist<1.05){
    float z=sqrt(max(1.-dot(d,d),0.));
    vec3 n=vec3(d,z);
    vec3 q=rotY(-S2.x)*rotZ(-.25)*n;
    float ndl=dot(n,L);
    float day=smoothstep(-.06,.6,ndl);
    vec3 surf;
    float hasRing=step(.05,S2.y);
    if(type<.5){                     /* gas giant: Saturn (ringed) or Jupiter (banded) */
      float w=vnoise(q*3.+S2.w)*(2.2+hasRing*-1.2);
      float band=sin(q.y*(hasRing>.5?10.:17.)+w)*.5+.5;
      float fine=sin(q.y*52.+w*2.)*.5+.5;
      vec3 jA=vec3(.80,.66,.50), jB=vec3(.47,.31,.20), jC=vec3(.93,.88,.80);
      vec3 sA=vec3(.88,.78,.58), sB=vec3(.70,.58,.40);
      surf=hasRing>.5?mix(sB,sA,band):mix(mix(jB,jA,band),jC,smoothstep(.62,.9,sin(q.y*9.+w*.6)*.5+.5)*.7);
      float spot=smoothstep(.20,.0,length(vec2(q.x-.35,(q.y+.38)*2.2)))*(1.-hasRing);
      surf=mix(surf,vec3(.62,.30,.18),spot*.8);
      surf*=.9+.15*fine;
    } else if(type<1.5){             /* grey cratered moon */
      float n1=fbm(q*5.+S2.w);
      float n2=vnoise(q*22.+S2.w);
      float crater=smoothstep(.0,.22,abs(n1-.5));
      surf=mix(vec3(.38,.38,.40),vec3(.80,.80,.78),n1)*(.62+.38*crater)*(.85+.3*n2);
    } else {                         /* Mars: rust surface, dark maria, pale caps */
      float n1=fbm(q*3.+vec3(0.,0.,S2.w));
      float n2=vnoise(q*14.+S2.w);
      surf=mix(vec3(.30,.11,.06),vec3(.72,.34,.18),smoothstep(.35,.75,n1))*(.85+.3*n2);
      surf=mix(surf,vec3(.14,.07,.05),smoothstep(.62,.8,fbm(q*5.+4.))*.7);
      surf=mix(surf,vec3(.92,.90,.88),smoothstep(.86,.95,abs(q.y)));
    }
    vec3 sh=surf*(.05+1.15*day);
    float fres=pow(1.-z,3.);
    float sc=smoothstep(-.3,.7,ndl);
    vec3 rimC=(type<.5)?vec3(.8,.7,.5):((type<1.5)?vec3(.6,.62,.68):vec3(.9,.45,.25));
    sh+=rimC*fres*fres*(.10+.5*sc);
    pc=mix(col,sh,cov);
  }
  col=pc;

  /* rings (banded giant only): orthographic ellipse, nearer half drawn over the disc */
  if(type<.5){
    float cr=cos(S2.z),sr=sin(S2.z);
    float u=d.x*cr+d.y*sr;
    float v0=-d.x*sr+d.y*cr;
    float v=v0/max(S2.y,.05);
    float rr=length(vec2(u,v));
    float a=smoothstep(1.36,1.40,rr)*(1.-smoothstep(2.18,2.24,rr));
    a*=1.-.85*smoothstep(1.80,1.83,rr)*(1.-smoothstep(1.90,1.93,rr));
    a*=.5+.5*smoothstep(.1,.9,sin(rr*34.)*.5+.5);
    float vis=(dist>1.||v0<0.)?1.:0.;
    vec3 rc=mix(vec3(.62,.54,.42),vec3(.93,.88,.76),.4+.35*sin(rr*19.));
    float rl=.55+.45*lf;
    col=mix(col,rc*rl,a*.72*vis);
  }
}

/* ---------- main planet ---------- */
vec4 mainPlanet(vec2 frag){
  float R=uP.z;
  vec2 uv=(frag-uP.xy)/R;
  vec3 ro=vec3(0.,0.,6.);
  vec3 rd=normalize(vec3(uv*.169,-1.));
  vec3 L=normalize(uL);
  mat3 Minv=rotY(-uM.x)*rotZ(-.30)*rotX(-uM.y-.12);
  vec3 Lloc=Minv*L;

  float bq=dot(ro,rd);
  float b=length(ro-rd*bq);
  float hq=bq*bq-(dot(ro,ro)-1.);
  float tP=1e9;
  if(hq>0.) tP=-bq-sqrt(hq);

  float dpx=max(b-1.,0.)*R;
  if(dpx>900.) return vec4(0.);

  vec2 dir2=normalize(uv+1e-5);
  float lf=clamp(dot(dir2,normalize(L.xy+1e-4))*.5+.5,0.,1.);
  float lit=.22+.78*lf*lf;
  float halo=exp(-dpx/14.)*.62+exp(-dpx/64.)*.26+exp(-dpx/280.)*.05;
  vec3 haloCol=mix(EM,VB,exp(-dpx/55.))*halo*lit;
  haloCol+=vec3(.6,.82,1.)*exp(-dpx/3.)*.38*lit;

  float cov=clamp((1.-b)*R/1.6+.5,0.,1.);
  vec3 body=vec3(0.);
  if(b<1.+2./R){
    float tt=(tP<1e8)?tP:(-bq);
    vec3 p=ro+rd*tt;
    vec3 n=normalize(p);
    vec3 q=Minv*n;

    float ndl=dot(n,L);
    float day=smoothstep(-.08,.5,ndl);
    float h=heightAt(q);
    float det=uM.z;
    h+=((vnoise(q*40.)-.5)*.025)*det;
    float land,pole,elev;
    vec3 landCol,oceanCol;
    float lat=abs(q.y);
    if(uHasEarth>.5){
      vec2 euv=vec2(atan(q.z,q.x)/(2.*PI)+.5,asin(clamp(q.y,-1.,1.))/PI+.5);
      vec3 ec=texture2D(uEarth,euv).rgb;
      land=smoothstep(-.02,.10,(ec.r+ec.g*.8)-ec.b*1.25);
      pole=smoothstep(.84,.97,lat);
      landCol=ec*1.05; oceanCol=ec*.95; elev=.5;
    } else {
      land=smoothstep(uM.w-.03,uM.w+.03,h);
      float shallow=smoothstep(uM.w-.09,uM.w,h)*(1.-land);
      elev=smoothstep(uM.w,uM.w+.42,h);
      float moist=fbm(q*4.+3.7);
      float arid=smoothstep(.12,.30,lat)*(1.-smoothstep(.34,.52,lat))*smoothstep(.35,.7,1.-moist);
      vec3 forest=vec3(.045,.16,.07), grass=vec3(.17,.26,.10), dry=vec3(.60,.46,.27), rock=vec3(.30,.26,.22);
      landCol=mix(mix(forest,grass,smoothstep(.2,.6,1.-moist)),dry,arid);
      landCol=mix(landCol,rock,smoothstep(.45,.95,elev)*.7);
      landCol*=.9+.2*vnoise(q*60.)*det+.1*(1.-det);
      pole=smoothstep(.80,.95,lat+(vnoise(q*7.)-.5)*.22);
      oceanCol=mix(vec3(.004,.030,.105),vec3(.02,.20,.38),pow(shallow,.7));
      oceanCol=mix(oceanCol,vec3(.002,.016,.062),smoothstep(.22,.0,h));
    }
    landCol=mix(landCol,vec3(.88,.94,1.),pole*.9);
    oceanCol=mix(oceanCol,vec3(.85,.92,1.),pole*.8);

    vec3 H=normalize(L-rd);
    float glint=(1.-land)*(1.-pole);
    float spec=pow(max(dot(n,H),0.),160.)*glint;
    float spec2=pow(max(dot(n,H),0.),18.)*glint*.06;
    oceanCol+=vec3(.9,.95,1.)*spec*.7+VB*spec2;
    vec3 surf=mix(oceanCol,landCol,land);

    /* drifting cloud layer (independent of the surface) */
    vec3 qc=rotY(-uTime*.006)*q;
    float cl=fbm(qc*2.2+vec3(1.7,.3,2.4));
    float cl2=fbm(qc*7.5+vec3(5.2,1.1,.7));
    float cloud=smoothstep(.54,.82,cl*.8+cl2*.26);
    cloud*=1.-.3*pole;
    vec3 cloudCol=vec3(.95,.97,1.);

    float diff=.05+.97*day;
    vec3 shaded=surf*diff;
    shaded=mix(shaded,cloudCol*(.05+.95*day)*.92,cloud*.62);

    /* city lights on the night side (warm, clustered on land) */
    float cluster=smoothstep(.50,.74,fbm(q*5.+9.));
    float spark=smoothstep(.76,.92,vnoise(q*70.))+smoothstep(.84,.97,vnoise(q*150.))*.8;
    float lights=cluster*spark*land*(1.-pole)*(1.-day)*(1.-cloud*.8);
    shaded+=vec3(1.,.74,.36)*lights*1.25;

    /* atmosphere: Rayleigh-blue limb, brighter toward the sun */
    float fres=pow(1.-max(dot(n,-rd),0.),3.);
    float scatter=smoothstep(-.35,.7,ndl);
    shaded+=mix(EM,VB,fres)*fres*(.25+1.0*scatter);
    shaded+=vec3(.55,.80,1.)*pow(fres,8.)*.75*scatter;
    shaded+=EM*exp(-pow((ndl-.02)*5.5,2.))*.12*(1.-land*.4);
    body=shaded;
  }

  vec3 col=mix(haloCol,body,cov);
  float a=mix(clamp(max(haloCol.r,max(haloCol.g,haloCol.b))*1.6,0.,1.),1.,cov);
  return vec4(col,a);
}

void main(){
  vec2 frag=gl_FragCoord.xy;
  vec3 L=normalize(uL);
  vec3 col=sky(frag);

  for(int i=0;i<4;i++){
    if(uS[i].z>1.) secondary(frag,uS[i],uS2[i],L,col);
  }

  vec4 m=(uMainOn>.5)?mainPlanet(frag):vec4(0.);
  col=col*(1.-m.a)+min(m.rgb,vec3(m.a))+max(m.rgb-vec3(m.a),0.);

  col=col/(1.+col*.18);
  col+=(fract(sin(dot(frag,vec2(12.9898,78.233)))*43758.5453)-.5)/255.;
  gl_FragColor=vec4(max(col,0.),1.);
}`;

  const compile = (type, src) => {
    const s = gl.createShader(type);
    gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) { console.warn('[scene]', gl.getShaderInfoLog(s)); return null; }
    return s;
  };
  const vs = compile(gl.VERTEX_SHADER, VERT), fs = compile(gl.FRAGMENT_SHADER, FRAG);
  if (!vs || !fs) { fail(); return; }
  const prog = gl.createProgram();
  gl.attachShader(prog, vs); gl.attachShader(prog, fs); gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { console.warn('[scene]', gl.getProgramInfoLog(prog)); fail(); return; }
  gl.useProgram(prog);

  const buf = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const loc = gl.getAttribLocation(prog, 'p');
  gl.enableVertexAttribArray(loc);
  gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

  const U = {};
  ['uRes', 'uTime', 'uScroll', 'uIntro', 'uDpr', 'uQ', 'uP', 'uM', 'uL', 'uS', 'uS2', 'uPtr', 'uTex', 'uEarth', 'uHasEarth', 'uMainOn']
    .forEach((n) => { U[n] = gl.getUniformLocation(prog, n); });

  /* ---------- Scroll choreography ------------------------------------- */
  /* Keys are fractions: x of width, y/r of height (y measured from top).
     rot = planet spin, lx = light from left(-)/right(+): the lit side always
     faces the page so the planet never turns its dark side to the content. */
  const SECTIONS = ['home', 'home-intro', 'home-events', 'home-steps', 'home-cta', 'about', 'vision', 'events', 'services', 'how-it-works', 'organizers', 'partners', 'featured', 'contact'];
  /* The travelling planet keeps ONE size on every page position (see GLOBE_R below); keys only choose where it sits.
     Wide horizons are now static images at the top of the home page and in every footer (assets/img/earth-*.webp). */
  const KEYS_WIDE = [
    null,                                                            /* home: hero pose (computed) */
    { x: .985, y: .50,  rot: .6,  lx: -.62 },                        /* home-intro */
    { x: .02,  y: .58,  rot: .9,  lx:  .62 },                        /* home-events */
    { x: .985, y: .70,  rot: 1.1, lx: -.62 },                        /* home-steps */
    { x: .02,  y: .50,  rot: 1.3, lx:  .62 },                        /* home-cta */
    { x: .985, y: .52,  rot: 1.5, lx: -.62 },                        /* about */
    { x: .02,  y: .56,  rot: 2.3, lx:  .62 },                        /* vision */
    { x: .985, y: .36,  rot: 3.1, lx: -.62 },                        /* events */
    { x: .015, y: .62,  rot: 3.9, lx:  .62 },                        /* services */
    { x: .975, y: .72,  rot: 4.7, lx: -.62 },                        /* how-it-works */
    { x: .02,  y: .40,  rot: 5.4, lx:  .62 },                        /* organizers */
    { x: .985, y: .60,  rot: 6.1, lx: -.62 },                        /* partners */
    { x: .02,  y: .50,  rot: 6.8, lx:  .62 },                        /* featured */
    { x: .985, y: .46,  rot: 7.5, lx: -.62 }                         /* contact */
  ];
  /* Mobile: the large planet is noticeably smaller than before (about 60 % of the old radius) */
  const KEYS_NARROW = [
    null,
    { x: 1.04, y: .52,  rot: .6,  lx: -.62 },
    { x: -.04, y: .60,  rot: .9,  lx:  .62 },
    { x: 1.04, y: .70,  rot: 1.1, lx: -.62 },
    { x: -.04, y: .52,  rot: 1.3, lx:  .62 },
    { x: 1.04, y: .56,  rot: 1.5, lx: -.62 },
    { x: -.04, y: .60,  rot: 2.3, lx:  .62 },
    { x: 1.04, y: .42,  rot: 3.1, lx: -.62 },
    { x: -.04, y: .66,  rot: 3.9, lx:  .62 },
    { x: 1.04, y: .76,  rot: 4.7, lx: -.62 },
    { x: -.04, y: .44,  rot: 5.4, lx:  .62 },
    { x: 1.04, y: .64,  rot: 6.1, lx: -.62 },
    { x: -.04, y: .52,  rot: 6.8, lx:  .62 },
    { x: 1.04, y: .48,  rot: 7.5, lx: -.62 }
  ];

  /* Smaller planets: placed relative to a section, drifting at their own pace (f). */
  const PLANETS = [
    { sec: 'home',         x: .84, sy: .25, r: .070, f: .55, type: 0, rot: .6,  ring: .30, rr: -.38, seed: 3.1, n: { x: .80, sy: .13 } },
    { sec: 'home',         x: .12, sy: .22, r: .022, f: .35, type: 1, rot: 1.4,  ring: 0,   rr: 0,    seed: 8.2, n: { x: .10, sy: .15 } },
    { sec: 'about',        x: .10, sy: .24, r: .040, f: .60, type: 1, rot: 2.0,  ring: 0,   rr: 0,    seed: 1.7 },
    { sec: 'vision',       x: .90, sy: .30, r: .075, f: .62, type: 2, rot: 3.3,  ring: 0,   rr: 0,    seed: 5.5 },
    { sec: 'events',       x: .08, sy: .66, r: .060, f: .66, type: 0, rot: 4.1,  ring: .34, rr: .45,  seed: 9.4 },
    { sec: 'services',     x: .91, sy: .26, r: .045, f: .70, type: 1, rot: 5.0,  ring: 0,   rr: 0,    seed: 2.6 },
    { sec: 'how-it-works', x: .10, sy: .58, r: .075, f: .60, type: 2, rot: .9,   ring: 0,   rr: 0,    seed: 7.3 },
    { sec: 'organizers',   x: .90, sy: .70, r: .055, f: .64, type: 0, rot: 2.2,  ring: .30, rr: -.3,  seed: 6.1 },
    { sec: 'partners',     x: .09, sy: .30, r: .040, f: .68, type: 1, rot: 3.6,  ring: 0,   rr: 0,    seed: 4.2 },
    { sec: 'contact',      x: .86, sy: .24, r: .045, f: .55, type: 0, rot: 2.8,  ring: .28, rr: -.2,  seed: 4.8 }
  ];
  const NARROW = 900;
  const L_BASE = [-.18, .68, .70];          /* hero: key light from above, slightly left */

  const st = {
    W: 0, H: 0, dpr: 1, dprCap: null, minDpr: .7,
    anchors: [], planetAnchor: {},
    scroll: 0, sNow: 0, sCine: 0, vel: 0, ptrX: 0, ptrY: 0, ptrNX: 0, ptrNY: 0,
    t0: performance.now(), time: 0, last: 0, intro: reduce.matches ? 1 : 0,
    frames: 0, slow: 0, ready: false, running: false, lastScrollT: 0
  };
  const sm = (t) => t * t * (3 - 2 * t);
  const lerp = (a, b, t) => a + (b - a) * t;
  const AUTO = .035;

  const measure = () => {
    const H = st.H;
    /* Tabbed pages: only the sections of the open tab take part in the planet's journey. Hidden sections are skipped
       entirely, so the planet glides between the visible ones and never spins through the skipped poses in a few pixels. */
    const vis = SECTIONS.map((id) => { const el = document.getElementById(id); return !!(el && el.getClientRects().length); });
    let idx = vis.map((v, i) => (v ? i : -1)).filter((i) => i >= 0);
    if (!idx.length) idx = SECTIONS.map((_, i) => i);
    st.idx = idx;
    st.anchors = SECTIONS.map((id) => ({ id, y: 1e7 }));
    let prev = -1e9;
    idx.forEach((i, n) => {
      const el = document.getElementById(SECTIONS[i]);
      let y = 0;
      if (el && n > 0) { const r = el.getBoundingClientRect(); y = Math.max(0, r.top + scrollY + r.height / 2 - H / 2); }
      y = n === 0 ? 0 : Math.max(y, prev + 60);
      st.anchors[i].y = y; prev = y;
    });
    st.planetAnchor = {};
    st.anchors.forEach((a, i) => { st.planetAnchor[a.id] = vis[i] || !vis.some(Boolean) ? a.y : 1e7; });   /* planets of hidden tabs stay off-screen */
  };

  /* Hero: the REAL 3D Earth rises as a big dome from the bottom edge (like a planet seen from orbit), centred under the headline.
     HERO_R is its radius; set it equal to GLOBE_R below if you want the globe to be exactly one size from the first pixel. */
  const HERO_R = .78;
  const heroPose = () => {
    const { W, H } = st;
    const narrow = W <= NARROW;
    const sCap = (narrow ? .15 : .36) * H;                    /* how much of the globe shows above the bottom edge */
    const R = narrow ? Math.max(.50 * W, (W * W / 4 + sCap * sCap) / (2 * sCap) * .62) : HERO_R * H;
    return { x: .5, y: (H - sCap + R) / H, r: R / H, rot: .6, lx: 0, raw: true };
  };

  /* After the hero, the travelling globe keeps ONE size on every section (fraction of the viewport height) and only
     glides left / right and spins, as in the reference video. It never grows or shrinks while you scroll through the page. */
  const GLOBE_R = .46, GLOBE_R_NARROW = .21;
  const scaleKey = (k) => k.raw ? k : ({ ...k, r: st.W <= NARROW ? GLOBE_R_NARROW : GLOBE_R });
  /* quintic ease: gentler start and stop than smoothstep, which is what makes a camera move read as "cinematic" */
  const ease5 = (t) => t * t * t * (t * (t * 6 - 15) + 10);

  const poseAt = (scrollY_) => {
    const all = (st.W <= NARROW ? KEYS_NARROW : KEYS_WIDE).slice();
    all[0] = heroPose();
    const idx = st.idx && st.idx.length ? st.idx : all.map((_, i) => i);
    const keys = idx.map((i) => scaleKey(all[i])), A = idx.map((i) => st.anchors[i]);
    if (keys.length === 1) return keys[0];
    let i = 0;
    while (i < A.length - 1 && scrollY_ >= A[i + 1].y) i++;
    if (i >= A.length - 1) return keys[keys.length - 1];
    const t = ease5(Math.min(1, Math.max(0, (scrollY_ - A[i].y) / Math.max(1, A[i + 1].y - A[i].y))));
    const a = keys[i], b = keys[i + 1];
    return { x: lerp(a.x, b.x, t), y: lerp(a.y, b.y, t), r: lerp(a.r, b.r, t), rot: lerp(a.rot, b.rot, t), lx: lerp(a.lx, b.lx, t) };
  };

  /* ---------- Sizing -------------------------------------------------- */
  const resize = (force) => {
    const w = innerWidth, h = innerHeight;
    const narrow = w <= NARROW;
    if (!force && Math.abs(w - st.W) < 2 && Math.abs(h - st.H) < 120) return;   /* ignore mobile URL-bar jitter */
    st.W = w; st.H = h;
    const cap = narrow ? 1.6 : 1.5;
    st.dpr = Math.max(st.minDpr, Math.min(devicePixelRatio || 1, cap, st.dprCap || cap));
    const cw = Math.round(w * st.dpr), ch = Math.round(h * st.dpr);
    if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
    gl.viewport(0, 0, cw, ch);
    measure();
  };

  /* ---------- Earth in front of every highlighted word ------------------ */
  /* One reusable system. It finds, by computed style, every piece of specially styled text on the page (gradient-filled text,
     text with a transparent fill, outlined / stroked text, and the .hl outline words) and, every frame, cuts the part of each
     word that lies inside the Earth's on-screen silhouette out of that word with a CSS mask. The planet therefore reads as a
     solid object passing in front of the lettering, while ordinary solid-colour text (white copy, buttons, chips...) is never
     touched. Nothing is hard-coded: no selectors, letters, coordinates or word lists. The text itself is never edited; once
     the globe has moved on the mask is removed completely and the original word is back, untouched.
       opt out of one element:  data-earth-ignore         force one element in:  data-earth-behind
       debugging / reuse:       window.EMOcclude.{refresh(), update(disc|null), list()}                                      */
  const Occlude = (() => {
    const PAD = 32;                                          /* room for the glow / drop-shadow around the letters (px) */
    const EDGE = 1.5;                                        /* px: text is fully hidden at the silhouette and back to full strength 1.5px outside it */
    const MASK_PROPS = ['image', 'size', 'position', 'repeat', 'clip'];
    const EFFECT_ON = false;                                 /* false: highlighted words are never cut by the globe (set true to bring the effect back on wide screens) */
    const narrowMQ = window.matchMedia ? window.matchMedia('(max-width: 900px)') : null;   /* phones/tablets: the globe sits behind the copy, so headings must stay whole */
    const canMask = !!(window.CSS && CSS.supports && (CSS.supports('mask-image', 'linear-gradient(#000,#000)') || CSS.supports('-webkit-mask-image', 'linear-gradient(#000,#000)')));
    const scope = () => document.querySelector('main') || document.body;
    let tracked = [];                                        /* highlighted elements, outermost only */
    let timer = 0, observer = null;

    const clear = (el) => {
      if (!el._emMask) return;
      el._emMask = '';
      MASK_PROPS.forEach((p) => ['-webkit-mask-', 'mask-'].forEach((pre) => el.style.removeProperty(pre + p)));
    };
    const apply = (el, v) => {
      const key = v.join('\u0001');
      if (el._emMask === key) return;
      el._emMask = key;
      MASK_PROPS.forEach((p, i) => ['-webkit-mask-', 'mask-'].forEach((pre) => el.style.setProperty(pre + p, v[i])));
    };

    /* ---- detection: which elements carry highlighted typography? ---- */
    const clearFill = (c) => !c || c === 'transparent' || /^rgba?\(\s*[\d.]+\s*,\s*[\d.]+\s*,\s*[\d.]+\s*,\s*0(\.0+)?\s*\)$/.test(c) || /^rgba?\([^)]*\/\s*0(\.0+)?%?\s*\)$/.test(c);
    const highlighted = (el, cs) => {
      if (el.hasAttribute('data-earth-ignore')) return false;
      if (el.hasAttribute('data-earth-behind')) return true;
      if (/(^|\s)text(\s|$)/.test(cs.webkitBackgroundClip || cs.backgroundClip || '')) return true;   /* gradient / image filled text */
      if (parseFloat(cs.webkitTextStrokeWidth) > 0) return true;                                      /* outlined / stroked text */
      if (clearFill(cs.webkitTextFillColor)) return true;                                             /* see-through fill (outline words, gradient from a filter) */
      return false;
    };
    const scan = () => {
      timer = 0;
      const root0 = scope(), found = new Set(), memo = new Map();
      const test = (el) => { if (!memo.has(el)) memo.set(el, highlighted(el, getComputedStyle(el))); return memo.get(el); };
      const walker = document.createTreeWalker(root0, NodeFilter.SHOW_TEXT, {
        acceptNode: (n) => {
          if (!n.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
          const p = n.parentElement;
          return !p || p.closest('svg, script, style, noscript, template') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
        }
      });
      let n;
      while ((n = walker.nextNode())) {
        let el = n.parentElement, top = null;
        for (; el && el !== root0.parentElement; el = el.parentElement) { if (test(el)) top = el; else if (top) break; }
        if (top) found.add(top);
      }
      /* an element never needs its own mask when an ancestor already carries one */
      tracked = [...found].filter((e) => { for (let a = e.parentElement; a; a = a.parentElement) if (found.has(a)) return false; return true; });
      for (const e of found) if (!tracked.includes(e)) clear(e);
      if (last) update(last);
    };
    const refresh = () => { if (!timer) timer = setTimeout(scan, 120); };

    /* ---- per frame: cut the globe's silhouette out of every highlighted word ---- */
    let last = null;                                         /* last disc, so a rescan can repaint at once */
    let glass = null;                                        /* cursor lens {x, y, r}: covered lettering shows inside it */
    const update = (disc) => {
      last = disc || null;
      if (!tracked.length) return;
      if (!EFFECT_ON || !canMask || (narrowMQ && narrowMQ.matches)) { for (const el of tracked) clear(el); return; }
      const view = canvas.getBoundingClientRect();           /* canvas can differ from innerHeight while a phone URL bar moves */
      const kx = view.width / (st.W || 1), ky = view.height / (st.H || 1);
      const cx = disc ? view.left + disc.x * kx : 0, cy = disc ? view.top + disc.y * ky : 0, cr = disc ? disc.r * Math.min(kx, ky) : 0;

      /* 1 - read every box first (no writes in between), 2 - then write the masks */
      const jobs = [];
      for (const el of tracked) {
        if (!disc || !el.isConnected) { jobs.push([el, null]); continue; }
        const b = el.getBoundingClientRect();
        if (!b.width || !b.height) { jobs.push([el, null]); continue; }
        const nx = Math.max(b.left - PAD, Math.min(cx, b.right + PAD)), ny = Math.max(b.top - PAD, Math.min(cy, b.bottom + PAD));
        if (Math.hypot(nx - cx, ny - cy) >= cr) { jobs.push([el, null]); continue; }   /* globe nowhere near this word: leave it alone */
        const frags = [...el.getClientRects()].filter((r) => r.width > 0 && r.height > 0);
        jobs.push([el, frags.length ? frags : null, b]);
      }
      for (const [el, frags, b] of jobs) {
        if (!frags) { clear(el); continue; }
        /* ancestors may scale the word (entrance animations): convert screen px into the element's own px */
        const ox = el.offsetWidth, oy = el.offsetHeight;
        const sx = frags.length === 1 && ox > 0 ? b.width / ox : 1, sy = frags.length === 1 && oy > 0 ? b.height / oy : 1;
        const rx = cr / sx, ry = cr / sy, e0 = EDGE / sx;
        const pct = (rx / (rx + e0) * 100).toFixed(3);   /* fully hidden up to the silhouette, full strength EDGE px outside it */
        const img = [], size = [], pos = [];
        const add = (image, w, h, p) => { img.push(image); size.push(w); pos.push(p); };
        let shift = 0;                                       /* wrapped words: the browser lays the line fragments end to end */
        frags.forEach((r, i) => {
          const padL = i === 0 ? PAD : 0, padR = i === frags.length - 1 ? PAD : 0;
          const w = r.width / sx, h = r.height / sy;
          const gx = (cx - r.left) / sx + padL, gy = (cy - r.top) / sy + PAD;
          const box = `${(w + padL + padR).toFixed(2)}px ${(h + PAD * 2).toFixed(2)}px`, at = `${(shift - padL).toFixed(2)}px -${PAD}px`;
          add(`radial-gradient(ellipse ${(rx + e0).toFixed(2)}px ${(ry + EDGE / sy).toFixed(2)}px at ${gx.toFixed(2)}px ${gy.toFixed(2)}px, transparent ${pct}%, #000 100%)`, box, at);
          if (glass) {                                       /* mask layers add up, so this circle brings the letters back */
            const lx = (glass.x - r.left) / sx + padL, ly = (glass.y - r.top) / sy + PAD;
            add(`radial-gradient(ellipse ${(glass.r / sx).toFixed(2)}px ${(glass.r / sy).toFixed(2)}px at ${lx.toFixed(2)}px ${ly.toFixed(2)}px, #000 80%, transparent 100%)`, box, at);
          }
          shift += w;
        });
        apply(el, [img.join(','), size.join(','), pos.join(','), 'no-repeat', 'no-clip']);
      }
    };

    /* ---- keep the list current: DOM edits (CMS text, tab switches), fonts, breakpoints ---- */
    const init = () => {
      scan();
      if ('MutationObserver' in window) {
        observer = new MutationObserver(refresh);
        observer.observe(scope(), { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['class', 'hidden', 'data-earth-behind', 'data-earth-ignore'] });
      }
      addEventListener('resize', () => { refresh(); update(last); });
      addEventListener('load', refresh);
      if (document.fonts && document.fonts.ready) document.fonts.ready.then(refresh);
      document.addEventListener('em:viewchange', refresh);
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true }); else init();

    /* is this screen point currently covered by the globe? (used by the cursor) */
    const hit = (x, y) => {
      if (!last) return false;
      const v = canvas.getBoundingClientRect(), kx = v.width / (st.W || 1), ky = v.height / (st.H || 1);
      return Math.hypot(x - v.left - last.x * kx, y - v.top - last.y * ky) <= last.r * Math.min(kx, ky);
    };

    /* is there covered lettering within m px of this point? */
    const near = (x, y, m) => tracked.some((el) => el._emMask && [...el.getClientRects()].some((b) => x > b.left - m && x < b.right + m && y > b.top - m && y < b.bottom + m));

    /* called by the cursor every frame; returns true when covered lettering is under the pointer */
    const lens = (x, y, r) => {
      const had = glass;
      glass = r > 0.5 ? { x, y, r } : null;
      if (had || glass) update(last);
      return near(x, y, 24);
    };

    const api = { refresh, update, hit, near, lens, list: () => tracked.slice() };
    window.EMOcclude = api;
    return api;
  })();
  const occlude = (disc) => Occlude.update(disc);

  /* ---------- Frame --------------------------------------------------- */
  const sArr = new Float32Array(16), s2Arr = new Float32Array(16);

  const draw = () => {
    const { W, H, dpr } = st;
    const pose = poseAt(st.sCine);
    const intro = st.intro < 1 ? 1 - Math.pow(1 - st.intro, 5) : 1;   /* long ease-out: the planet rises slowly into frame */
    /* ambient 'camera operator' motion: a slow float and a barely-there breathing, never repeating exactly */
    const T = st.time;
    const driftX = (Math.sin(T * .071) + .5 * Math.sin(T * .043 + 1.3)) * .0032 * W;
    const driftY = (Math.cos(T * .057) + .5 * Math.sin(T * .031 + .7)) * .0045 * H;
    const breathe = 1 + (1 - intro) * -.06;   /* constant size: only the one-off rise-in at load */
    const R = pose.r * H * dpr * breathe;
    const cx = (pose.x * W + driftX + st.ptrNX * -22) * dpr;
    const cyTop = (pose.y + (1 - intro) * .30) * H + driftY + st.ptrNY * -12;
    const cy = (H - cyTop) * dpr;

    gl.uniform2f(U.uRes, canvas.width, canvas.height);
    gl.uniform1f(U.uTime, st.time);
    gl.uniform1f(U.uScroll, st.sCine);
    gl.uniform1f(U.uIntro, intro);
    gl.uniform1f(U.uDpr, dpr);
    gl.uniform1f(U.uQ, W <= NARROW ? 0 : 1);
    gl.uniform3f(U.uP, cx, cy, R);
    gl.uniform4f(U.uM, pose.rot + st.time * AUTO, st.ptrNY * .05, Math.min(1, Math.max(0, R / 520)), .40);
    const l = [lerp(L_BASE[0], pose.lx, Math.min(1, Math.abs(pose.lx) * 4)), L_BASE[1] - Math.abs(pose.lx) * .25, L_BASE[2] - Math.abs(pose.lx) * .3];
    gl.uniform3f(U.uL, pose.lx === 0 ? L_BASE[0] : l[0], l[1], l[2]);
    gl.uniform2f(U.uPtr, st.ptrNX, st.ptrNY);

    /* secondary planets: pick the four nearest the viewport */
    const cand = [];
    for (const p of PLANETS) {
      const anchor = st.planetAnchor[p.sec] || 0;
      const o = (W <= NARROW && p.n) || p;
      const sy = o.sy * H + (anchor - st.sCine) * p.f;
      const sx = o.x * W + st.ptrNX * 12 * p.f;
      const pr = p.r * H * (W <= NARROW ? .38 : 1);   /* phones: other planets are tiny */
      if (sy < -pr * 3 || sy > H + pr * 3) continue;
      cand.push({ p, sx, sy, pr, d: Math.abs(sy - H / 2) });
    }
    cand.sort((a, b) => a.d - b.d);
    for (let i = 0; i < 4; i++) {
      const c = cand[i];
      if (!c) { sArr.set([-9999, -9999, 0, 0], i * 4); s2Arr.set([0, 0, 0, 0], i * 4); continue; }
      sArr.set([c.sx * dpr, (H - c.sy) * dpr, c.pr * dpr, c.p.type], i * 4);
      s2Arr.set([c.p.rot + st.time * .02, c.p.ring, c.p.rr, c.p.seed], i * 4);
    }
    gl.uniform4fv(U.uS, sArr);
    gl.uniform4fv(U.uS2, s2Arr);

    /* real 3D Earth (assets/js/earth3d.js): same pose, CSS-pixel units, drawn on its own canvas above this one */
    const E = window.EMEarth;
    if (E && E.ready) {
      try {
        E.render({
          W, H, dpr, time: st.time, scroll: st.sCine, vel: st.vel,
          cx: cx / dpr, cy: cyTop, R: R / dpr,
          rot: pose.rot, tilt: st.ptrNY * .06 - Math.max(-.05, Math.min(.05, st.vel / 9000)), ptrX: st.ptrNX,
          light: [pose.lx === 0 ? L_BASE[0] : l[0], l[1], l[2]]
        });
      } catch (err) { console.warn('[scene] 3D Earth render failed, using built-in planet', err); E.ready = false; E.opaque = false; root.classList.remove('earth-ok'); }
    }
    gl.uniform1f(U.uMainOn, (E && E.ready && E.opaque) ? 0 : 1);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
    occlude((E && E.ready && E.disc) || { x: cx / dpr, y: cyTop, r: R / dpr });
  };

  /* ---------- Loop ---------------------------------------------------- */
  const request = () => { if (!st.running) { st.running = true; requestAnimationFrame(tick); } };
  const tick = (now) => {
    st.running = false;
    if (!st.ready || document.hidden || root.getAttribute('data-theme') === 'light') return;   /* Light Mode has no night-sky scene */
    const dt = Math.min(.05, (now - (st.last || now)) / 1000);
    const still = reduce.matches;
    const moving = now - st.lastScrollT < 900 || Math.abs(st.scroll - st.sCine) > .5;

    /* idle: 30 fps is plenty for twinkle and spin; scrolling gets every frame */
    if (!still && !moving && dt < .031) { st.running = true; requestAnimationFrame(tick); return; }
    st.last = now;

    if (still) { st.sNow = st.sCine = st.scroll; st.time = 2.0; }
    else {
      st.time += dt;
      /* two chained easings (a slow follow, then a slower follow of that) give the glide an ease-in AND an ease-out,
         like a dolly on a rail, instead of snapping to the scroll position */
      st.sNow  += (st.scroll - st.sNow)  * (1 - Math.exp(-dt * 2.6));
      const before = st.sCine;
      st.sCine += (st.sNow - st.sCine) * (1 - Math.exp(-dt * 3.2));
      st.vel += ((st.sCine - before) / Math.max(dt, .001) - st.vel) * (1 - Math.exp(-dt * 4));
      if (st.intro < 1) st.intro = Math.min(1, st.intro + dt / 4.2);
    }
    st.ptrNX += (st.ptrX - st.ptrNX) * (1 - Math.exp(-dt * 1.6));
    st.ptrNY += (st.ptrY - st.ptrNY) * (1 - Math.exp(-dt * 1.6));

    draw();

    if (!still) {
      st.frames++;
      if (st.frames > 30) {
        st.slow = st.slow * .9 + dt * 100;                 /* ms, smoothed */
        if (st.frames % 40 === 0 && st.slow > 30 && st.dpr > st.minDpr) {
          st.dprCap = Math.max(st.minDpr, st.dpr * .85); resize(true);
        }
      }
      request();
    } else if (Math.abs(st.scroll - st.sCine) > .5) request();
  };

  /* ---------- Events -------------------------------------------------- */
  addEventListener('scroll', () => { st.scroll = scrollY; st.lastScrollT = performance.now(); request(); }, { passive: true });
  addEventListener('resize', () => { resize(false); st.scroll = scrollY; request(); });
  addEventListener('pointermove', (e) => {
    if (e.pointerType !== 'mouse') return;
    if (window.EMOcclude && window.EMOcclude.near(e.clientX, e.clientY, 90)) { st.ptrX = st.ptrNX; st.ptrY = st.ptrNY; request(); return; }   /* hold the globe still while the pointer is reading covered text */
    st.ptrX = (e.clientX / innerWidth - .5) * 2; st.ptrY = (e.clientY / innerHeight - .5) * 2; request();
  }, { passive: true });
  document.addEventListener('visibilitychange', () => { st.last = 0; request(); });
  document.addEventListener('em:themechange', () => { st.last = 0; request(); });
  addEventListener('em:earth', () => { st.last = 0; request(); });
  reduce.addEventListener?.('change', () => { st.last = 0; request(); });
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); st.ready = false; occlude(null); fail(); });
  /* layout can shift while images/fonts settle: re-measure anchors */
  if ('ResizeObserver' in window) new ResizeObserver(() => { if (st.W) { measure(); request(); } }).observe(document.body);
  addEventListener('load', () => { if (st.W) { measure(); request(); } });
  document.addEventListener('em:viewchange', () => { if (st.W) { st.scroll = st.sNow = st.sCine = scrollY; measure(); request(); } });

  /* ---------- Texture (requested after first paint) ------------------- */
  const start = (img, earthImg) => {
    const tex = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    if (img) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([122, 122, 122, 255]));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(U.uTex, 0);
    /* optional real Earth colour map on unit 1 (procedural surface if absent) */
    const et = gl.createTexture();
    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_2D, et);
    if (earthImg) gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, earthImg);
    else gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array([0, 0, 0, 255]));
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.REPEAT);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.uniform1i(U.uEarth, 1);
    gl.uniform1f(U.uHasEarth, earthImg ? 1 : 0);
    gl.activeTexture(gl.TEXTURE0);
    resize(true);
    st.scroll = st.sNow = st.sCine = scrollY;
    st.ready = true;
    draw();
    requestAnimationFrame(() => { root.classList.add('scene-ok', 'scene-ready'); request(); });
  };

  const load = () => {
    const small = innerWidth < 720;
    const get = (src) => new Promise((ok) => {
      const i = new Image(); i.decoding = 'async';
      i.onload = () => ok(i); i.onerror = () => ok(null); i.src = src;
    });
    Promise.all([
      get(small ? 'assets/textures/planet-surface-1k.jpg' : 'assets/textures/planet-surface-2k.jpg'),
      // Optional colour map for the FALLBACK planet. Only requested when <html data-earth-map> is set, so sites that do not ship the file
      // do not make a request that always ends in a 404 (and a console error) on every page view.
      document.documentElement.hasAttribute('data-earth-map')
        ? get(small ? 'assets/textures/earth-color-1k.jpg' : 'assets/textures/earth-color-2k.jpg')
        : Promise.resolve(null)
    ]).then(([h, e]) => start(h, e));
  };
  resize(true);
  const go = () => ('requestIdleCallback' in window ? requestIdleCallback(load, { timeout: 500 }) : setTimeout(load, 60));
  if (document.readyState === 'complete') go(); else addEventListener('load', go, { once: true });
})();
