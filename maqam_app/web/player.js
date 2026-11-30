// مشغّل الصوت (Web Audio) — المسارات بتتحمّل في الذاكرة وبتشتغل كلها على ساعة واحدة:
// - تبديل اللحن (بيانو/وتريات/أكورديون) أو اللي تحته = فوري (المسار متحمّل خلاص، مجرد تبديل)
// - الكيبورد والنوتة بيمشوا على "الصوت اللي طالع من السماعة فعلًا" (getOutputTimestamp)
// - التكرار A-B جوه محرك الصوت نفسه، فمفيش أي فاصل
// - السرعة: نسخ متجهزة على السيرفر (من غير ما الطبقة تتغير)
// - الذاكرة محدودة: الأغاني الطويلة جدًا (طرب ساعة) بتتحمّل بنسخة أخف (mono 32 كيلو) والمختار بس
//
// التصميم: this.tracks = اختيار المستخدم دايمًا. sync() بيخلّي اللي شغال فعلًا = الاختيار ده
// بالسرعة الحالية (بيحمّل الناقص، وبيبدّل من غير ما الساعة تتحرك).

const FADE = 0.012;                       // ثواني — يمنع "التكة" وقت التبديل
const BUDGET = 700e6;                     // أقصى ذاكرة للمسارات اللي مش شغالة (بايت)
const LONG_SONG = 20 * 60;                // أطول من كده: نسخة أخف
const LEAD_GAIN = 0.9, BG_GAIN_WITH_LEAD = 0.62;

export class Player {
  constructor(urlFor) {
    this.urlFor = urlFor;                 // (name, rate, lite) => url
    this.ctx = null;
    this.lite = false;
    this.bufs = new Map();                // key "name@rate" → AudioBuffer
    this.used = new Map();                // key → آخر استخدام
    this.pending = new Map();             // key → Promise
    this.failed = new Set();              // مسارات فشلت للأغنية دي (ما نعيدش كل شوية)
    this.tracks = { lead: null, bg: null };
    this.nodes = [];                      // [{src, gain, name}]
    this.rate = 1;
    this.targetRate = 1;
    this.duration = 0;
    this.pos = 0;
    this.startCtx = 0;
    this.startPos = 0;
    this.playing = false;
    this.loop = null;                     // {a, b} بثواني الأغنية
    this.vol = 0.85;
    this.listeners = { play: [], pause: [], ended: [], loading: [], error: [] };
    this.syncGen = 0;
    this.rateGen = 0;
    this.song = 0;
    this.busy = 0;                        // عدد عمليات التحميل الشغالة (للمؤشر)
  }

  on(ev, fn) { this.listeners[ev].push(fn); }
  emit(ev, a) { for (const fn of this.listeners[ev]) fn(a); }
  async busyWhile(p) {
    if (this.busy++ === 0) this.emit("loading", true);
    try { return await p; } finally { if (--this.busy === 0) this.emit("loading", false); }
  }

  ensureCtx() {
    const want = this.lite ? 32000 : 44100;
    if (this.ctx && this.ctx.sampleRate !== want) { try { this.ctx.close(); } catch {} this.ctx = null; }
    if (!this.ctx) {
      // نفس معدّل ملفات الصوت — من غير ما المتصفح يعيد تحويل كل ملف وقت التحميل
      try { this.ctx = new AudioContext({ latencyHint: "interactive", sampleRate: want }); }
      catch { this.ctx = new AudioContext({ latencyHint: "interactive" }); }
      // ليميتر خفيف في الآخر: اللحن فوق الأغنية عمره ما يقطّع
      this.limiter = this.ctx.createDynamicsCompressor();
      this.limiter.threshold.value = -3; this.limiter.knee.value = 3; this.limiter.ratio.value = 20;
      this.limiter.attack.value = 0.003; this.limiter.release.value = 0.12;
      this.master = this.ctx.createGain();
      this.master.gain.value = this.vol;
      this.master.connect(this.limiter).connect(this.ctx.destination);
    }
    return this.ctx;
  }

  // ------------------------------------------------------------ أغنية جديدة
  reset(duration) {
    this.stopNodes();
    const was = this.playing;
    this.bufs.clear(); this.used.clear(); this.pending.clear(); this.failed.clear();
    this.playing = false; this.pos = 0; this.loop = null; this.rate = this.targetRate = 1;
    this.syncGen++; this.rateGen++; this.song++;
    this.duration = duration || 0;
    this.lite = this.duration > LONG_SONG;
    if (was) this.emit("pause");
  }

