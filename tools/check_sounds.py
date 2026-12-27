"""Проверка звуков через headless Chrome + CDP (без внешних Python-пакетов)."""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import requests
import sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9229
URL = "http://127.0.0.1:8182/"

INJECT = r"""
(function(){
  if (window.__NO_USER_ACTIVATION) {
    try { Object.defineProperty(navigator, 'userActivation', { get: function(){ return undefined; } }); } catch(e){}
  }
  var st = { starts: 0, decoded: 0, fetches: [], errors: [] };
  window.__sfxStats = st;
  var of = window.fetch;
  window.fetch = function(u){
    try { st.fetches.push(String(u)); } catch(e){}
    return of.apply(this, arguments);
  };
  var AC = window.AudioContext || window.webkitAudioContext;
  if (AC) {
    var od = AC.prototype.decodeAudioData;
    AC.prototype.decodeAudioData = function(){
      var p = od.apply(this, arguments);
      if (p && p.then) p.then(function(){ st.decoded++; }, function(){});
      return p;
    };
  }
  if (window.AudioBufferSourceNode) {
    var os = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function(){
      st.starts++;
      return os.apply(this, arguments);
    };
  }
  if (window.HTMLMediaElement) {
    var op = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function(){
      st.starts++;
      return op.apply(this, arguments);
    };
  }
  window.addEventListener('error', function(e){ st.errors.push(String(e.message)); });
  window.addEventListener('unhandledrejection', function(e){ st.errors.push('rejection: ' + String(e.reason)); });
})();
"""


class CDP:
    def __init__(self, ws_url):
        u = urllib.parse.urlparse(ws_url)
        self.s = socket.create_connection((u.hostname, u.port), timeout=15)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (u.path, u.hostname, u.port, key))
        self.s.sendall(req.encode())
        hdr = b""
        while b"\r\n\r\n" not in hdr:
            hdr += self.s.recv(4096)
        assert b"101" in hdr.split(b"\r\n")[0], hdr[:200]
        self.buf = hdr.split(b"\r\n\r\n", 1)[1]
        self.nid = 0
        self.events = []

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise EOFError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _frame(self):
        b0, b1 = self._read(2)
        op = b0 & 0x0F
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._read(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._read(8))[0]
        if b1 & 0x80:
            mask = self._read(4)
            data = bytes(c ^ mask[i % 4] for i, c in enumerate(self._read(n)))
        else:
            data = self._read(n)
        return op, data

    def send(self, obj):
        data = json.dumps(obj).encode()
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack("!H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack("!Q", n)
        self.s.sendall(bytes(hdr) + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))

    def call(self, method, params=None, timeout=20):
        self.nid += 1
        mid = self.nid
        self.send({"id": mid, "method": method, "params": params or {}})
        end = time.time() + timeout
        while time.time() < end:
            op, data = self._frame()
            if op == 8:
                raise EOFError("closed by peer")
            if op != 1:
                continue
            msg = json.loads(data.decode("utf-8", "replace"))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError("%s: %s" % (method, msg["error"]))
                return msg.get("result", {})
            self.events.append(msg)
        raise TimeoutError(method)

    def eval(self, expr, await_promise=False):
        r = self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": await_promise,
            "userGesture": True
        })
        if "exceptionDetails" in r:
            raise RuntimeError("JS exception: " + json.dumps(r["exceptionDetails"]))
        return r.get("result", {}).get("value")

    def click(self, selector):
        rect = None
        for _ in range(16):
            rect = self.eval("""(() => {
                var el = document.querySelector(%s);
                if (!el) return null;
                el.scrollIntoView({block:'center'});
                var r = el.getBoundingClientRect();
                return {x: r.left + r.width/2, y: r.top + r.height/2, w: r.width, h: r.height,
                        disabled: !!el.disabled, text: (el.textContent||'').trim().slice(0,50)};
            })()""" % json.dumps(selector))
            if rect and rect["w"] > 0 and rect["h"] > 0:
                break
            time.sleep(0.15)
        if not rect:
            raise RuntimeError("Не найден элемент " + selector)
        if rect["w"] <= 0 or rect["h"] <= 0:
            raise RuntimeError("Элемент скрыт: " + selector)
        x, y = rect["x"], rect["y"]
        hit = self.eval("""(() => {
            var el = document.querySelector(%s);
            var t = document.elementFromPoint(%s, %s);
            return t ? (t === el || el.contains(t) || t.contains(el)) : false;
        })()""" % (json.dumps(selector), x, y))
        if not hit:
            # оверлей/модалка перекрывает кнопку — кликаем напрямую
            self.eval("document.querySelector(%s).click()" % json.dumps(selector))
            time.sleep(0.12)
            return rect
        for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
            p = {"type": typ, "x": x, "y": y, "button": "left", "clickCount": 1}
            if typ == "mouseReleased":
                p["buttons"] = 0
            else:
                p["buttons"] = 1
            self.call("Input.dispatchMouseEvent", p)
        time.sleep(0.12)
        return rect


