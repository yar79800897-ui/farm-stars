/* Общий звук приложения: короткие синтезированные эффекты без файлов. */
(function () {
    var ctx = null;

    function audio() {
        var Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) return null;
        if (!ctx) {
            try { ctx = new Ctx(); } catch (e) { ctx = null; }
        }
        if (ctx && ctx.state === "suspended") ctx.resume();
        return ctx;
    }

    function tone(freq, dur, opts) {
        var ac = audio();
        if (!ac) return;
        opts = opts || {};
        var t0 = ac.currentTime + (opts.delay || 0);
        var osc = ac.createOscillator();
        var gain = ac.createGain();
        osc.type = opts.type || "sine";
        osc.frequency.setValueAtTime(freq, t0);
        if (opts.slideTo) osc.frequency.exponentialRampToValueAtTime(Math.max(20, opts.slideTo), t0 + dur);

        var node = osc;
        if (opts.lowpass) {
            var lp = ac.createBiquadFilter();
            lp.type = "lowpass";
            lp.frequency.value = opts.lowpass;
            osc.connect(lp);
            node = lp;
        }

        var vol = opts.vol == null ? 0.06 : opts.vol;
        gain.gain.setValueAtTime(0.0001, t0);
        gain.gain.exponentialRampToValueAtTime(vol, t0 + (opts.attack == null ? 0.012 : opts.attack));
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
        node.connect(gain).connect(ac.destination);
        osc.start(t0);
        osc.stop(t0 + dur + 0.03);

        if (opts.vibrato) {
            var lfo = ac.createOscillator();
            var depth = ac.createGain();
            lfo.frequency.value = opts.vibrato.rate || 6;
            depth.gain.value = opts.vibrato.depth || 8;
            lfo.connect(depth).connect(osc.frequency);
            lfo.start(t0);
            lfo.stop(t0 + dur + 0.03);
        }
    }

    function noiseBuffer(ac, dur) {
        var len = Math.max(1, Math.floor(ac.sampleRate * dur));
        var buf = ac.createBuffer(1, len, ac.sampleRate);
        var data = buf.getChannelData(0);
        for (var i = 0; i < len; i++) data[i] = Math.random() * 2 - 1;
        return buf;
    }

    function noise(dur, vol, center, q, delay) {
        var ac = audio();
        if (!ac) return;
        var t0 = ac.currentTime + (delay || 0);
        var src = ac.createBufferSource();
        src.buffer = noiseBuffer(ac, dur);
        var filter = ac.createBiquadFilter();
        filter.type = "bandpass";
        filter.frequency.value = center || 900;
        filter.Q.value = q || 1;
        var gain = ac.createGain();
        gain.gain.setValueAtTime(vol || 0.05, t0);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
        src.connect(filter).connect(gain).connect(ac.destination);
        src.start(t0);
    }

    /* Голос с двумя формантами: гораздо ближе к животному, чем чистый тон. */
    function voice(o) {
        var ac = audio();
        if (!ac) return;
        var t0 = ac.currentTime + (o.delay || 0);
        var dur = o.dur;
        var src = ac.createOscillator();
        src.type = o.wave || "sawtooth";
        src.frequency.setValueAtTime(o.f0, t0);
        if (o.f0Mid) src.frequency.linearRampToValueAtTime(o.f0Mid, t0 + dur * 0.45);
        if (o.f0End) src.frequency.linearRampToValueAtTime(o.f0End, t0 + dur);

        if (o.vibrato) {
            var lfo = ac.createOscillator();
            var depth = ac.createGain();
            lfo.frequency.setValueAtTime(o.vibrato.rate, t0);
            depth.gain.setValueAtTime(o.vibrato.depth, t0);
            if (o.vibrato.depthEnd) depth.gain.linearRampToValueAtTime(o.vibrato.depthEnd, t0 + dur);
            lfo.connect(depth).connect(src.frequency);
            lfo.start(t0);
            lfo.stop(t0 + dur + 0.05);
        }

        var out = ac.createGain();
        out.gain.setValueAtTime(0.0001, t0);
        out.gain.exponentialRampToValueAtTime(o.vol || 0.07, t0 + (o.attack || 0.04));
        out.gain.setValueAtTime(o.vol || 0.07, t0 + dur * (o.hold == null ? 0.55 : o.hold));
        out.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);

        [[o.f1, o.q1 || 6, 1], [o.f2, o.q2 || 10, o.g2 == null ? 0.45 : o.g2]].forEach(function (spec) {
            if (!spec[0]) return;
            var bp = ac.createBiquadFilter();
            bp.type = "bandpass";
            bp.frequency.value = spec[0];
            bp.Q.value = spec[1];
            var g = ac.createGain();
            g.gain.value = spec[2];
            src.connect(bp).connect(g).connect(out);
        });

        var dry = ac.createGain();
        dry.gain.value = o.body == null ? 0.18 : o.body;
        src.connect(dry).connect(out);

        out.connect(ac.destination);
        src.start(t0);
        src.stop(t0 + dur + 0.05);

        if (o.breath) {
            var bs = ac.createBufferSource();
            bs.buffer = noiseBuffer(ac, dur);
            var bf = ac.createBiquadFilter();
            bf.type = "bandpass";
            bf.frequency.value = o.breathCenter || 900;
            bf.Q.value = 1.2;
            var bg = ac.createGain();
            bg.gain.setValueAtTime(o.breath, t0);
            bg.gain.exponentialRampToValueAtTime(0.0001, t0 + dur * 0.9);
            bs.connect(bf).connect(bg).connect(ac.destination);
            bs.start(t0);
        }
    }

    function chicken() {
        // короткое «ко-ко»: шумовой щелчок + гортанный слог
        noise(0.02, 0.05, 2600, 9, 0);
        voice({ f0: 780, f0End: 520, dur: 0.075, f1: 1250, f2: 2500, vol: 0.05, attack: 0.006, hold: 0.35, body: 0.1 });
        noise(0.015, 0.03, 3000, 10, 0.12);
        voice({ f0: 700, f0End: 430, dur: 0.08, f1: 1150, f2: 2300, vol: 0.042, attack: 0.006, hold: 0.3, body: 0.08, delay: 0.13 });
        voice({ f0: 620, f0End: 400, dur: 0.07, f1: 1050, f2: 2100, vol: 0.03, attack: 0.006, hold: 0.3, body: 0.06, delay: 0.27 });
    }

    function cow() {
        voice({
            f0: 138, f0Mid: 148, f0End: 104,
            dur: 0.95, f1: 470, q1: 5, f2: 980, q2: 9, g2: 0.5,
            vol: 0.075, attack: 0.09, hold: 0.6, body: 0.28,
            vibrato: { rate: 5.2, depth: 2.5 },
            breath: 0.012, breathCenter: 700
        });
    }

    function pig() {
        // два коротких хрюканья с быстрой пульсацией
        for (var i = 0; i < 2; i++) {
            var d = i * 0.17;
            voice({
                f0: 175, f0End: 130, dur: 0.11,
                f1: 520, q1: 4, f2: 1150, q2: 7, g2: 0.4,
                vol: 0.06, attack: 0.008, hold: 0.35, body: 0.22,
                vibrato: { rate: 26, depth: 22 },
                delay: d
            });
            noise(0.07, 0.045, 650, 2.5, d);
        }
    }

    function sheep() {
        voice({
            f0: 430, f0Mid: 470, f0End: 360,
            dur: 0.62, f1: 800, q1: 5, f2: 1900, q2: 9, g2: 0.45,
            vol: 0.055, attack: 0.03, hold: 0.5, body: 0.16,
            vibrato: { rate: 9, depth: 26, depthEnd: 12 },
            breath: 0.02, breathCenter: 1400
        });
    }

    function bee() {
        var ac = audio();
        if (!ac) return;
        var t0 = ac.currentTime;
        var dur = 0.55;
        var osc = ac.createOscillator();
        osc.type = "sawtooth";
        osc.frequency.value = 205;
        var fm = ac.createOscillator();
        var fmDepth = ac.createGain();
        fm.frequency.value = 31;
        fmDepth.gain.value = 14;
        fm.connect(fmDepth).connect(osc.frequency);

        var bp = ac.createBiquadFilter();
        bp.type = "bandpass";
        bp.frequency.value = 850;
        bp.Q.value = 2.2;

        var gain = ac.createGain();
        gain.gain.setValueAtTime(0.0001, t0);
        gain.gain.exponentialRampToValueAtTime(0.05, t0 + 0.06);
        gain.gain.setValueAtTime(0.05, t0 + dur * 0.7);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);

        var trem = ac.createOscillator();
        var tremDepth = ac.createGain();
        trem.frequency.value = 12;
        tremDepth.gain.value = 0.02;
        trem.connect(tremDepth).connect(gain.gain);

        osc.connect(bp).connect(gain).connect(ac.destination);
        osc.start(t0); trem.start(t0);
        osc.stop(t0 + dur + 0.05); trem.stop(t0 + dur + 0.05);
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
            for (var i = 0; i < 40; i++) {
                t = (lo + hi) / 2;
                var cx = curveX(t);
                if (cx < x) lo = t; else hi = t;
            }
            return curveY(t);
        };
    }

    /* Трещотка колеса: щелчки идут ровно по замедлению вращения. */
    function wheelTicks(durationMs, totalDeg) {
        var ac = audio();
        if (!ac) return;
        var total = (durationMs || 4000) / 1000;
        var deg = Math.max(360, totalDeg || 1900);
        var ease = bezierEase(0.1, 0.8, 0.1, 1);

        // время, когда колесо довернулось до угла angle
        function timeForAngle(angle) {
            var target = Math.min(1, angle / deg);
            var lo = 0, hi = 1;
            for (var i = 0; i < 32; i++) {
                var mid = (lo + hi) / 2;
                if (ease(mid) < target) lo = mid; else hi = mid;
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
            var vol = 0.045 * (0.55 + 0.45 * speed);
            noise(0.018, vol, 2600, 9, t);
            tone(1800, 0.012, { type: "square", vol: vol * 0.5, delay: t });
        }
        if (lastT < total * 0.92) {
            noise(0.02, 0.03, 2400, 10, total * 0.96);
        }
    }

    var SFX = {
        play: function (name) {
            switch (name) {
                case "tap": tone(520, 0.05, { type: "triangle", vol: 0.04 }); break;
                case "collect": tone(660, 0.09, { type: "triangle", vol: 0.06 }); tone(990, 0.1, { type: "triangle", vol: 0.045, delay: 0.06 }); break;
                case "coin": tone(880, 0.08, { type: "square", vol: 0.045 }); tone(1320, 0.1, { type: "square", vol: 0.04, delay: 0.07 }); break;
                case "error": tone(220, 0.16, { type: "sawtooth", vol: 0.045, slideTo: 140 }); break;
                case "win": tone(660, 0.12, { vol: 0.06 }); tone(880, 0.12, { vol: 0.06, delay: 0.1 }); tone(1180, 0.26, { vol: 0.055, delay: 0.2 }); break;
                case "lose": tone(300, 0.22, { type: "triangle", vol: 0.05, slideTo: 150 }); break;
                case "riser": crashSpin(); break;
                case "chicken": chicken(); break;
                case "cow": cow(); break;
                case "pig": pig(); break;
                case "sheep": sheep(); break;
                case "bee": bee(); break;
            }
        },

        /* Трещотка колеса: durationMs и полный угол поворота. */
        wheel: function (durationMs, totalDeg) {
            wheelTicks(durationMs, totalDeg);
        }
    };

    /* Раскрутка стрелки в краше: самолёт уходит на взлёте — рёв, свист и удаляющийся шум. */
    function crashSpin() {
        var ac = audio();
        if (!ac) return;
        var t0 = ac.currentTime;
        var dur = 2.9;

        // корпус: широкий шум, который поднимается и уходит
        var body = ac.createBufferSource();
        body.buffer = noiseBuffer(ac, dur);
        var bodyLp = ac.createBiquadFilter();
        bodyLp.type = "lowpass";
        bodyLp.frequency.setValueAtTime(220, t0);
        bodyLp.frequency.linearRampToValueAtTime(1600, t0 + 1.6);
        bodyLp.frequency.linearRampToValueAtTime(700, t0 + dur);
        var bodyGain = ac.createGain();
        bodyGain.gain.setValueAtTime(0.0001, t0);
        bodyGain.gain.linearRampToValueAtTime(0.075, t0 + 0.9);
        bodyGain.gain.linearRampToValueAtTime(0.055, t0 + 1.9);
        bodyGain.gain.linearRampToValueAtTime(0.008, t0 + dur);
        body.connect(bodyLp).connect(bodyGain).connect(ac.destination);
        body.start(t0);

        // турбинный свист
        var whine = ac.createOscillator();
        whine.type = "sawtooth";
        whine.frequency.setValueAtTime(280, t0);
        whine.frequency.linearRampToValueAtTime(760, t0 + 1.7);
        whine.frequency.linearRampToValueAtTime(520, t0 + dur);
        var whineLp = ac.createBiquadFilter();
        whineLp.type = "lowpass";
        whineLp.frequency.value = 2200;
        var whineGain = ac.createGain();
        whineGain.gain.setValueAtTime(0.0001, t0);
        whineGain.gain.linearRampToValueAtTime(0.016, t0 + 1.1);
        whineGain.gain.linearRampToValueAtTime(0.004, t0 + dur);
        whine.connect(whineLp).connect(whineGain).connect(ac.destination);
        whine.start(t0);
        whine.stop(t0 + dur);

        // низкий гул двигателя
        var rumble = ac.createOscillator();
        rumble.type = "triangle";
        rumble.frequency.setValueAtTime(58, t0);
        rumble.frequency.linearRampToValueAtTime(96, t0 + 2.2);
        var rumbleGain = ac.createGain();
        rumbleGain.gain.setValueAtTime(0.0001, t0);
        rumbleGain.gain.linearRampToValueAtTime(0.05, t0 + 0.8);
        rumbleGain.gain.linearRampToValueAtTime(0.03, t0 + 2.1);
        rumbleGain.gain.linearRampToValueAtTime(0.0001, t0 + dur);
        rumble.connect(rumbleGain).connect(ac.destination);
        rumble.start(t0);
        rumble.stop(t0 + dur);

        // воздух, который «сдувает» в сторону
        var air = ac.createBufferSource();
        air.buffer = noiseBuffer(ac, dur);
        var airBp = ac.createBiquadFilter();
        airBp.type = "bandpass";
        airBp.Q.value = 0.7;
        airBp.frequency.setValueAtTime(1100, t0);
        airBp.frequency.linearRampToValueAtTime(240, t0 + dur);
        var airGain = ac.createGain();
        airGain.gain.setValueAtTime(0.0001, t0);
        airGain.gain.linearRampToValueAtTime(0.03, t0 + 1.3);
        airGain.gain.linearRampToValueAtTime(0.0001, t0 + dur);
        air.connect(airBp).connect(airGain).connect(ac.destination);
        air.start(t0);
    }

    window.Sfx = SFX;
})();