  // ------------------------------------------------------------ التحميل
  key(name, rate = this.rate) { return `${name}@${rate}`; }
  bytes(buf) { return buf.length * buf.numberOfChannels * 4; }
  memUsed() { let s = 0; for (const b of this.bufs.values()) s += this.bytes(b); return s; }
  estimate(name) {
    const ch = this.lite || /^(lead_|band_)/.test(name) ? 1 : 2;
    return (this.duration || 0) * (this.lite ? 32000 : 44100) * 4 * ch;
  }
  wanted() { return [this.tracks.lead, this.tracks.bg].filter(Boolean); }
  protectedKeys() {
    const k = new Set(this.pending.keys());
    for (const n of this.wanted()) { k.add(this.key(n, this.rate)); k.add(this.key(n, this.targetRate)); }
    for (const n of this.nodes) k.add(this.key(n.name, this.rate));
    return k;
  }
  // نشيل الأقدم استخدامًا (غير الشغال والمطلوب) لحد ما يبقى فيه مكان
  evict(need = 0) {
    const keep = this.protectedKeys();
    const order = [...this.bufs.keys()].filter((k) => !keep.has(k))
      .sort((a, b) => (this.used.get(a) || 0) - (this.used.get(b) || 0));
    while (order.length && this.memUsed() + need > BUDGET) { const k = order.shift(); this.bufs.delete(k); this.used.delete(k); }
  }
  async load(name, rate = this.rate) {
    const k = this.key(name, rate);
    if (this.bufs.has(k)) { this.used.set(k, performance.now()); return this.bufs.get(k); }
    if (this.failed.has(k)) throw new Error("failed");
    if (this.pending.has(k)) return this.pending.get(k);
    const song = this.song;
    const p = (async () => {
      const ctx = this.ensureCtx();
      const r = await fetch(this.urlFor(name, rate, this.lite));
      if (!r.ok) throw new Error("audio " + r.status);
      const fast = r.headers.get("X-Quality") === "fast";
      const data = await r.arrayBuffer();
      if (song !== this.song) throw new Error("old song");
      this.evict(this.estimate(name));
      const buf = await ctx.decodeAudioData(data);
      if (song !== this.song) throw new Error("old song");
      this.bufs.set(k, buf); this.used.set(k, performance.now());
      if (fast) this.upgradeLater(name, rate, song);
      return buf;
    })();
    this.pending.set(k, p);
    try { return await p; }
    catch (e) { if (song === this.song && !/old song/.test(String(e))) this.failed.add(k); throw e; }
    finally { if (this.pending.get(k) === p) this.pending.delete(k); }
  }
  has(name, rate = this.rate) { return this.bufs.has(this.key(name, rate)); }
  // تحميل في الخلفية واحد ورا التاني — force: المسارات المختارة (من غير حد الذاكرة)
  async preload(names, force = false) {
    const song = this.song;
    for (const n of names) {
      if (song !== this.song) return;
      if (!force && !this.has(n) && this.memUsed() + this.estimate(n) > BUDGET) continue;
      try { await this.load(n); } catch {}
    }
  }
  // السرعة المتغيرة: أول نسخة سريعة، والنسخة الأنضف بتتجهز في الخلفية وبتتبدّل من غير ما الصوت يقف
  upgradeLater(name, rate, song, tries = 0) {
    setTimeout(async () => {
      const k = this.key(name, rate);
      if (song !== this.song || !this.bufs.has(k) || tries > 90) return;
      try {
        const r = await fetch(this.urlFor(name, rate, this.lite) + "&hq=1");
        if (r.status === 202) return this.upgradeLater(name, rate, song, tries + 1);
        if (!r.ok || r.headers.get("X-Quality") !== "hq") return;
        const buf = await this.ctx.decodeAudioData(await r.arrayBuffer());
        if (song !== this.song || !this.bufs.has(k)) return;
        this.bufs.set(k, buf); this.used.set(k, performance.now());
        if (this.playing && rate === this.rate) {
          const n = this.nodes.find((x) => x.name === name);
          if (n) {
            const when = this.ctx.currentTime + 0.01;
            const nn = this.startOne(name, buf, this.posAt(when), when);
            this.fadeOut(n);
            this.nodes = this.nodes.map((x) => (x === n ? nn : x));
          }
        }
      } catch {}
    }, tries ? 4000 : 6000);
  }

