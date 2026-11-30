// مشغّل الصوت (Web Audio) — كل المسارات بتتحمّل في الذاكرة مرة واحدة وبتشتغل على ساعة واحدة:
// - تبديل اللحن (بيانو/وتريات/أكورديون) أو اللي تحته = فوري (مجرد تغيير مستوى صوت، من غير تحميل)
// - الكيبورد والنوتة بيمشوا على "الصوت اللي طالع من السماعة فعلًا" (بنطرح تأخير كارت الصوت)
// - التكرار A-B بيتعمل جوه محرك الصوت نفسه، فمفيش أي فاصل
// - السرعة: نسخ متجهزة على السيرفر (من غير ما الطبقة تتغير) وبتتحمّل مرة واحدة

const FADE = 0.012;                       // ثواني — يمنع "التكة" وقت التبديل

export class Player {
  constructor(urlFor) {
    this.urlFor = urlFor;                 // (name, rate) => url
    this.ctx = null;
    this.bufs = new Map();                // key "name@rate" → AudioBuffer
    this.pending = new Map();             // key → Promise
    this.tracks = { lead: null, bg: null };
    this.nodes = [];                      // [{src, gain, name}]
    this.rate = 1;
    this.duration = 0;
    this.pos = 0;                         // مكان الأغنية (بالثواني) وقت الإيقاف
    this.startCtx = 0;                    // وقت الـ ctx اللي البداية كانت عنده
    this.startPos = 0;
    this.playing = false;
    this.loop = null;                     // {a, b} بثواني الأغنية
    this.vol = 0.85;
    this.listeners = { play: [], pause: [], ended: [], loading: [] };
    this.gen = 0;                         // بيلغي أي طلب تبديل قديم لو اتغير الاختيار
    this.rateGen = 0;
  }

  on(ev, fn) { this.listeners[ev].push(fn); }
  emit(ev, a) { for (const fn of this.listeners[ev]) fn(a); }

  ensureCtx() {
    if (!this.ctx) {
      // نفس معدّل ملفات الصوت (44.1 كيلو) — من غير ما المتصفح يعيد تحويل كل ملف وقت التحميل
      try { this.ctx = new AudioContext({ latencyHint: "interactive", sampleRate: 44100 }); }
      catch { this.ctx = new AudioContext({ latencyHint: "interactive" }); }
      this.master = this.ctx.createGain();
      this.master.gain.value = this.vol;
      this.master.connect(this.ctx.destination);
    }
    return this.ctx;
  }

  // ------------------------------------------------------------ التحميل
  key(name, rate = this.rate) { return `${name}@${rate}`; }
  async load(name, rate = this.rate) {
    const k = this.key(name, rate);
    if (this.bufs.has(k)) return this.bufs.get(k);
    if (this.pending.has(k)) return this.pending.get(k);
    const p = (async () => {
      const ctx = this.ensureCtx();
      const r = await fetch(this.urlFor(name, rate));
      if (!r.ok) throw new Error("audio " + r.status);
      const fast = r.headers.get("X-Quality") === "fast";
      const buf = await ctx.decodeAudioData(await r.arrayBuffer());
      this.bufs.set(k, buf);
      if (fast) this.upgradeLater(name, rate);
      return buf;
    })();
    this.pending.set(k, p);
    try { return await p; } finally { this.pending.delete(k); }
  }
  // السرعة المتغيرة: أول نسخة سريعة، والنسخة الأنضف بتتجهز في الخلفية وبتتبدّل من غير ما الصوت يقف
  upgradeLater(name, rate, tries = 0) {
    setTimeout(async () => {
      const k = this.key(name, rate);
      if (!this.bufs.has(k) || tries > 40) return;
      try {
        const r = await fetch(this.urlFor(name, rate) + "&hq=1");
        if (r.status === 202) return this.upgradeLater(name, rate, tries + 1);
        if (!r.ok) return;
        const buf = await this.ctx.decodeAudioData(await r.arrayBuffer());
        if (!this.bufs.has(k)) return;
        this.bufs.set(k, buf);
        if (this.playing && rate === this.rate) {
          const n = this.nodes.find((x) => x.name === name);
          if (n) {
            const ctx = this.ctx, when = ctx.currentTime + 0.01;
            const nn = this.startOne(name, buf, this.currentTime + 0.01 * this.rate, when, true);
            try { n.gain.gain.setTargetAtTime(0, ctx.currentTime, FADE / 3); n.src.stop(ctx.currentTime + FADE + 0.01); } catch {}
            this.nodes = this.nodes.map((x) => (x === n ? nn : x));
          }
        }
      } catch {}
    }, tries ? 4000 : 6000);
  }
  has(name, rate = this.rate) { return this.bufs.has(this.key(name, rate)); }
  // تحميل في الخلفية واحد ورا التاني (عشان ما نتقلش على الجهاز)
  async preload(names, rate = this.rate) {
    for (const n of names) { try { await this.load(n, rate); } catch {} }
  }
  // نشيل اللي مش محتاجينه من الذاكرة (السرعات القديمة)
  dropRate(rate) { for (const k of [...this.bufs.keys()]) if (k.endsWith("@" + rate)) this.bufs.delete(k); }
  reset() { this.stopNodes(); this.bufs.clear(); this.pending.clear(); this.playing = false; this.pos = 0; this.loop = null; this.gen++; this.rateGen++; }