def stats(c, label):
    st = c.eval("JSON.parse(JSON.stringify(window.__sfxStats || {}))")
    sounds = sorted(set(u.split("/")[-1] for u in st.get("fetches", []) if "/sounds/" in u))
    print("[%s] starts=%s decoded=%s errors=%s sounds=%s" % (
        label, st.get("starts"), st.get("decoded"),
        st.get("errors"), ",".join(sounds)))
    return st


def check_events(events):
    bad = []
    for e in events:
        m = e.get("method")
        p = e.get("params", {})
        if m == "Runtime.exceptionThrown":
            bad.append("JS exception: " + json.dumps(p.get("exceptionDetails", {}))[:300])
        elif m == "Log.entryAdded" and p.get("entry", {}).get("level") in ("error", "warning"):
            e = p["entry"]
            if "AudioContext" in e.get("text", ""):
                print("AUTOPLAY WARN STACK:", json.dumps(e.get("stackTrace")))
            bad.append("console %s: %s (%s)" % (e["level"], e.get("text", "")[:250], e.get("url", "")))
        elif m == "Network.responseReceived" and p.get("response", {}).get("status", 200) >= 400:
            bad.append("HTTP %s %s" % (p["response"]["status"], p["response"].get("url")))
        elif m == "Network.loadingFailed":
            bad.append("loadingFailed: %s" % p.get("errorText"))
    return bad


