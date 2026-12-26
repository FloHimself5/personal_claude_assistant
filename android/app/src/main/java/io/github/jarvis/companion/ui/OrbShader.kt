package io.github.jarvis.companion.ui

import android.graphics.Paint
import android.graphics.RuntimeShader
import androidx.annotation.RequiresApi
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlin.math.exp
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/*
 * The kiosk's orb (kiosk/web/orbgl.js) on the phone: the same shader in AGSL, a sphere with moving light inside, rings with
 * real depth, dots that light the sphere and leave trails. States, timing and colours stay in OrbLogic/OrbMorph; this file
 * only turns the morph's current values into uniforms. The canvas orb (Orb.kt) stays for everything this cannot do.
 */

/** Whether an orb is drawn by the shader (pure, unit-tested). */
object OrbRender {
    /** Runtime shaders exist since Android 13. */
    const val MIN_SDK = 33

    /** Below this size the shader shows no more than the canvas orb; between the two sizes one fades into the other. */
    const val SMALL_DP = 60f
    const val FULL_DP = 84f

    fun shader(sdk: Int, reducedMotion: Boolean, powerSave: Boolean, dark: Boolean, failed: Boolean): Boolean =
        sdk >= MIN_SDK && !reducedMotion && !powerSave && dark && !failed

    /** How much of the picture the shader draws at [dp] (0 = canvas only, 1 = shader only). */
    fun share(dp: Float): Float = ((dp - SMALL_DP) / (FULL_DP - SMALL_DP)).coerceIn(0f, 1f)

    /** Resolution steps when frames come too slowly; after the last one the canvas orb takes over. */
    val SCALES = floatArrayOf(1f, .75f, .5f)

    /** Never more pixels than this per side. */
    const val MAX_PX = 900

    /** At rest 30 frames a second are enough. */
    fun calm(s: OrbState, moving: Boolean): Boolean = !moving && (s == OrbState.IDLE || s == OrbState.OFFLINE || s == OrbState.CANCEL)

    /** Set for the rest of the process once the shader did not compile or was too slow even at the lowest resolution. */
    var failed by mutableStateOf(false)
}

/**
 * Watches the time between animation frames like the kiosk's: over each window of 90 frames OK, or SLOW when they took on
 * average over half as long again as [expected]. Long gaps (hidden, waking up) and the first frames (compiling) do not count.
 */
class FrameWatch(private val frames: Int = 90, private val warmUp: Int = 20) {
    enum class Verdict { NONE, OK, SLOW }

    private var n = 0
    private var sum = 0f
    private var warm = warmUp

    fun reset() {
        n = 0
        sum = 0f
        warm = warmUp
    }

    fun tick(ms: Float, expected: Float): Verdict {
        if (ms <= 0f || ms > 250f) return Verdict.NONE
        if (warm > 0) {
            warm--
            return Verdict.NONE
        }
        n++
        sum += ms / expected
        if (n < frames) return Verdict.NONE
        val slow = sum / n > 1.55f
        n = 0
        sum = 0f
        return if (slow) Verdict.SLOW else Verdict.OK
    }
}

/** The shader's inputs from an [OrbMorph] (pure, unit-tested). Lengths are parts of the orb's size, angles radians. */
class OrbUniforms(state: OrbState, hue: Float) {
    var radius = 0f; private set
    var wobble = 0f; private set
    var glow = 0f; private set

    /** Runs with the state's pace, so the light inside never jumps. */
    var flow = 4f; private set
    private var pace = OrbLogic.flow(state)
    val a = FloatArray(3)
    val b = FloatArray(3)
    val hi = FloatArray(3)
    val deep = FloatArray(3)

    /** Per ring: radius, tilt, rotation, alpha. */
    val rings = FloatArray(OrbMorph.RINGS * 4)

    /** Per dot: angle, size, direction, alpha. */
    val moons = FloatArray(OrbMorph.MOONS * 4)
    val trails = FloatArray(OrbMorph.MOONS)
    private val inner = FloatArray(3)
    private val innerGoal = FloatArray(3)

    init {
        goal(state, hue)
        innerGoal.copyInto(inner)
    }