  // ------------------------------------------------------------ الساعة
  // مكان الأغنية اللي "بيتسمع دلوقتي" — للكيبورد والنوتة
  get audibleTime() {
    if (!this.playing || !this.ctx) return this.pos;
    let now = this.ctx.currentTime;
    const ts = this.ctx.getOutputTimestamp ? this.ctx.getOutputTimestamp() : null;
    if (ts && ts.contextTime > 0 && ts.performanceTime > 0) {
      // الوقت اللي العينة دي بتطلع فيه من السماعة فعلًا
      now = ts.contextTime + Math.max(0, performance.now() - ts.performanceTime) / 1000;
    } else {
      now -= (this.ctx.outputLatency || 0) + (this.ctx.baseLatency || 0);
    }
    return this.wrap(this.startPos + Math.max(0, now - this.startCtx) * this.rate);
  }
  // مكان التشغيل (من غير طرح التأخير) — للتحكم
  get currentTime() {
    if (!this.playing || !this.ctx) return this.pos;
    return this.wrap(this.startPos + Math.max(0, this.ctx.currentTime - this.startCtx) * this.rate);
  }
  set currentTime(t) { this.seek(t); }
  get paused() { return !this.playing; }
  wrap(t) {
    const L = this.loop;
    if (L && t >= L.b && L.b > L.a) t = L.a + ((t - L.a) % (L.b - L.a));
    return Math.min(t, this.duration || t);
  }

  // ------------------------------------------------------------ التشغيل
  stopNodes(fade = 0) {
    const ctx = this.ctx;
    for (const n of this.nodes) {
      try {
        if (fade && ctx) { n.gain.gain.setTargetAtTime(0, ctx.currentTime, fade / 3); n.src.stop(ctx.currentTime + fade + 0.01); }
        else n.src.stop();
      } catch {}
    }
    this.nodes = [];
  }
  startNodes(pos, when) {
    const ctx = this.ctx;
    const names = [this.tracks.lead, this.tracks.bg].filter(Boolean);
    for (const name of names) {
      const buf = this.bufs.get(this.key(name));
      if (!buf) continue;
      this.nodes.push(this.startOne(name, buf, pos, when, true));
    }
  }
  startOne(name, buf, pos, when, fadeIn) {
    const ctx = this.ctx;
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const gain = ctx.createGain();
    gain.gain.value = fadeIn ? 0 : 1;
    if (fadeIn) gain.gain.setTargetAtTime(1, when, FADE / 3);
    src.connect(gain).connect(this.master);
    if (this.loop && this.loop.b > this.loop.a) {
      src.loop = true; src.loopStart = this.loop.a / this.rate; src.loopEnd = this.loop.b / this.rate;
    }
    src.start(when, Math.max(0, pos / this.rate));
    src.onended = () => { if (this.nodes.length && this.nodes[0].src === src && this.playing && !this.loop) this.finish(); };
    return { src, gain, name };
  }
  finish() { this.stopNodes(); this.playing = false; this.pos = 0; this.emit("pause"); this.emit("ended"); }

