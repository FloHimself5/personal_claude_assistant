/* Jarvis orb, second generation: one WebGL shader (a sphere with moving light inside, rings with real depth, dots that
 * light the sphere as they pass). Same API, state names, hues, rings and dots as orb.js, which stays the fallback.
 *
 * API: JarvisOrbGL.create(canvas, {diameter, hue, state, reducedMotion, onFail}) ->
 *   {setState(name), setLevel(0..1), setAgents(n), setReducedMotion(bool), setDiameter(px), setPaused(bool), destroy()}
 *   or null without WebGL. onFail(reason) is called once when the picture is lost or the machine is too slow even at the
 *   lowest resolution; the page then draws the canvas orb. Cheap by design: 30 frames a second while nothing happens,
 *   no frames while hidden, paused (idle screen) or with reduced motion. */
(function (root) {
  "use strict";
  const TAU = 2 * Math.PI, RINGS = 3, MOONS = 5;
  const SCALES = [1, 0.75, 0.5]; // resolution steps when frames come too slowly
  const CALM = { idle: 1, offline: 1, cancel: 1 }; // states drawn at half the screen's rate
  const MAX_PX = 900; // never render more pixels than this per side
  /** Watches the time between animation frames: over each window of 90 frames "ok", or "slow" below about 38 a second.
   * Long gaps (a hidden page, a wake-up) do not count. Pure; tested under node. */
  class FrameWatch {
    constructor(limitMs, frames) { this.limit = limitMs || 26; this.frames = frames || 90; this.reset(); }
    reset() { this.n = 0; this.sum = 0; this.warm = 20; }
    tick(dtMs) {
      if (!(dtMs > 0) || dtMs > 250) return "";
      if (this.warm > 0) { this.warm--; return ""; } // the first frames compile the shader
      this.n++; this.sum += dtMs;
      if (this.n < this.frames) return "";
      const slow = this.sum / this.n > this.limit;
      this.n = 0; this.sum = 0;
      return slow ? "slow" : "ok";
    }
  }
  const FRAG = `precision highp float;
uniform float uPx,uT,uR,uWob,uGlow,uFlow;uniform vec3 uA,uB,uHi,uDeep;uniform vec4 uRing[3];uniform vec4 uMoon[5];uniform float uTrail[5];
float h3(vec3 p){p=fract(p*.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float ns(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*f*(f*(f*6.-15.)+10.);return mix(mix(mix(h3(i),h3(i+vec3(1,0,0)),f.x),mix(h3(i+vec3(0,1,0)),h3(i+vec3(1,1,0)),f.x),f.y),mix(mix(h3(i+vec3(0,0,1)),h3(i+vec3(1,0,1)),f.x),mix(h3(i+vec3(0,1,1)),h3(i+vec3(1,1,1)),f.x),f.y),f.z);}
float fb(vec3 p){float a=.5,s=0.;for(int i=0;i<2;i++){s+=a*ns(p);p=p*2.03+vec3(1.7,9.2,3.1);a*=.42;}return s/.71;}
mat2 rt(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}
float rg(int k){return k==1||k==3?1.:k==2?2.:0.;}
vec3 orbit(vec2 p,float side,float aa){vec3 o=vec3(0);
 for(int i=0;i<3;i++){vec4 g=uRing[i];vec2 q=rt(g.z)*p;vec2 e=vec2(q.x,q.y/g.y);float re=length(e)+1e-5;
  float dd=abs(re-g.x)/max(length(vec2(e.x,e.y/g.y))/re,1e-3);float dep=clamp(e.y/g.x,-1.,1.);float on=step(0.,side*q.y);
  float th=atan(e.y,e.x);float ln=smoothstep(.0014+aa,.0014-aa*.3,dd);
  o+=mix(uA,uHi,.35)*ln*g.w*on*mix(.35,1.,dep*.5+.5);
  for(int k=0;k<5;k++){vec4 m=uMoon[k];if(abs(rg(k)-float(i))>.5||m.w<.003)continue;
   float da=mod(m.z*(m.x-th),6.2831853);float t=exp(-da/max(uTrail[k],.02))*step(.03,uTrail[k]);float tw=m.y*(.25+.6*t);
   o+=mix(uB,uHi,t)*exp(-dd*dd/(tw*tw))*t*t*.85*m.w*on*mix(.4,1.,dep*.5+.5);
   float sn=sin(m.x);if(sn*side<0.)continue;vec2 c=g.x*vec2(cos(m.x),g.y*sn);float s=m.y*mix(.68,1.2,sn*.5+.5);float dl=length(q-c);
   o+=(mix(uHi,vec3(1),.65)*smoothstep(s+aa,s-aa,dl)*1.15+mix(uA,uHi,.4)*.5*s*s/(dl*dl+s*s*.8)*smoothstep(s*9.,0.,dl))*m.w*mix(.5,1.,sn*.5+.5);
  }}return o;}
void main(){vec2 p=gl_FragCoord.xy/uPx-.5;p.y=-p.y;float d=length(p),aa=1./uPx,an=atan(p.y,p.x);
 float R=uR*(1.+uWob*(.6*sin(an*3.+uT*2.3)+.4*sin(an*5.-uT*3.4)+.3*sin(an*2.-uT*1.4)));
 float body=smoothstep(R+aa,R-aa,d);float ex=max(d-R,0.);
 vec3 col=(uA*(.15*exp(-ex/.02)+.3*exp(-ex/.075)))*uGlow*smoothstep(.5,.3,d);
 col+=orbit(p,-1.,aa);
 if(body>0.){vec3 n=vec3(p/R,0.);n.z=sqrt(max(0.,1.-dot(n.xy,n.xy)));vec3 L=normalize(vec3(-.5,-.68,.6));float lit=dot(n,L)*.5+.5;
  vec3 rd=refract(vec3(0,0,-1),n,.76);vec3 acc=vec3(0);float tr=1.;
  for(int i=0;i<6;i++){vec3 q=n+rd*(.1+float(i)*.27);q.xz=rt(uFlow*.21)*q.xz;q.xy=rt(.4)*q.xy;
   vec3 w=vec3(ns(q*1.1+uFlow*.17),ns(q*1.1+7.-uFlow*.13),ns(q*1.1+13.));float f=fb(q*vec3(.8,1.7,.8)+1.7*w+vec3(0,uFlow*.1,0));
   float v=smoothstep(.46,.74,f);float vein=pow(1.-abs(f-.55)*2.,14.);vec3 c=mix(uA,uB,smoothstep(.3,.7,w.x));
   acc+=tr*(c*v*.36+mix(c,uHi,.5)*vein*.055);tr*=.8;}
  vec3 c=mix(uDeep*.7,uA*.5,pow(lit,3.2))+acc*(.1+1.25*lit*lit);
  float fr=pow(1.-n.z,2.6);c+=mix(uA,uHi,.45)*fr*(.1+.6*pow(lit,2.));
  c+=uB*pow(max(dot(n,normalize(vec3(.62,.72,.05))),0.),4.)*(.1+.75*fr);
  vec2 s=rt(.62)*(n.xy-vec2(-.4,-.5));c+=mix(uHi,vec3(1),.6)*(.42*exp(-dot(s*vec2(3.6,7.5),s*vec2(3.6,7.5)))+.1*exp(-dot(s*2.,s*2.)));
  for(int k=0;k<5;k++){vec4 m=uMoon[k];if(m.w<.003)continue;vec4 g=k==1||k==3?uRing[1]:k==2?uRing[2]:uRing[0];
   vec3 o=g.x*vec3(cos(m.x),g.y*sin(m.x),sqrt(max(0.,1.-g.y*g.y))*sin(m.x));o.xy=rt(-g.z)*o.xy;vec3 l=o/R-n;float dl=dot(l,l);
   c+=mix(uA,uHi,.7)*max(dot(n,normalize(l)),0.)/(.25+2.4*dl)*.62*m.w*smoothstep(.0,.02,m.y);}
  c=1.-exp(-c*1.5);c=max(mix(vec3(dot(c,vec3(.3,.59,.11))),c,1.22),0.);col=mix(col,c,body);}
 col+=orbit(p,1.,aa);col+=(fract(sin(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))*43758.5453)-.5)/255.;
 float a=max(body,clamp(max(col.r,max(col.g,col.b))*1.15,0.,1.));gl_FragColor=vec4(min(col,vec3(a)),a);}`;
  const hsl = (h, s, l) => { h = ((h % 360) + 360) % 360; const k = (n) => (n + h / 30) % 12, a = s * Math.min(l, 1 - l);
    return [0, 8, 4].map((n) => l - a * Math.max(-1, Math.min(k(n) - 3, 9 - k(n), 1))); };
  function hues(s, a) {
    switch (s) {
      case "listening": return [a, 0.9, a - 14]; case "recording": return [347, 0.8, 322]; case "thinking": return [a + 3, 0.85, a + 65];
      case "speaking": return [a - 9, 0.9, a + 14]; case "tools": return [a, 0.85, a + 40]; case "needs_you": return [38, 0.95, 20];
      case "offline": case "cancel": return [204, 0.14, 204]; default: return [a, 0.85, a + 16]; }
  }
  /** The pose of a state: body, breathing, rings [alpha, radius, tilt, rot], dots [size, speed, trail, alpha]. */
  function pose(s, agents, hue) {
    const p = { R: 0.29, per: 4.2, amp: 0.012, glow: 0.8, wob: 0, lvR: 0, lvG: 0, beat: 0, flow: 0.55,
      ring: [[0, 0.44, 0.38, -0.25], [0, 0.42, 0.3, 0.9], [0, 0.4, 0.24, 2.05]], moon: [] };
    for (let k = 0; k < MOONS; k++) p.moon.push([0, 0.6, 0.02, 0]);
    const S = 1 / 150;
    if (s === "idle") { p.ring[0][0] = 0.3; p.moon[0] = [2.1 * S, TAU / 14, 0.5, 1]; }
    else if (s === "listening") { p.R = 0.325; p.per = 1.6; p.amp = 0.02; p.wob = 0.012; p.lvR = 0.1; p.lvG = 0.5; p.flow = 1.5; }
    else if (s === "recording") { p.R = 0.31; p.per = 1.6; p.amp = 0.014; p.wob = 0.01; p.lvR = 0.07; p.lvG = 0.8; p.flow = 1.8; p.ring[0][0] = 0.18; p.moon[0] = [2.1 * S, TAU / 14, 0.5, 0.7]; }
    else if (s === "cancel") { p.per = 1.1; }
    else if (s === "thinking") { p.per = 2.4; p.flow = 2.6; p.glow = 0.95; p.ring[0] = [0.4, 0.43, 0.38, -0.25]; p.ring[1] = [0.28, 0.43, 0.25, 0.9];
      p.moon[0] = [2.5 * S, TAU / 1.9, 1.15, 1]; p.moon[4] = [1.9 * S, TAU / 1.9, 0.8, 1]; p.moon[3] = [2.2 * S, TAU / 2.3, 1, 1]; }
    else if (s === "speaking") { p.per = 2; p.amp = 0.018; p.lvR = 0.13; p.lvG = 0.6; p.wob = 0.004; p.flow = 1.7; p.ring[0] = [0.5, 0.43, 0.4, -0.25]; p.moon[0] = [2.2 * S, TAU / 5, 0.7, 1]; }
    else if (s === "tools") { p.per = 3.2; p.flow = 1; for (let i = 0; i < Math.min(RINGS, agents); i++) { p.ring[i][0] = 0.36; p.moon[i] = [2.6 * S, [TAU / 6, -TAU / 8, TAU / 10][i], 0.75, 1]; } }
    else if (s === "needs_you") { p.per = 1.8; p.beat = 1; p.flow = 0.9; p.glow = 1.05; p.ring[0][0] = 0.4; p.moon[0] = [3.3 * S, TAU / 2.8, 0.85, 1]; }
    else { p.amp = 0; p.glow = 0.22; p.flow = 0.08; p.ring[0][0] = 0.14; }
    const [h, sat, h2] = hues(s, hue), dim = s === "offline" || s === "cancel" ? 0.62 : 1;
    p.col = [hsl(h, sat, 0.5 * dim), hsl(h2, sat, 0.55 * dim), hsl(h, sat, 0.84 * dim), hsl(h + 8, sat * 0.8, 0.075)];
    return p;
  }
  const FLAT = 52; // numbers in a flattened pose
  function flatten(p, out) {
    let i = 0;
    const put = (x) => { out[i++] = x; };
    [p.R, p.amp, p.glow, p.wob, p.lvR, p.lvG, p.beat, p.flow].forEach(put);
    p.col.forEach((c) => c.forEach(put));
    p.ring.forEach((r) => r.forEach(put));
    p.moon.forEach((m) => m.forEach(put));
    return out;
  }
  function program(gl) {
    const sh = (type, text) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, text);
      gl.compileShader(s);
      return s;
    };
    const pr = gl.createProgram();
    gl.attachShader(pr, sh(gl.VERTEX_SHADER, "attribute vec2 a;void main(){gl_Position=vec4(a,0,1);}"));
    gl.attachShader(pr, sh(gl.FRAGMENT_SHADER, FRAG));
    gl.bindAttribLocation(pr, 0, "a");
    gl.linkProgram(pr);
    if (!gl.getProgramParameter(pr, gl.LINK_STATUS)) return null;
    gl.useProgram(pr);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    return pr;
  }
  function create(canvas, opts) {
    opts = opts || {};
    let gl = null;
    try { gl = canvas.getContext("webgl", { alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: "low-power" }); } catch (e) { gl = null; }
    const pr = gl && program(gl);
    if (!pr) return null;
    const u = {};
    ["uPx", "uT", "uR", "uWob", "uGlow", "uFlow", "uA", "uB", "uHi", "uDeep", "uRing", "uMoon", "uTrail"].forEach((n) => { u[n] = gl.getUniformLocation(pr, n); });
    const hue = typeof opts.hue === "number" ? opts.hue : 197;
    const media = root.matchMedia ? root.matchMedia("(prefers-reduced-motion: reduce)") : null;
    let st = opts.state || "idle", agents = 3, dia = opts.diameter || 300, level = 0, lv = 0;
    let t = 0, flow = 4, last = 0, raf = 0, dead = false, paused = false, skip = false, scale = 0;
    let reduced = typeof opts.reducedMotion === "boolean" ? opts.reducedMotion : !!(media && media.matches);
    let goal = pose(st, agents, hue), per = goal.per, phase = 0;
    const tgt = flatten(goal, new Float32Array(FLAT)), cur = Float32Array.from(tgt);
    const rings = new Float32Array(RINGS * 4), moons = new Float32Array(MOONS * 4), trails = new Float32Array(MOONS);
    const ang = [1.9, 0.4, 3.6, 0.6, 1.9 + Math.PI];
    const watch = new FrameWatch();
    function fail(reason) {
      if (dead) return;
      destroy();
      if (opts.onFail) opts.onFail(reason);
    }
    function size() {
      const px = Math.max(16, Math.min(MAX_PX, Math.round(dia * Math.min(2, root.devicePixelRatio || 1) * SCALES[scale])));
      if (canvas.width !== px) { canvas.width = px; canvas.height = px; gl.viewport(0, 0, px, px); }
      canvas.style.width = dia + "px";
      canvas.style.height = dia + "px";
    }
    function draw() {
      const c = cur, b = Math.sin(phase * TAU), g = (x) => Math.exp(-Math.pow((phase - x) / 0.06, 2));
      const beat = g(0.12) + 0.6 * g(0.32), br = b * (1 - c[6]) + (beat * 2 - 0.4) * c[6];
      gl.uniform1f(u.uPx, canvas.width);
      gl.uniform1f(u.uT, t);
      gl.uniform1f(u.uFlow, flow);
      gl.uniform1f(u.uR, Math.min(0.4, c[0] * (1 + c[1] * br + c[4] * lv)));
      gl.uniform1f(u.uWob, c[3] * (0.5 + 2.2 * lv));
      gl.uniform1f(u.uGlow, c[2] * (1 + 0.1 * br + 0.25 * c[6] * beat) + c[5] * lv);
      gl.uniform3f(u.uA, c[8], c[9], c[10]);
      gl.uniform3f(u.uB, c[11], c[12], c[13]);
      gl.uniform3f(u.uHi, c[14], c[15], c[16]);
      gl.uniform3f(u.uDeep, c[17], c[18], c[19]);
      for (let i = 0; i < RINGS; i++) {
        const o = 20 + i * 4;
        rings[i * 4] = c[o + 1] * (i ? 1 : 1 + 0.03 * lv * Math.sin(t * 9));
        rings[i * 4 + 1] = c[o + 2];
        rings[i * 4 + 2] = c[o + 3];
        rings[i * 4 + 3] = c[o];
      }
      for (let k = 0; k < MOONS; k++) {
        const o = 32 + k * 4;
        moons[k * 4] = ang[k];
        moons[k * 4 + 1] = Math.max(c[o], 0.0005);
        moons[k * 4 + 2] = c[o + 1] < 0 ? -1 : 1;
        moons[k * 4 + 3] = c[o + 3];
        trails[k] = c[o + 2];
      }
      gl.uniform4fv(u.uRing, rings);
      gl.uniform4fv(u.uMoon, moons);
      gl.uniform1fv(u.uTrail, trails);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    function step(dt) {
      const k = 1 - Math.exp(-dt * 5);
      for (let i = 0; i < FLAT; i++) cur[i] += (tgt[i] - cur[i]) * k;
      per += (goal.per - per) * k;
      lv += (level - lv) * (1 - Math.exp(-dt * 14));
      t += dt;
      flow += dt * cur[7];
      phase = (phase + dt / per) % 1;
      for (let i = 0; i < MOONS; i++) ang[i] = (ang[i] + dt * cur[33 + i * 4] + 2 * TAU) % TAU;
    }
    const live = () => !dead && !paused && !reduced && !(root.document && root.document.hidden);
    function frame(now) {
      raf = 0;
      if (!live()) return;
      const dt = last ? now - last : 16;
      last = now;
      if (watch.tick(dt) === "slow") {
        if (scale + 1 >= SCALES.length) { fail("slow"); return; }
        scale++;
        size();
        watch.reset();
      }
      step(Math.min(0.05, dt / 1000));
      skip = !!CALM[st] && !skip; // a calm orb: every second frame
      if (!skip) draw();
      run();
    }
    function run() { if (!raf && live()) raf = root.requestAnimationFrame(frame); }
    function rest() { // the finished pose, without motion
      cur.set(tgt);
      per = goal.per;
      lv = 0;
      draw();
    }
    function resume() { last = 0; watch.reset(); if (reduced) rest(); else run(); }
    function retarget() { goal = pose(st, agents, hue); flatten(goal, tgt); if (reduced && !dead) rest(); }
    const onVisible = () => resume();
    const onMotion = (ev) => { reduced = !!ev.matches; resume(); };
    const onLost = (ev) => { ev.preventDefault(); fail("context lost"); };
    root.document.addEventListener("visibilitychange", onVisible);
    if (media && media.addEventListener && typeof opts.reducedMotion !== "boolean") media.addEventListener("change", onMotion);
    canvas.addEventListener("webglcontextlost", onLost);
    function destroy() {
      dead = true;
      if (raf) root.cancelAnimationFrame(raf);
      raf = 0;
      root.document.removeEventListener("visibilitychange", onVisible);
      if (media && media.removeEventListener) media.removeEventListener("change", onMotion);
      canvas.removeEventListener("webglcontextlost", onLost);
    }
    size();
    draw();
    run();
    return {
      setState(s) { const n = String(s).toLowerCase(); if (n !== st) { st = n; retarget(); } },
      setLevel(x) { level = Math.max(0, Math.min(1, +x || 0)); },
      setAgents(n) { agents = Math.max(0, Math.min(3, n | 0)); retarget(); },
      setReducedMotion(b) { reduced = !!b; resume(); },
      setDiameter(px) { dia = Math.max(1, +px || dia); if (!dead) { size(); draw(); } },
      setPaused(b) { if (paused !== !!b) { paused = !!b; resume(); } },
      destroy,
    };
  }
  const api = { create, pose, flatten, FrameWatch, SCALES, FLAT };
  root.JarvisOrbGL = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