    private fun goal(state: OrbState, hue: Float) {
        val (h, s) = OrbLogic.inner(state, hue)
        val dim = state == OrbState.OFFLINE || state == OrbState.CANCEL
        OrbColor.hslToRgb(h, s, if (dim) .34f else .55f, innerGoal)
    }

    fun update(m: OrbMorph, hue: Float, dt: Float, level: Float = m.level) {
        val v = m.v
        goal(m.state, hue)
        val k = 1f - exp(-dt.coerceIn(0f, .1f) * 5f)
        pace += (OrbLogic.flow(m.state) - pace) * k
        flow = (flow + dt.coerceIn(0f, .1f) * pace) % 3600f
        for (i in 0..2) inner[i] += (innerGoal[i] - inner[i]) * k

        val pulse = m.pulse()
        val flex = v[OrbMorph.P_FLEX]
        val dash = v[OrbMorph.ring(0, OrbMorph.R_DASH)].coerceIn(0f, 1f)
        radius = min(.4f, v[OrbMorph.P_BODY] * (1f + v[OrbMorph.P_CORE_BREATH] * pulse) * (1f + .8f * v[OrbMorph.P_BODY_LEVEL] * level))
        // the outline only gives while a voice is there; his own voice moves it less than yours
        wobble = min(.012f, .16f * v[OrbMorph.P_BODY_LEVEL]) * (1f - .65f * flex) * (.5f + 2.2f * level)
        glow = 1.07f * v[OrbMorph.P_GLOW_A] * (1f - .5f * dash) * (.95f + .1f * pulse + .25f * v[OrbMorph.P_BEAT] * pulse) + .7f * v[OrbMorph.P_GLOW_LEVEL] * level

        OrbColor.oklabToRgb(v, OrbMorph.colour(OrbMorph.C_CORE0), hi)
        OrbColor.oklabToRgb(v, OrbMorph.colour(OrbMorph.C_CORE1), a)
        OrbColor.oklabToRgb(v, OrbMorph.colour(OrbMorph.C_CORE2), deep)
        for (i in 0..2) {
            a[i] = (a[i] * 1.18f).coerceAtMost(1f)
            deep[i] *= .45f
            b[i] = inner[i]
        }

        for (i in 0 until OrbMorph.RINGS) {
            val o = i * 4
            rings[o] = v[OrbMorph.ring(i, OrbMorph.R_RADIUS)] * (if (i == 0) 1f + .03f * level * flex * sin(m.time * 9f) else 1f)
            rings[o + 1] = v[OrbMorph.ring(i, OrbMorph.R_TILT)].coerceAtLeast(.05f)
            rings[o + 2] = v[OrbMorph.ring(i, OrbMorph.R_ROT)] + if (i == 0) m.spin else 0f
            rings[o + 3] = ringAlpha(v[OrbMorph.ring(i, OrbMorph.R_ALPHA)], v[OrbMorph.ring(i, OrbMorph.R_DASH)])
        }
        // thinking: the comets spread out over two rings, like on the kiosk (dot 3 rides ring 1 in the shader)
        val second = 4 * 1 + 3
        rings[second] = maxOf(rings[second], .7f * rings[3] * v[OrbMorph.moon(3, OrbMorph.M_ALPHA)].coerceIn(0f, 1f))
        for (d in 0 until OrbMorph.MOONS) {
            val o = d * 4
            val lead = d == 0
            moons[o] = when (d) {
                3 -> m.moonAngle[0] + 2.1f
                4 -> m.moonAngle[0] + Math.PI.toFloat()
                else -> m.moonAngle[d]
            } % OrbMorph.TAU
            // while he speaks a dot travels on the ring, as on the kiosk
            moons[o + 1] = maxOf(v[OrbMorph.moon(d, OrbMorph.M_SIZE)], if (lead) 2.2f * flex else 0f, .08f) / 150f
            moons[o + 2] = if (v[OrbMorph.moon(d, OrbMorph.M_SPEED)] < 0f) -1f else 1f
            moons[o + 3] = maxOf(v[OrbMorph.moon(d, OrbMorph.M_ALPHA)], if (lead) flex else 0f).coerceIn(0f, 1f)
            trails[d] = .5f + .093f * v[OrbMorph.moon(d, OrbMorph.M_TRAIL)].coerceAtLeast(0f)
        }
    }