  async play() {
    const ctx = this.ensureCtx();
    if (ctx.state !== "running") await ctx.resume();
    if (this.playing) return;
    await this.ready();
    if (this.playing) return;
    const when = ctx.currentTime + 0.02;
    this.startPos = this.pos >= this.duration - 0.05 ? 0 : this.pos;
    this.startCtx = when;
    this.startNodes(this.startPos, when);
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
    t = Math.max(0, Math.min(this.duration || 0, t));
    if (!this.playing) { this.pos = t; return; }
    const ctx = this.ctx, when = ctx.currentTime + 0.015;
    this.stopNodes(FADE);
    this.startPos = t; this.startCtx = when;
    this.startNodes(t, when);
  }
  // المسارات المطلوبة جاهزة؟ (لو لأ بنستنى تحميلها)
  async ready() {
    const names = [this.tracks.lead, this.tracks.bg].filter(Boolean);
    const miss = names.filter((n) => !this.has(n));
    if (miss.length) { this.emit("loading", true); try { await Promise.all(miss.map((n) => this.load(n))); } finally { this.emit("loading", false); } }
  }

  // تبديل اللحن أو اللي تحته — فوري لو المسار متحمّل (وبيتحمّل لو لأ، والقديم شغال لحد ما يجهز)
  async setTracks(lead, bg) {
    const gen = ++this.gen;
    const want = [lead, bg].filter(Boolean);
    const miss = want.filter((n) => !this.has(n));
    if (miss.length && this.playing) {
      this.emit("loading", true);
      try { await Promise.all(miss.map((n) => this.load(n))); } catch {} finally { this.emit("loading", false); }
      if (gen !== this.gen) return;
    }
    this.tracks = { lead, bg };
    if (!this.playing) return;
    const ctx = this.ctx, when = ctx.currentTime + 0.01, pos = this.currentTime;
    // نحافظ على نفس الساعة: المسار الجديد بيبدأ من نفس النقطة بالظبط
    const keep = [], drop = [];
    for (const n of this.nodes) (want.includes(n.name) ? keep : drop).push(n);
    for (const n of drop) { try { n.gain.gain.setTargetAtTime(0, ctx.currentTime, FADE / 3); n.src.stop(ctx.currentTime + FADE + 0.01); } catch {} }
    this.nodes = keep;
    for (const name of want) {
      if (keep.some((n) => n.name === name)) continue;
      const buf = this.bufs.get(this.key(name));
      if (buf) this.nodes.push(this.startOne(name, buf, pos + (when - ctx.currentTime) * this.rate, when, true));
    }
  }

  async setRate(rate) {
    if (rate === this.rate) return;
    const gen = ++this.rateGen;
    const want = [this.tracks.lead, this.tracks.bg].filter(Boolean);
    this.emit("loading", true);
    try { await Promise.all(want.map((n) => this.load(n, rate))); }
    finally { this.emit("loading", false); }
    if (gen !== this.rateGen) return;
    // لو المسارات اتغيرت وقت التحميل، نحمّل الجديد كمان بنفس السرعة
    const now = [this.tracks.lead, this.tracks.bg].filter(Boolean);
    await Promise.all(now.filter((n) => !this.has(n, rate)).map((n) => this.load(n, rate)));
    if (gen !== this.rateGen) return;
    // المكان بعد ما التحميل خلص (الأغنية فضلت شغالة وقت التجهيز)
    const wasPlaying = this.playing, t = this.currentTime, old = this.rate;
    if (wasPlaying) this.stopNodes(FADE);
    this.rate = rate; this.pos = t; this.playing = false;
    if (wasPlaying) await this.play();
    if (old !== 1) this.dropRate(old);       // بنسيب السرعة العادية دايمًا في الذاكرة
  }

  setLoop(a, b) {
    this.loop = a !== null && b !== null && b > a ? { a, b } : null;
    if (this.playing) this.seek(this.currentTime);
  }
  set volume(v) { this.vol = v; if (this.master) this.master.gain.setTargetAtTime(v, this.ctx.currentTime, 0.01); }
  get volume() { return this.vol; }
}