  // ------------------------------------------------------------ الساعة
  posAt(ctxTime) { return this.wrap(this.startPos + Math.max(0, ctxTime - this.startCtx) * this.rate); }
  // مكان الأغنية اللي "بيتسمع دلوقتي" — للكيبورد والنوتة والـ A-B
  get audibleTime() {
    if (!this.playing || !this.ctx) return this.pos;
    let now = this.ctx.currentTime;
    const ts = this.ctx.getOutputTimestamp ? this.ctx.getOutputTimestamp() : null;
    if (ts && ts.contextTime > 0 && ts.performanceTime > 0) {
      // contextTime هنا = العينة اللي طالعة من السماعة دلوقتي (المتصفح طارح تأخير كارت الصوت)
      now = ts.contextTime + Math.max(0, performance.now() - ts.performanceTime) / 1000;
    } else {
      now -= (this.ctx.outputLatency || 0) + (this.ctx.baseLatency || 0);
    }
    return this.posAt(now);
  }
  get currentTime() { return !this.playing || !this.ctx ? this.pos : this.posAt(this.ctx.currentTime); }
  set currentTime(t) { this.seek(t); }
  get paused() { return !this.playing; }
  wrap(t) {
    const L = this.loop;
    if (L && t >= L.b) t = L.a + ((t - L.a) % (L.b - L.a));
    return Math.min(t, this.duration || t);
  }
  clampToLoop(t) {
    const L = this.loop;
    return L && (t < L.a || t >= L.b) ? L.a : t;
  }

