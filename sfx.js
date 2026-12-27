/* Общий звук приложения: реалистичные аудиофайлы из assets/sounds/
   с предзагрузкой, кэшем, общим volume и безопасным стартом после жеста. */
(function () {
    // Путь считаем от расположения самого sfx.js, чтобы он работал и из world2/
    var selfSrc = document.currentScript && document.currentScript.src;
    var BASE = selfSrc ? selfSrc.replace(/[^/]+$/, "") + "assets/sounds/" : "assets/sounds/";
    var FORMATS = ["ogg", "mp3", "webm"]; // порядок предпочтения (fallback)
    var MIME = {
        ogg: 'audio/ogg; codecs="vorbis"',
        mp3: 'audio/mpeg',
        webm: 'audio/webm; codecs="opus"'
    };
    var VOLUME = 0.82; // общий коэффициент громкости

    /* Имена из world2 и короткие алиасы → имена файлов. */
    var ALIAS = {
        click: "tap",
        plant: "plant", water: "water", harvest: "harvest", till: "till",
        sleep: "sleep", level: "level", egg: "egg", buy: "buy",
        buyErr: "buyErr", day: "day",
        pack_fail: "pack_fail"
    };

    var ctx = null;
    var master = null;
    var unlocked = false;
    var preferredExt = null;
    var rawCache = {};    // name -> {ext, attempt, buffer}
    var bufferCache = {}; // name -> AudioBuffer
    var loading = {};     // name -> Promise<ArrayBuffer>
    var decoding = {};    // name -> Promise<AudioBuffer>
    var htmlCache = {};   // name -> HTMLAudioElement (fallback без WebAudio / fetch)
    var wheelNodes = [];  // запланированные узлы текущей трещотки

    function supportsAudio() {
        return !!(window.AudioContext || window.webkitAudioContext);
    }

    function pickFormat() {
        if (preferredExt) return preferredExt;
        try {
            var a = document.createElement("audio");
            for (var i = 0; i < FORMATS.length; i++) {
                var ext = FORMATS[i];
                if (a.canPlayType && a.canPlayType(MIME[ext])) {
                    preferredExt = ext;
                    return ext;
                }
            }
        } catch (e) { /* старый браузер */ }
        preferredExt = "mp3";
        return preferredExt;
    }

    function ensureCtx() {
        if (!supportsAudio()) return null;
        try {
            if (!ctx) {
                var Ctx = window.AudioContext || window.webkitAudioContext;
                ctx = new Ctx();
                master = ctx.createGain();
                master.gain.value = VOLUME;
                master.connect(ctx.destination);
            }
            return ctx;
        } catch (e) { return null; }
    }

    function resumeCtx() {
        var ac = ensureCtx();
        if (ac && ac.state === "suspended") {
            try { ac.resume().catch(function () {}); } catch (e) {}
        }
        return ac;
    }

    function activationKnown() {
        try { return "userActivation" in navigator; } catch (e) { return false; }
    }

    function hasActivation() {
        try {
            return !!(navigator.userActivation && navigator.userActivation.hasBeenActive);
        } catch (e) { return false; }
    }

    function isGestureAllowed() {
        return unlocked || hasActivation();
    }

    /* Разогрев: из жеста (fromGesture=true) всегда разблокируем аудио, не
       опираясь на navigator.userActivation — в части WebView его нет, из-за
       чего звук ранее вообще не включался. Без жеста не создаём AudioContext,
       если браузер сообщает об отсутствии активации (нет предупреждений). */
    function warmup(fromGesture) {
        if (!fromGesture && activationKnown() && !hasActivation()) return null;
        unlocked = true;
        var ac = resumeCtx();
        // Декодируем то, что уже успело загрузиться до жеста
        for (var name in rawCache) {
            if (Object.prototype.hasOwnProperty.call(rawCache, name) && rawCache[name] && !bufferCache[name]) {
                decode(name, rawCache[name].attempt);
            }
        }
        return ac;
    }

    function formatOrder() {
        var first = pickFormat();
        var order = [first];
        for (var i = 0; i < FORMATS.length; i++) {
            if (FORMATS[i] !== first) order.push(FORMATS[i]);
        }
        return order;
    }

    /* Загрузка сырого файла в кэш без создания AudioContext (не блокирует UI). */
    function loadRaw(name, attempt) {
        var file = ALIAS[name] || name;
        if (rawCache[file]) return Promise.resolve(rawCache[file]);
        if (loading[file]) return loading[file];
        attempt = attempt || 0;
        var ext = formatOrder()[attempt];
        if (!ext) return Promise.resolve(null);

        loading[file] = fetch(BASE + file + "." + ext, { cache: "force-cache" })
            .then(function (r) {
                if (!r.ok) throw new Error("http " + r.status);
                return r.arrayBuffer();
            })
            .then(function (buf) {
                rawCache[file] = { ext: ext, attempt: attempt, buffer: buf };
                delete loading[file];
                if (ctx && unlocked) decode(file, attempt);
                return rawCache[file];
            })
            .catch(function () {
                delete loading[file];
                return loadRaw(name, attempt + 1);
            });
        return loading[file];
    }

    function decode(name, attempt) {
        var file = ALIAS[name] || name;
        if (bufferCache[file]) return Promise.resolve(bufferCache[file]);
        if (decoding[file]) return decoding[file];
        var ac = ensureCtx();
        var rec = rawCache[file];
        if (!ac || !rec) return Promise.resolve(null);
        attempt = rec.attempt == null ? (attempt || 0) : rec.attempt;
        decoding[file] = new Promise(function (resolve) {
            try {
                ac.decodeAudioData(rec.buffer.slice(0), function (buf) {
                    bufferCache[file] = buf;
                    delete decoding[file];
                    resolve(buf);
                }, function () {
                    delete decoding[file];
                    // формат не поддержан декодером — пробуем следующий
                    rawCache[file] = null;
                    loadRaw(name, attempt + 1).then(function (next) {
                        return next ? decode(file, attempt + 1) : null;
                    }).then(resolve);
                });
            } catch (e) {
                delete decoding[file];
                resolve(null);
            }
        });
        return decoding[file];
    }

    function getBuffer(name) {
        var file = ALIAS[name] || name;
        if (bufferCache[file]) return Promise.resolve(bufferCache[file]);
        return loadRaw(name).then(function (rec) {
            if (!rec || !unlocked) return null;
            return decode(file);
        });
    }

    /* Fallback для file://, браузеров без fetch/decodeAudioData и сбоев загрузки. */
    function playHtml(name) {
        var file = ALIAS[name] || name;
        var ext = (rawCache[file] && rawCache[file].ext) || pickFormat();
        var key = file + "." + ext;
        var el = htmlCache[key];
        if (!el) {
            el = new Audio();
            el.preload = "auto";
            el.src = BASE + key;
            htmlCache[key] = el;
        }
        try {
            el.pause();
            el.currentTime = 0;
            el.volume = VOLUME;
            var p = el.play();
            if (p && p.catch) p.catch(function () {});
        } catch (e) { /* тишина */ }
    }

    function playBuffer(buf, when, opts) {
        var ac = resumeCtx();
        if (!ac || !buf || !master) return null;
        opts = opts || {};
        try {
            var src = ac.createBufferSource();
            src.buffer = buf;
            src.playbackRate.value = opts.rate || 1;
            var g = ac.createGain();
            g.gain.value = opts.gain == null ? 1 : opts.gain;
            src.connect(g).connect(master);
            var t0 = Math.max(ac.currentTime, when == null ? ac.currentTime : when);
            src.start(t0);
            return src;
        } catch (e) { return null; }
    }

    function play(name, opts) {
        if (!name) return;
        if (!unlocked && hasActivation()) warmup();
        if (!isGestureAllowed()) return;
        var file = ALIAS[name] || name;
        opts = opts || {};
        var buf = bufferCache[file];
        if (buf) {
            playBuffer(buf, opts.when, {
                rate: opts.rate == null ? (0.97 + Math.random() * 0.06) : opts.rate,
                gain: opts.gain == null ? 1 : opts.gain
            });
            return;
        }
        getBuffer(file).then(function (b) {
            if (b) {
                playBuffer(b, opts.when, {
                    rate: opts.rate == null ? (0.97 + Math.random() * 0.06) : opts.rate,
                    gain: opts.gain == null ? 1 : opts.gain
                });
            } else {
                playHtml(file);
            }
        });
    }

    /* Решение кубической кривой Безье, как у CSS transition. */
    function bezierEase(x1, y1, x2, y2) {
        function curveX(t) {
            var u = 1 - t;
            return 3 * u * u * t * x1 + 3 * u * t * t * x2 + t * t * t;
        }
        function curveY(t) {
            var u = 1 - t;
            return 3 * u * u * t * y1 + 3 * u * t * t * y2 + t * t * t;
        }
        return function (x) {
            var lo = 0, hi = 1, t = x;
            for (var i = 0; i < 36; i++) {
                t = (lo + hi) / 2;
                if (curveX(t) < x) lo = t; else hi = t;
            }
            return curveY(t);
        };
    }

    function stopWheel() {
        for (var i = 0; i < wheelNodes.length; i++) {
            try { wheelNodes[i].stop(); } catch (e) {}
        }
        wheelNodes = [];
    }

    /* Синтез одного щелчка трещотки (как в исходной версии sfx.js). */
    function wheelClick(ac, t0, vol) {
        // шумовой щелчок: полосовой фильтр 2600 Гц, Q=9
        var len = Math.max(1, Math.floor(ac.sampleRate * 0.018));
        var nb = ac.createBuffer(1, len, ac.sampleRate);
        var nd = nb.getChannelData(0);
        for (var i = 0; i < len; i++) nd[i] = Math.random() * 2 - 1;
        var ns = ac.createBufferSource();
        ns.buffer = nb;
        var bp = ac.createBiquadFilter();
        bp.type = "bandpass";
        bp.frequency.value = 2600;
        bp.Q.value = 9;
        var ng = ac.createGain();
        ng.gain.setValueAtTime(Math.max(0.0002, vol), t0);
        ng.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.018);
        ns.connect(bp).connect(ng).connect(master);
        ns.start(t0);
        ns.stop(t0 + 0.02);

        // короткий «квадрат» 1800 Гц для механического оттенка
        var osc = ac.createOscillator();
        osc.type = "square";
        osc.frequency.setValueAtTime(1800, t0);
        var og = ac.createGain();
        og.gain.setValueAtTime(0.0001, t0);
        og.gain.exponentialRampToValueAtTime(Math.max(0.0002, vol * 0.5), t0 + 0.002);
        og.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.012);
        osc.connect(og).connect(master);
        osc.start(t0);
        osc.stop(t0 + 0.015);

        wheelNodes.push(ns, osc);
    }

    /* Трещотка колеса: щелчки идут ровно по кривой замедления CSS-вращения.
       ease — необязательный массив [x1,y1,x2,y2] для другого колеса (краш). */
    function wheel(durationMs, totalDeg, ease) {
        if (!unlocked && hasActivation()) warmup();
        if (!isGestureAllowed()) return;
        stopWheel();
        var ac = resumeCtx();
        if (!ac || !master) return;
        var total = Math.max(0.3, Math.min(12, (durationMs || 4000) / 1000));
        var deg = Math.max(360, totalDeg || 1900);
        var e = ease && ease.length === 4 ? ease : [0.1, 0.8, 0.1, 1];
        var curve = bezierEase(e[0], e[1], e[2], e[3]);
        var base = ac.currentTime; // старт в тот же момент, что и CSS transition

        function timeForAngle(angle) {
            var target = Math.min(1, angle / deg);
            var lo = 0, hi = 1;
            for (var i = 0; i < 32; i++) {
                var mid = (lo + hi) / 2;
                if (curve(mid) < target) lo = mid; else hi = mid;
            }
            return hi * total;
        }

        var step = 15;
        var lastT = 0;
        var minGap = 0.014;
        for (var a = step; a <= deg; a += step) {
            var t = timeForAngle(a);
            if (t >= total) break;
            if (t - lastT < minGap && t < total * 0.9) continue;
            lastT = t;
            var speed = 1 - t / total;
            var vol = 0.055 * (0.55 + 0.45 * speed);
            wheelClick(ac, base + t, vol);
        }
        if (lastT < total * 0.92) {
            wheelClick(ac, base + total * 0.965, 0.045);
        }
    }

    function preload(names) {
        (names || []).forEach(function (n) { loadRaw(n); });
    }

    var SFX = {
        play: play,
        wheel: wheel,
        openPack: function () { play("open_pack"); },
        warmup: warmup,
        preload: preload,
        stopWheel: stopWheel,
        setVolume: function (v) { VOLUME = Math.max(0, Math.min(1, v)); if (master) master.gain.value = VOLUME; }
    };

    window.Sfx = SFX;

    /* Разогрев на любом пользовательском жесте (capture — раньше обработчиков кнопок).
       Без once: повторный жест размораживает AudioContext, если его усыпил WebView. */
    var once = function () { warmup(true); };
    document.addEventListener("pointerdown", once, { capture: true, passive: true });
    document.addEventListener("touchstart", once, { capture: true, passive: true });
    document.addEventListener("touchend", once, { capture: true, passive: true });
    document.addEventListener("click", once, { capture: true, passive: true });
    document.addEventListener("keydown", once, { capture: true });

    /* Предзагрузка часто используемых звуков при старте, без блокировки UI. */
    var startLoad = function () {
        preload(["win", "lose", "coin", "tap", "open_pack", "pack_fail", "wheel_tick", "riser"]);
    };
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", startLoad, { once: true });
    } else {
        setTimeout(startLoad, 0);
    }
})();
