// مشغّل الصوت (Web Audio) — المسارات بتتحمّل في الذاكرة وبتشتغل كلها على ساعة واحدة:
// - تبديل اللحن (بيانو/وتريات/أكورديون) أو اللي تحته = فوري (المسار متحمّل خلاص، مجرد تبديل)
// - الكيبورد والنوتة بيمشوا على "الصوت اللي طالع من السماعة فعلًا" (getOutputTimestamp)
// - التكرار A-B جوه محرك الصوت نفسه، فمفيش أي فاصل
// - السرعة: نسخ متجهزة على السيرفر (من غير ما الطبقة تتغير)
// - الذاكرة محدودة: الأغاني الطويلة جدًا بتحمّل المسارات المختارة بس

const FADE = 0.012;                       // ثواني — يمنع "التكة" وقت التبديل
const BUDGET = 700e6;                     // أقصى ذاكرة للصوت المتحمّل (بايت)
const LEAD_GAIN = 0.9, BG_GAIN_WITH_LEAD = 0.62;

export class Player {
  constructor(urlFor) {
    this.urlFor = urlFor;                 // (name, rate) => url
    this.ctx = null;
    this.bufs = new Map();                // key "name@rate" → AudioBuffer
    this.used = new Map();                // key → آخر استخدام (عشان نشيل الأقدم لو الذاكرة اتملت)
    this.pending = new Map();             // key → Promise
    this.tracks = { lead: null, bg: null };
    this.nodes = [];                      // [{src, gain, name}]
    this.rate = 1;
    this.targetRate = 1;
    this.duration = 0;
    this.pos = 0;                         // مكان الأغنية (بالثواني) وقت الإيقاف
    this.startCtx = 0;                    // وقت الـ ctx اللي البداية كانت عنده
    this.startPos = 0;
    this.playing = false;
    this.loop = null;                     // {a, b} بثواني الأغنية
    this.vol = 0.85;
    this.listeners = { play: [], pause: [], ended: [], loading: [], error: [] };
    this.gen = 0;                         // بيلغي أي طلب تبديل قديم لو اتغير الاختيار
    this.rateGen = 0;
    this.song = 0;                        // بيتغير مع كل أغنية — أي تحميل قديم بيترمي
  }

  on(ev, fn) { this.listeners[ev].push(fn); }
  emit(ev, a) { for (const fn of this.listeners[ev]) fn(a); }