    companion object {
        /** The canvas orb's ring strength as light: thin lines of light need more than painted ones; offline stays faint. */
        fun ringAlpha(alpha: Float, dash: Float): Float =
            if (alpha <= 0f) 0f else (1.13f * sqrt(alpha) * (1f - .74f * dash.coerceIn(0f, 1f))).coerceIn(0f, 1f)
    }
}

/** The compiled shader with its paint; throws when the phone's driver does not take it. */
@RequiresApi(OrbRender.MIN_SDK)
class OrbShaderPaint {
    private val shader = RuntimeShader(ORB_AGSL)
    val paint = Paint().apply { shader = this@OrbShaderPaint.shader }

    fun set(u: OrbUniforms, px: Float, time: Float) {
        shader.setFloatUniform("uPx", px)
        shader.setFloatUniform("uT", time)
        shader.setFloatUniform("uR", u.radius)
        shader.setFloatUniform("uWob", u.wobble)
        shader.setFloatUniform("uGlow", u.glow)
        shader.setFloatUniform("uFlow", u.flow)
        shader.setFloatUniform("uA", u.a)
        shader.setFloatUniform("uB", u.b)
        shader.setFloatUniform("uHi", u.hi)
        shader.setFloatUniform("uDeep", u.deep)
        shader.setFloatUniform("uRing", u.rings)
        shader.setFloatUniform("uMoon", u.moons)
        shader.setFloatUniform("uTrail", u.trails)
    }
}