def main():
    profile = os.path.join(tempfile.gettempdir(), "opencode", "chrome-sfx-profile")
    shutil.rmtree(profile, ignore_errors=True)
    proc = subprocess.Popen([
        CHROME, "--headless=new", "--remote-debugging-port=%d" % PORT,
        "--user-data-dir=" + profile, "--no-first-run", "--no-default-browser-check",
        "--disable-gpu", "--window-size=440,940", "--mute-audio", "about:blank"
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                pages = requests.get("http://127.0.0.1:%d/json" % PORT, timeout=1).json()
                page = next((p for p in pages if p.get("type") == "page"), None)
                if page:
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Chrome не поднялся")

        c = CDP(page["webSocketDebuggerUrl"])
        for dom in ("Runtime.enable", "Log.enable", "Network.enable", "Page.enable"):
            c.call(dom)
        c.call("Page.addScriptToEvaluateOnNewDocument", {"source": INJECT})
        if os.environ.get("NO_USER_ACTIVATION") == "1":
            c.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.__NO_USER_ACTIVATION = true;"})
        c.call("Page.navigate", {"url": URL})
        # ждём первичной инициализации, затем пополняем гостевой баланс для тестов
        for _ in range(60):
            if c.eval("!!localStorage.getItem('deviceId')"):
                break
            time.sleep(0.15)
        granted = c.eval("""fetch('/api/dev/grant', {
            method:'POST',
            headers:{'Content-Type':'application/json','X-Device-Id':localStorage.getItem('deviceId')},
            body: JSON.stringify({stars: 200000, coins: 5000})
        }).then(r => r.status)""", await_promise=True)
        print("dev grant:", granted)
        c.call("Page.reload", {"ignoreCache": True})
        for _ in range(60):
            if c.eval("""(() => { var e=document.getElementById('app-container');
                return !!e && !e.classList.contains('hidden'); })()"""):
                break
            time.sleep(0.25)
        else:
            print("ДИАГНОСТИКА:", c.eval("""({
              ready: document.readyState,
              app: document.getElementById('app-container').className,
              splashOpacity: document.getElementById('splash-screen').style.opacity,
              sfx: !!window.Sfx,
              errors: (window.__sfxStats||{}).errors
            })"""))
            raise RuntimeError("UI не появился")
        time.sleep(0.5)

        api = c.eval("""({
            sfx: !!window.Sfx,
            methods: window.Sfx ? Object.keys(window.Sfx) : [],
            title: document.title,
            audio: (function(){ var a=document.createElement('audio');
              return {ogg:a.canPlayType('audio/ogg; codecs="vorbis"'),
                      mp3:a.canPlayType('audio/mpeg'),
                      webm:a.canPlayType('audio/webm; codecs="opus"')}; })()
        })""")
        print("API:", json.dumps(api, ensure_ascii=False))
        stats(c, "start")
        print("EVENTS:", check_events(c.events)[:10])
        print("UI:", c.eval("""({
            appHidden: document.getElementById('app-container').className,
            splash: document.getElementById('splash-screen').style.display,
            subGate: document.getElementById('sub-gate').className,
            tut: document.getElementById('tut-modal').className,
            wheelBtn: (function(){var e=document.getElementById('btn-open-wheel');
              var r=e.getBoundingClientRect(); return {w:r.width,h:r.height};})(),
            status: (document.getElementById('wheel-status-text')||{}).textContent
        })"""))

        # 1. Колесо желаний
        c.click("#btn-open-wheel")
        time.sleep(0.3)
        c.click("#btn-spin")
        time.sleep(4.3)
        stats(c, "wheel-spin")
        c.click("#btn-close-wheel")
        time.sleep(0.3)
        print("after wheel close:", c.eval("""({
            modal: document.getElementById('wheel-modal').className,
            active: (document.querySelector('.screen.active')||{}).id,
            tut: document.getElementById('tut-modal').className
        })"""))

        # 2. Краш
        c.click("#btn-open-crash")
        time.sleep(0.4)
        print("crash DOM:", c.eval("""({
            active: (document.querySelector('.screen.active')||{}).id,
            btn: (function(){var e=document.getElementById('btn-buy-upgrade-spin');
              var r=e.getBoundingClientRect(); return {w:r.width,h:r.height,disabled:e.disabled};})(),
            stars: document.getElementById('stars-balance').textContent
        })"""))
        can_crash = c.eval("!document.getElementById('btn-buy-upgrade-spin').disabled")
        print("crash spin enabled:", can_crash)
        if can_crash:
            c.click("#btn-buy-upgrade-spin")
            time.sleep(3.2)
            print("crash status:", c.eval("""({
                status: document.getElementById('upgrade-status-text').textContent,
                stars: document.getElementById('stars-balance').textContent,
                btnDisabled: document.getElementById('btn-buy-upgrade-spin').disabled
            })"""))
            stats(c, "crash-spin")

        # 3. Пак
        c.click("#btn-crash-back")
        c.click("#btn-open-packs")
        time.sleep(0.4)
        print("packs:", c.eval("document.querySelectorAll('#packs-grid .pack-card').length"),
              "stars:", c.eval("document.getElementById('stars-balance').textContent"))
        c.click("#packs-grid .pack-card")
        time.sleep(0.4)
        c.click("#btn-pack-open")
        time.sleep(0.9)
        stats(c, "pack-open")

        # 4. Ферма 1
        c.click("#btn-pack-back")
        c.click("#btn-packs-back")
        c.click("#btn-open-farm")
        time.sleep(0.5)
        c.click("#farm-canvas")
        time.sleep(0.35)
        c.click("#btn-farm-feed")
        time.sleep(0.35)
        stats(c, "farm1")

        # 5. Ферма 2 (world2 — та же страница, общий sfx.js)
        # сбрасываем сохранённую настройку звука, чтобы проверить оба состояния
        c.eval("""(() => {
            var s = JSON.parse(localStorage.getItem('pixelFarm.save.v2') || '{}');
            s.sound = true;
            localStorage.setItem('pixelFarm.save.v2', JSON.stringify(s));
        })()""")
        c.call("Page.navigate", {"url": URL + "world2/index.html?open=more"})
        time.sleep(1.2)
        c.click("#sleepBtn")
        time.sleep(0.3)
        c.click("#game")
        time.sleep(0.4)
        st = stats(c, "world2")
        print("world2 Sfx API:", c.eval("!!window.Sfx && Object.keys(window.Sfx).join(',')"))
        print("world2 state.sound:", c.eval("window.PixelFarm && window.PixelFarm.getState().sound"))

        # Проверка переключателя state.sound — звук не должен играть при выключении
        c.eval("""(() => {
            var b = document.createElement('button');
            b.setAttribute('data-act', 'sound');
            b.id = 'testSoundToggle';
            b.textContent = 'toggle';
            document.getElementById('modalBody').appendChild(b);
        })()""")
        c.click("#testSoundToggle")
        time.sleep(0.2)
        c.click("#modalClose")
        print("world2 state.sound (off):", c.eval("window.PixelFarm && window.PixelFarm.getState().sound"))
        before = c.eval("window.__sfxStats.starts")
        c.click("#game")
        c.click("#sleepBtn")
        time.sleep(0.4)
        after = c.eval("window.__sfxStats.starts")
        off_ok = before == after
        print("world2 sound OFF: starts до/после клика =", before, after,
              "→", "OK" if off_ok else "ЗВУК ИГРАЕТ ПРИ ВЫКЛ!")

        # Закрываем диалог подтверждения сна и включаем звук обратно
        c.click("#confirmNo")
        time.sleep(0.2)
        c.click("#menuBtn")
        time.sleep(0.2)
        c.eval("""(() => {
            var b = document.createElement('button');
            b.setAttribute('data-act', 'sound');
            b.id = 'testSoundToggle';
            b.textContent = 'toggle';
            document.getElementById('modalBody').appendChild(b);
        })()""")
        c.click("#testSoundToggle")
        time.sleep(0.2)
        c.click("#modalClose")
        before = c.eval("window.__sfxStats.starts")
        c.click("#game")
        c.click("#sleepBtn")
        time.sleep(0.4)
        after = c.eval("window.__sfxStats.starts")
        print("world2 state.sound (on):", c.eval("window.PixelFarm && window.PixelFarm.getState().sound"))
        on_ok = after > before
        print("world2 sound ON: starts до/после клика =", before, after,
              "→", "OK" if on_ok else "ЗВУК НЕ ВЕРНУЛСЯ!")

        all_bad = check_events(c.events)
        known = ("favicon.ico", "/api/ping")
        bad = [b for b in all_bad if not any(k in b for k in known)]
        other = [b for b in all_bad if any(k in b for k in known)]
        if bad:
            print("ПРОБЛЕМЫ (%d):" % len(bad))
            for b in bad[:25]:
                print("  -", b)
        else:
            print("Звуки/консоль/сеть: чисто (нет ошибок, предупреждений и 404 по аудио)")
        if other:
            print("Прочие (существующие до правок):", sorted(set(other)))
        final_st = stats(c, "final")
        ok = (st.get("starts", 0) > 0 and final_st.get("decoded", 0) > 0
              and off_ok and on_ok and not bad)
        print("ИТОГ:", "OK" if ok else "ПРОВЕРИТЬ")
        return 0 if ok else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