  // ------------------------------------------------------------ العُقد (الأصوات الشغالة)
  bgGain() { return this.nodes.some((n) => n.name.startsWith("lead_")) ? BG_GAIN_WITH_LEAD : 1; }
  fixGains() {
    const g = this.bgGain();
    for (const n of this.nodes) n.gain.gain.setTargetAtTime(n.name.startsWith("lead_") ? LEAD_GAIN : g, this.ctx.currentTime, FADE / 3);
  }
  fadeOut(n) {
    const ctx = this.ctx;
    try {
      n.src.onended = null;
      n.gain.gain.cancelScheduledValues(ctx.currentTime);
      n.gain.gain.setTargetAtTime(0, ctx.currentTime, FADE / 3);
      n.src.stop(ctx.currentTime + FADE + 0.02);
    } catch {}
  }
  stopNodes(fade = 0) {
    for (const n of this.nodes) {
      if (fade && this.ctx) this.fadeOut(n);
      else { try { n.src.onended = null; n.src.stop(); } catch {} }
    }
    this.nodes = [];
  }
  startOne(name, buf, pos, when) {
    const src = this.ctx.createBufferSource();
    src.buffer = buf;
    const gain = this.ctx.createGain();
    gain.gain.value = 0;
    src.connect(gain).connect(this.master);
    if (this.loop) { src.loop = true; src.loopStart = this.loop.a / this.rate; src.loopEnd = this.loop.b / this.rate; }
    src.start(when, Math.max(0, pos / this.rate));
    const node = { src, gain, name };
    src.onended = () => {
      // انتهاء طبيعي (مش إيقاف مننا): لما آخر مسار شغال يخلص
      if (!this.playing || this.loop || !this.nodes.includes(node)) return;
      this.nodes = this.nodes.filter((x) => x !== node);
      if (!this.nodes.length) this.finish();
    };
    return node;
  }
  // اللي شغال = المطلوب، بالسرعة الحالية، من نفس النقطة بالظبط
  swapNodes() {
    const ctx = this.ctx, when = ctx.currentTime + 0.01, pos = this.posAt(when);
    const want = this.wanted(), keep = [];
    for (const n of this.nodes) {
      if (want.includes(n.name) && n.src.buffer === this.bufs.get(this.key(n.name))) keep.push(n);
      else this.fadeOut(n);
    }
    this.nodes = keep;
    for (const name of want) {
      if (keep.some((n) => n.name === name)) continue;
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, pos, when));
    }
    this.fixGains();
  }
  finish() { this.stopNodes(); this.playing = false; this.pos = 0; this.emit("pause"); this.emit("ended"); }
  stopEmpty() {
    // مفيش ولا مسار اتحمّل: نوقف بجد (من غير ساعة شغالة على الفاضي)
    if (this.playing && !this.nodes.length) { this.pos = this.currentTime; this.playing = false; this.emit("pause"); this.emit("error", "مقدرتش أحمّل الصوت ده"); }
  }

  // نحمّل الناقص من الاختيار الحالي بالسرعة الحالية (مسار فاشل مايوقفش الباقي)
  async loadWanted() {
    const song = this.song;
    for (let i = 0; i < 3; i++) {
      const rate = this.rate;
      const miss = this.wanted().filter((n) => !this.has(n, rate) && !this.failed.has(this.key(n, rate)));
      if (!miss.length) return;
      const rs = await this.busyWhile(Promise.allSettled(miss.map((n) => this.load(n, rate))));
      if (song !== this.song) return;
      if (rs.some((r) => r.status === "rejected" && !/old song/.test(String(r.reason)))) this.emit("error", "مسار صوت ناقص — هشغّل الباقي");
    }
  }

  // ------------------------------------------------------------ التحكم
  async play() {
    const ctx = this.ensureCtx();
    if (ctx.state !== "running") await ctx.resume();
    if (this.playing) return;
    const song = this.song;
    await this.loadWanted();
    if (song !== this.song || this.playing) return;      // أغنية تانية اتفتحت وقت التحميل
    const when = ctx.currentTime + 0.02;
    const p = this.pos >= this.duration - 0.05 ? 0 : this.pos;
    this.startPos = this.clampToLoop(p);
    this.startCtx = when;
    for (const name of this.wanted()) {
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, this.startPos, when));
    }
    if (!this.nodes.length) { this.emit("error", "مقدرتش أحمّل الصوت ده"); return; }
    this.fixGains();
    this.playing = true;
    this.emit("play");
  }
  pause() {
    if (!this.playing) return;
    this.pos = this.currentTime;
    this.stopNodes(FADE);
    this.playing = false;
    this.emit("pause");
  }
  seek(t) {
    t = this.clampToLoop(Math.max(0, Math.min(this.duration || 0, t)));
    if (!this.playing) { this.pos = t; return; }
    const when = this.ctx.currentTime + 0.015;
    this.stopNodes(FADE);
    this.startPos = t; this.startCtx = when;
    for (const name of this.wanted()) {
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, t, when));
    }
    this.fixGains();
    this.stopEmpty();
  }

  // تبديل اللحن أو اللي تحته — فوري لو متحمّل؛ لو لأ القديم يفضل شغال لحد ما الجديد يجهز
  async setTracks(lead, bg) {
    this.tracks = { lead, bg };
    const gen = ++this.syncGen;
    await this.loadWanted();
    if (gen !== this.syncGen || !this.playing) return;
    this.swapNodes();
    this.evict(0);                       // المسار القديم اللي اتشال ممكن يطلع من الذاكرة لو مفيش مكان
    this.stopEmpty();
  }

  async setRate(rate) {
    this.targetRate = rate;
    const gen = ++this.rateGen;
    if (rate === this.rate) return true;
    try {
      // نفضّي مكان الأول (السرعات القديمة) قبل ما نحمّل الجديد
      this.evict(this.wanted().reduce((s, n) => s + this.estimate(n), 0));
      for (let i = 0; i < 3; i++) {
        const miss = this.wanted().filter((n) => !this.has(n, rate));
        if (!miss.length) break;
        await this.busyWhile(Promise.all(miss.map((n) => this.load(n, rate))));
        if (gen !== this.rateGen) return false;
      }
    } catch (e) {
      if (gen === this.rateGen) { this.targetRate = this.rate; this.emit("error", "مقدرتش أجهّز السرعة دي"); }
      return false;
    }
    if (gen !== this.rateGen) return false;
    const old = this.rate;
    if (this.playing) {
      // نفس النقطة في الأغنية، بالسرعة الجديدة — من غير ما نوقف
      const t = this.currentTime, when = this.ctx.currentTime + 0.015;
      this.stopNodes(FADE);
      this.rate = rate; this.startPos = this.clampToLoop(t); this.startCtx = when;
      for (const name of this.wanted()) {
        const buf = this.bufs.get(this.key(name));
        if (buf) this.nodes.push(this.startOne(name, buf, this.startPos, when));
      }
      this.fixGains();
      this.stopEmpty();
    } else {
      this.rate = rate;
    }
    // السرعة القديمة تطلع من الذاكرة (العادية بتفضل لو فيه مكان)
    if (old !== 1 && old !== this.rate && old !== this.targetRate) {
      for (const k of [...this.bufs.keys()]) if (k.endsWith("@" + old)) { this.bufs.delete(k); this.used.delete(k); }
    }
    this.evict(0);
    return true;
  }

  setLoop(a, b) {
    const t = this.currentTime;                 // قبل ما التكرار يتغير
    if (a !== null && b !== null) b = Math.min(b, (this.duration || b) - 0.1);
    this.loop = a !== null && b !== null && b > a ? { a, b } : null;
    if (this.playing) this.seek(t);
    else this.pos = this.clampToLoop(t);
  }
  set volume(v) { this.vol = v; if (this.master) this.master.gain.setTargetAtTime(v, this.ctx.currentTime, 0.01); }
  get volume() { return this.vol; }
}