/** orbgl.js's fragment shader in AGSL (y already points down here). Change both together. */
private const val ORB_AGSL = """
uniform float uPx;uniform float uT;uniform float uR;uniform float uWob;uniform float uGlow;uniform float uFlow;
uniform float3 uA;uniform float3 uB;uniform float3 uHi;uniform float3 uDeep;
uniform float4 uRing[3];uniform float4 uMoon[5];uniform float uTrail[5];
float h3(float3 p){p=fract(p*.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float ns(float3 x){float3 i=floor(x);float3 f=fract(x);f=f*f*f*(f*(f*6.-15.)+10.);
 return mix(mix(mix(h3(i),h3(i+float3(1,0,0)),f.x),mix(h3(i+float3(0,1,0)),h3(i+float3(1,1,0)),f.x),f.y),
  mix(mix(h3(i+float3(0,0,1)),h3(i+float3(1,0,1)),f.x),mix(h3(i+float3(0,1,1)),h3(i+float3(1,1,1)),f.x),f.y),f.z);}
float fb(float3 p){float a=.5;float s=0.;for(int i=0;i<2;i++){s+=a*ns(p);p=p*2.03+float3(1.7,9.2,3.1);a*=.42;}return s/.71;}
float2x2 rt(float a){float c=cos(a);float s=sin(a);return float2x2(c,-s,s,c);}
float rg(int k){return (k==1||k==3)?1.:(k==2?2.:0.);}
float3 orbit(float2 p,float side,float aa){float3 o=float3(0);
 for(int i=0;i<3;i++){float4 g=uRing[i];float2 q=rt(g.z)*p;float2 e=float2(q.x,q.y/g.y);float re=length(e)+1e-5;
  float dd=abs(re-g.x)/max(length(float2(e.x,e.y/g.y))/re,1e-3);float dep=clamp(e.y/g.x,-1.,1.);float on=step(0.,side*q.y);
  float th=atan(e.y,e.x);float ln=smoothstep(.0014+aa,.0014-aa*.3,dd);
  o+=mix(uA,uHi,.35)*ln*g.w*on*mix(.35,1.,dep*.5+.5);
  for(int k=0;k<5;k++){float4 m=uMoon[k];
   if(abs(rg(k)-float(i))<.5&&m.w>=.003){
    float da=mod(m.z*(m.x-th),6.2831853);float t=exp(-da/max(uTrail[k],.02))*step(.03,uTrail[k]);float tw=m.y*(.25+.6*t);
    o+=mix(uB,uHi,t)*exp(-dd*dd/(tw*tw))*t*t*.85*m.w*on*mix(.4,1.,dep*.5+.5);
    float sn=sin(m.x);
    if(sn*side>=0.){float2 c=g.x*float2(cos(m.x),g.y*sn);float s=m.y*mix(.68,1.2,sn*.5+.5);float dl=length(q-c);
     o+=(mix(uHi,float3(1),.65)*smoothstep(s+aa,s-aa,dl)*1.15+mix(uA,uHi,.4)*.5*s*s/(dl*dl+s*s*.8)*smoothstep(s*9.,0.,dl))*m.w*mix(.5,1.,sn*.5+.5);}
   }}}
 return o;}
half4 main(float2 xy){float2 p=xy/uPx-.5;float d=length(p);float aa=1./uPx;float an=atan(p.y,p.x);
 float R=uR*(1.+uWob*(.6*sin(an*3.+uT*2.3)+.4*sin(an*5.-uT*3.4)+.3*sin(an*2.-uT*1.4)));
 float body=smoothstep(R+aa,R-aa,d);float ex=max(d-R,0.);
 float3 col=(uA*(.15*exp(-ex/.02)+.3*exp(-ex/.075)))*uGlow*smoothstep(.5,.3,d);
 col+=orbit(p,-1.,aa);
 if(body>0.){float3 n=float3(p/R,0.);n.z=sqrt(max(0.,1.-dot(n.xy,n.xy)));float3 L=normalize(float3(-.5,-.68,.6));float lit=dot(n,L)*.5+.5;
  float3 rd=refract(float3(0,0,-1),n,.76);float3 acc=float3(0);float tr=1.;
  for(int i=0;i<6;i++){float3 q=n+rd*(.1+float(i)*.27);q.xz=rt(uFlow*.21)*q.xz;q.xy=rt(.4)*q.xy;
   float3 w=float3(ns(q*1.1+uFlow*.17),ns(q*1.1+7.-uFlow*.13),ns(q*1.1+13.));float f=fb(q*float3(.8,1.7,.8)+1.7*w+float3(0,uFlow*.1,0));
   float v=smoothstep(.46,.74,f);float vein=pow(max(1.-abs(f-.55)*2.,0.),14.);float3 c=mix(uA,uB,smoothstep(.3,.7,w.x));
   acc+=tr*(c*v*.36+mix(c,uHi,.5)*vein*.055);tr*=.8;}
  float3 c=mix(uDeep*.7,uA*.5,pow(max(lit,0.),3.2))+acc*(.1+1.25*lit*lit);
  float fr=pow(max(1.-n.z,0.),2.6);c+=mix(uA,uHi,.45)*fr*(.1+.6*lit*lit);
  c+=uB*pow(max(dot(n,normalize(float3(.62,.72,.05))),0.),4.)*(.1+.75*fr);
  float2 s=rt(.62)*(n.xy-float2(-.4,-.5));c+=mix(uHi,float3(1),.6)*(.42*exp(-dot(s*float2(3.6,7.5),s*float2(3.6,7.5)))+.1*exp(-dot(s*2.,s*2.)));
  for(int k=0;k<5;k++){float4 m=uMoon[k];
   if(m.w>=.003){float4 g=uRing[0];if(k==1||k==3)g=uRing[1];if(k==2)g=uRing[2];
    float3 o=g.x*float3(cos(m.x),g.y*sin(m.x),sqrt(max(0.,1.-g.y*g.y))*sin(m.x));o.xy=rt(-g.z)*o.xy;float3 l=o/R-n;float dl=dot(l,l);
    c+=mix(uA,uHi,.7)*max(dot(n,normalize(l)),0.)/(.25+2.4*dl)*.62*m.w*smoothstep(.0,.02,m.y);}}
  c=1.-exp(-c*1.5);c=max(mix(float3(dot(c,float3(.3,.59,.11))),c,1.22),0.);col=mix(col,c,body);}
 col+=orbit(p,1.,aa);col+=(fract(sin(dot(xy,float2(12.9898,78.233)))*43758.5453)-.5)/255.;
 float a=max(body,clamp(max(col.r,max(col.g,col.b))*1.15,0.,1.));return half4(half3(min(max(col,0.),float3(a))),half(a));}
"""