  ensureCtx() {
    if (!this.ctx) {
      // نفس معدّل ملفات الصوت (44.1 كيلو) — من غير ما المتصفح يعيد تحويل كل ملف وقت التحميل
      try { this.ctx = new AudioContext({ latencyHint: "interactive", sampleRate: 44100 }); }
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

  // ------------------------------------------------------------ التحميل
  key(name, rate = this.rate) { return `${name}@${rate}`; }
  bytes(buf) { return buf.length * buf.numberOfChannels * 4; }
  memUsed() { let s = 0; for (const b of this.bufs.values()) s += this.bytes(b); return s; }
  estimate(channels = 2) { return (this.duration || 0) * 44100 * 4 * channels; }
  wanted() { return [this.tracks.lead, this.tracks.bg].filter(Boolean); }
  // نشيل الأقدم استخدامًا (غير المسارات اللي شغالة) لحد ما يبقى فيه مكان
  evict(need) {
    const keep = new Set(this.wanted().map((n) => this.key(n)));
    const order = [...this.bufs.keys()].filter((k) => !keep.has(k))
      .sort((a, b) => (this.used.get(a) || 0) - (this.used.get(b) || 0));
    while (this.memUsed() + need > BUDGET && order.length) { const k = order.shift(); this.bufs.delete(k); this.used.delete(k); }
  }
  async load(name, rate = this.rate) {
    const k = this.key(name, rate);
    if (this.bufs.has(k)) { this.used.set(k, performance.now()); return this.bufs.get(k); }
    if (this.pending.has(k)) return this.pending.get(k);
    const song = this.song;
    const p = (async () => {
      const ctx = this.ensureCtx();
      const r = await fetch(this.urlFor(name, rate));
      if (!r.ok) throw new Error("audio " + r.status);
      const fast = r.headers.get("X-Quality") === "fast";
      const data = await r.arrayBuffer();
      if (song !== this.song) throw new Error("old song");
      this.evict(data.byteLength * 2);           // WAV 16 بت → float 32 بت = ضعف الحجم تقريبًا
      const buf = await ctx.decodeAudioData(data);
      if (song !== this.song) throw new Error("old song");
      this.bufs.set(k, buf); this.used.set(k, performance.now());
      if (fast) this.upgradeLater(name, rate, song);
      return buf;
    })();
    this.pending.set(k, p);
    try { return await p; } finally { if (this.pending.get(k) === p) this.pending.delete(k); }
  }
  has(name, rate = this.rate) { return this.bufs.has(this.key(name, rate)); }
  // تحميل في الخلفية واحد ورا التاني — وبس لو فيه مكان في الذاكرة (الأغاني الطويلة جدًا: المختار بس)
  async preload(names, rate = this.rate) {
    const song = this.song;
    for (const n of names) {
      if (song !== this.song) return;
      const ch = /^(lead_|band_)/.test(n) ? 1 : 2;
      if (!this.has(n, rate) && this.memUsed() + this.estimate(ch) > BUDGET) continue;
      try { await this.load(n, rate); } catch {}
    }
  }
  // السرعة المتغيرة: أول نسخة سريعة، والنسخة الأنضف بتتجهز في الخلفية وبتتبدّل من غير ما الصوت يقف
  upgradeLater(name, rate, song, tries = 0) {
    setTimeout(async () => {
      const k = this.key(name, rate);
      if (song !== this.song || !this.bufs.has(k) || tries > 40) return;
      try {
        const r = await fetch(this.urlFor(name, rate) + "&hq=1");
        if (r.status === 202) return this.upgradeLater(name, rate, song, tries + 1);
        if (!r.ok || r.headers.get("X-Quality") !== "hq") return;
        const buf = await this.ctx.decodeAudioData(await r.arrayBuffer());
        if (song !== this.song || !this.bufs.has(k)) return;
        this.bufs.set(k, buf);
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
  reset() {
    this.stopNodes(); this.bufs.clear(); this.used.clear(); this.pending.clear();
    const was = this.playing;
    this.playing = false; this.pos = 0; this.loop = null; this.rate = this.targetRate = 1;
    this.gen++; this.rateGen++; this.song++;
    if (was) this.emit("pause");
  }

  // ------------------------------------------------------------ الساعة
  // مكان الأغنية في لحظة معينة من ساعة الصوت
  posAt(ctxTime) { return this.wrap(this.startPos + Math.max(0, ctxTime - this.startCtx) * this.rate); }
  // مكان الأغنية اللي "بيتسمع دلوقتي" — للكيبورد والنوتة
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
  // مكان التشغيل (من غير طرح التأخير) — للتحكم
  get currentTime() { return !this.playing || !this.ctx ? this.pos : this.posAt(this.ctx.currentTime); }
  set currentTime(t) { this.seek(t); }
  get paused() { return !this.playing; }
  wrap(t) {
    const L = this.loop;
    if (L && t >= L.b) t = L.a + ((t - L.a) % (L.b - L.a));
    return Math.min(t, this.duration || t);
  }
  // لو التكرار شغال، أي مكان بره المقطع بيرجع لأوله (الصوت والكيبورد يفضلوا مع بعض)
  clampToLoop(t) {
    const L = this.loop;
    return L && (t < L.a || t >= L.b) ? L.a : t;
  }

  // ------------------------------------------------------------ التشغيل
  gainFor(name) {
    if (name.startsWith("lead_")) return LEAD_GAIN;
    return this.tracks.lead ? BG_GAIN_WITH_LEAD : 1;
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
  startNodes(pos, when) {
    for (const name of this.wanted()) {
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, pos, when));
    }
  }
  startOne(name, buf, pos, when) {
    const ctx = this.ctx;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const gain = ctx.createGain();
    gain.gain.value = 0;
    gain.gain.setTargetAtTime(this.gainFor(name), when, FADE / 3);
    src.connect(gain).connect(this.master);
    if (this.loop) { src.loop = true; src.loopStart = this.loop.a / this.rate; src.loopEnd = this.loop.b / this.rate; }
    src.start(when, Math.max(0, pos / this.rate));
    const node = { src, gain, name };
    src.onended = () => {
      // انتهاء طبيعي للأغنية (مش إيقاف مننا): لما آخر مسار شغال يخلص
      if (!this.playing || this.loop || !this.nodes.includes(node)) return;
      this.nodes = this.nodes.filter((x) => x !== node);
      if (!this.nodes.length) this.finish();
    };
    return node;
  }
  finish() { this.stopNodes(); this.playing = false; this.pos = 0; this.emit("pause"); this.emit("ended"); }

  async play() {
    const ctx = this.ensureCtx();
    if (ctx.state !== "running") await ctx.resume();
    if (this.playing) return;
    // نستنى المسارات المختارة (ولو الاختيار اتغير وقت الانتظار، نحمّل الجديد كمان)
    for (let i = 0; i < 3; i++) { await this.ready(); if (this.wanted().every((n) => this.has(n))) break; }
    if (this.playing) return;
    const when = ctx.currentTime + 0.02;
    const p = this.pos >= this.duration - 0.05 ? 0 : this.pos;
    this.startPos = this.clampToLoop(p);
    this.startCtx = when;
    this.startNodes(this.startPos, when);
    if (!this.nodes.length) { this.emit("error", "مفيش صوت متاح للأغنية دي"); return; }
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
    this.startNodes(t, when);
  }
  // المسارات المطلوبة جاهزة؟ (لو لأ بنحمّلها — ومسار واحد ناقص مايوقفش الباقي)
  async ready() {
    const miss = this.wanted().filter((n) => !this.has(n));
    if (!miss.length) return;
    this.emit("loading", true);
    try {
      const rs = await Promise.allSettled(miss.map((n) => this.load(n)));
      if (rs.some((r) => r.status === "rejected" && !/old song/.test(String(r.reason)))) this.emit("error", "مسار صوت ناقص — هشغّل الباقي");
    } finally { this.emit("loading", false); }
  }

  // تبديل اللحن أو اللي تحته — فوري لو المسار متحمّل (وبيتحمّل لو لأ، والقديم شغال لحد ما يجهز)
  async setTracks(lead, bg) {
    const gen = ++this.gen;
    const prev = this.tracks;
    this.tracks = { lead, bg };
    if (this.playing && this.wanted().some((n) => !this.has(n))) {
      // القديم يفضل شغال لحد ما الجديد يجهز
      this.tracks = prev;
      const want = [lead, bg].filter(Boolean);
      this.emit("loading", true);
      try { await Promise.allSettled(want.filter((n) => !this.has(n)).map((n) => this.load(n))); }
      finally { this.emit("loading", false); }
      if (gen !== this.gen) return;
      this.tracks = { lead, bg };
    }
    if (!this.playing) return;
    const ctx = this.ctx, when = ctx.currentTime + 0.01, pos = this.posAt(when);
    const want = this.wanted(), keep = [];
    for (const n of this.nodes) {
      if (want.includes(n.name) && n.src.buffer === this.bufs.get(this.key(n.name))) {
        n.gain.gain.setTargetAtTime(this.gainFor(n.name), ctx.currentTime, FADE / 3);   // الخلفية بتوطى لو فيه لحن
        keep.push(n);
      } else this.fadeOut(n);
    }
    this.nodes = keep;
    for (const name of want) {
      if (keep.some((n) => n.name === name)) continue;
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, pos, when));
    }
    if (!this.nodes.length) this.emit("error", "مقدرتش أحمّل المسار ده");
  }

  async setRate(rate) {
    this.targetRate = rate;
    const gen = ++this.rateGen;
    if (rate === this.rate) return true;
    this.emit("loading", true);
    try {
      // المسارات الحالية بالسرعة الجديدة (ولو اتغيرت وقت التحميل، نحمّل الجديد كمان)
      for (let i = 0; i < 3; i++) {
        const miss = this.wanted().filter((n) => !this.has(n, rate));
        if (!miss.length) break;
        await Promise.all(miss.map((n) => this.load(n, rate)));
        if (gen !== this.rateGen) return false;
      }
    } catch (e) {
      if (gen === this.rateGen) { this.targetRate = this.rate; this.emit("error", "مقدرتش أجهّز السرعة دي"); }
      return false;
    } finally { this.emit("loading", false); }
    if (gen !== this.rateGen) return false;
    // المكان بعد ما التحميل خلص (الأغنية فضلت شغالة وقت التجهيز)
    const wasPlaying = this.playing, t = this.currentTime, old = this.rate;
    if (wasPlaying) this.stopNodes(FADE);
    this.rate = rate; this.pos = t; this.playing = false;
    if (wasPlaying) await this.play();
    if (old !== 1) for (const k of [...this.bufs.keys()]) if (k.endsWith("@" + old)) { this.bufs.delete(k); this.used.delete(k); }
    return true;
  }

  setLoop(a, b) {
    const t = this.currentTime;                 // قبل ما التكرار يتغير
    this.loop = a !== null && b !== null && b > a ? { a, b } : null;
    if (this.playing) this.seek(t);
    else this.pos = this.clampToLoop(t);
  }
  set volume(v) { this.vol = v; if (this.master) this.master.gain.setTargetAtTime(v, this.ctx.currentTime, 0.01); }
  get volume() { return this.vol; }
}
