"""Генератор звуковых ассетов Farm Stars (numpy/scipy + ffmpeg).

Синтезирует реалистичные короткие эффекты, нормализует их по K-взвешенной
громкости (~-14 LUFS, без клиппинга) и кодирует в ogg / mp3 / webm(opus).
"""
import os
import subprocess
import numpy as np
from scipy import signal

SR = 44100
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "sounds")
TMP = os.path.join(OUT, "_wav")
FFMPEG = r"C:\Users\mk0\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.1-full_build\bin\ffmpeg.exe"
rng = np.random.default_rng(20261224)


def t_arr(dur):
    return np.arange(max(1, int(dur * SR)), dtype=np.float64) / SR


def env_attack(t, a=0.004):
    return np.minimum(1.0, t / max(1e-5, a))


def env_exp(t, tau, a=0.003):
    return env_attack(t, a) * np.exp(-t / max(1e-5, tau))


def lp(x, fc, order=2):
    sos = signal.butter(order, min(0.98, fc / (SR / 2)), btype="low", output="sos")
    return signal.sosfilt(sos, x)


def hp(x, fc, order=2):
    sos = signal.butter(order, max(0.0005, fc / (SR / 2)), btype="high", output="sos")
    return signal.sosfilt(sos, x)


def bp(x, lo, hi, order=2):
    lo = max(30.0, lo)
    hi = min(SR * 0.48, hi)
    if hi <= lo * 1.02:
        hi = lo * 1.1
    sos = signal.butter(order, [lo / (SR / 2), hi / (SR / 2)], btype="band", output="sos")
    return signal.sosfilt(sos, x)


def noise(n, color="white"):
    w = rng.standard_normal(n)
    if color == "pink":
        # формирование спектра 1/f
        spec = np.fft.rfft(w)
        freqs = np.fft.rfftfreq(n, 1 / SR)
        spec /= np.sqrt(np.maximum(20.0, freqs))
        w = np.fft.irfft(spec, n)
    elif color == "brown":
        w = np.cumsum(w)
        w -= np.mean(w)
    mx = np.max(np.abs(w)) + 1e-9
    return w / mx


def stereo(mono, pan=0.0, width=0.0, right=None):
    n = len(mono)
    if right is None:
        #轻微去相关，增加自然空间感
        d = max(1, int(0.00045 * SR))
        shifted = np.concatenate([np.zeros(d), mono[:-d]])
        right = mono * (1 - width) + shifted * width
    l = np.cos((pan + 1) * np.pi / 4)
    r = np.sin((pan + 1) * np.pi / 4)
    return np.stack([mono * l, right * r], axis=1)


def add(buf, sig, start=0.0, gain=1.0, pan=0.0, width=0.0):
    """把单声道或立体声信号混入 buf（N,2）。"""
    if sig.ndim == 1:
        sig = stereo(sig, pan, width)
    i = int(round(start * SR))
    if i >= len(buf):
        return
    end = min(len(buf), i + len(sig))
    if end <= i:
        return
    buf[i:end] += sig[:end - i] * gain


def modal(t, freqs, amps, decays, attack=0.002):
    y = np.zeros_like(t)
    for f, a, d in zip(freqs, amps, decays):
        y += a * env_exp(t, d, attack) * np.sin(2 * np.pi * f * t + rng.uniform(0, 0.4))
    return y


def marimba(t, f0, decay=0.18, woody=1.0):
    y = (
        1.0 * env_exp(t, decay, 0.003) * np.sin(2 * np.pi * f0 * t)
        + 0.28 * woody * env_exp(t, decay * 0.22, 0.0015) * np.sin(2 * np.pi * f0 * 3.98 * t)
        + 0.10 * woody * env_exp(t, decay * 0.10, 0.001) * np.sin(2 * np.pi * f0 * 9.2 * t)
        + 0.12 * env_exp(t, decay * 0.35, 0.002) * np.sin(2 * np.pi * f0 * 2.0 * t)
    )
    return y


def bell(t, f0, decay=0.35):
    partials = [(1.0, 1.0, 1.0), (2.0, 0.42, 0.7), (2.76, 0.20, 0.45),
                (4.07, 0.11, 0.28), (5.43, 0.06, 0.18)]
    y = np.zeros_like(t)
    for ratio, amp, dscale in partials:
        y += amp * env_exp(t, decay * dscale, 0.003) * np.sin(2 * np.pi * f0 * ratio * t)
    return y


def formant_voice(dur, f0_curve, formants, vib=(0, 0), breath=0.0, trem=0.0):
    """Гортанный источник + параллельные формантные резонаторы."""
    n = int(dur * SR)
    t = t_arr(dur)
    f0 = np.array([f0_curve(u) for u in t], dtype=np.float64)
    if vib[0] > 0:
        f0 = f0 + vib[1] * np.sin(2 * np.pi * vib[0] * t)
    phase = 2 * np.pi * np.cumsum(f0) / SR
    # полосно-ограниченный пилообразный глоттальный сигнал
    src = np.zeros(n)
    for k in range(1, 26):
        src += (1.0 / k) * np.sin(k * phase)
    src /= 2.2
    if trem > 0:
        src *= 1.0 - trem * (0.5 - 0.5 * np.cos(2 * np.pi * 24 * t))
    out = np.zeros(n)
    for fc, q, g in formants:
        out += g * bp(src, fc - fc / (2 * q), fc + fc / (2 * q), order=2)
    if breath > 0:
        out += breath * bp(noise(n, "pink"), 600, 4200, order=2)
    return out


def crinkle(dur, low=2200, high=9000, density=55, bright=0.0):
    """Шуршание плёнки/фойла: россыпь коротких-micro импульсов."""
    n = int(dur * SR)
    y = np.zeros(n)
    count = max(3, int(dur * density))
    for _ in range(count):
        seg = rng.uniform(0.004, 0.020)
        m = max(8, int(seg * SR))
        st = int(rng.uniform(0, max(0.001, dur - seg)) * SR)
        st = min(st, n - m)
        lo = low * rng.uniform(0.75, 1.35) + bright * 900
        hi = min(14000, high * rng.uniform(0.75, 1.3) + bright * 1600)
        burst = bp(noise(m), lo, hi, order=2)
        burst *= env_exp(t_arr(seg), seg * rng.uniform(0.18, 0.45), 0.0008)
        y[st:st + m] += burst * rng.uniform(0.25, 1.0)
    return y


def pop_sound(dur=0.09, f0=250, f1=85):
    t = t_arr(dur)
    f = f1 + (f0 - f1) * np.exp(-t / 0.012)
    phase = 2 * np.pi * np.cumsum(f) / SR
    body = env_exp(t, 0.022, 0.001) * np.sin(phase)
    air = bp(noise(len(t)), 700, 3200) * env_exp(t, 0.014, 0.0005)
    return 0.85 * body + 0.35 * air


def k_weight(x):
    """Приближение K-взвешивания ITU-R BS.1770 (high-shelf +4 dB и HP 38 Hz)."""
    # RBJ high-shelf +4dB @ 1682 Hz
    f0, G, Q = 1681.97, 4.0, 0.707
    A = 10 ** (G / 40)
    w0 = 2 * np.pi * f0 / SR
    alpha = np.sin(w0) / (2 * Q)
    cw = np.cos(w0)
    b0 = A * ((A + 1) + (A - 1) * cw + 2 * np.sqrt(A) * alpha)
    b1 = -2 * A * ((A - 1) + (A + 1) * cw)
    b2 = A * ((A + 1) + (A - 1) * cw - 2 * np.sqrt(A) * alpha)
    a0 = (A + 1) - (A - 1) * cw + 2 * np.sqrt(A) * alpha
    a1 = 2 * ((A - 1) - (A + 1) * cw)
    a2 = (A + 1) - (A - 1) * cw - 2 * np.sqrt(A) * alpha
    y = signal.lfilter([b0 / a0, b1 / a0, b2 / a0], [1, a1 / a0, a2 / a0], x)
    return hp(y, 38.0, order=2)


def loudness_max(x, target=-14.0, peak_ceil=0.88):
    """Нормализация к ~-14 LUFS + мягкое ограничение пика без клиппинга."""
    peak = np.max(np.abs(x))
    if peak < 1e-6:
        return x
    # обрезаем хвост тишины для корректного измерения коротких эффектов
    active = np.where(np.max(np.abs(x), axis=1) > peak * 0.008)[0]
    end = min(len(x), int(active[-1]) + int(0.04 * SR)) if len(active) else len(x)
    seg = x[:end]
    if seg.ndim == 2:
        kl = k_weight(seg[:, 0])
        kr = k_weight(seg[:, 1])
        ms = np.mean(kl ** 2) + np.mean(kr ** 2) + 1e-12  # BS.1770: сумма мощностей каналов
    else:
        ms = np.mean(k_weight(seg) ** 2) + 1e-12
    lufs = -0.691 + 10 * np.log10(ms)
    gain = 10 ** ((target - lufs) / 20)
    y = x * gain
    # мягкий лимитер: не даём пику превысить peak_ceil
    p = np.max(np.abs(y))
    if p > peak_ceil:
        over = p / peak_ceil
        y = np.tanh(y * (1.0 / peak_ceil) / over) * peak_ceil * over / np.tanh(over)
        # финальный жёсткий запас
        p2 = np.max(np.abs(y))
        if p2 > peak_ceil:
            y *= peak_ceil / p2
    return y


# ---------------------------------------------------------------------------
# Звуки
# ---------------------------------------------------------------------------

def s_tap():
    b = stereo(np.zeros(int(0.10 * SR)))
    t = t_arr(0.07)
    body = modal(t, [430, 980, 1860, 2900], [1, 0.42, 0.18, 0.07], [0.022, 0.014, 0.009, 0.005], 0.001)
    click = bp(noise(len(t)), 1200, 4800) * env_exp(t, 0.004, 0.0005)
    add(b, body + 0.35 * click, gain=0.75, pan=0.0)
    return b


def s_collect():
    b = stereo(np.zeros(int(0.32 * SR)))
    rustle = crinkle(0.14, 1800, 6500, density=48)
    add(b, rustle, 0.0, gain=0.30, pan=-0.12, width=0.35)
    t1 = t_arr(0.22)
    add(b, marimba(t1, 659.3, 0.11), 0.01, gain=0.85, pan=-0.08)
    t2 = t_arr(0.22)
    add(b, marimba(t2, 987.8, 0.13), 0.085, gain=0.75, pan=0.12)
    return b


def s_coin():
    b = stereo(np.zeros(int(0.36 * SR)))
    for st, f0, g, pan in [(0.0, 2180, 1.0, -0.18), (0.072, 2640, 0.78, 0.16), (0.145, 3120, 0.42, -0.06)]:
        t = t_arr(0.19)
        ratios = [1.0, 1.41, 2.13, 2.76, 3.42, 4.18]
        amps = [1.0, 0.65, 0.42, 0.28, 0.16, 0.09]
        y = modal(t, [f0 * r for r in ratios], amps,
                  [0.075, 0.060, 0.042, 0.030, 0.022, 0.015], 0.0008)
        clink = bp(noise(len(t)), 3200, 9500) * env_exp(t, 0.003, 0.0004)
        add(b, y + 0.45 * clink, st, gain=g, pan=pan)
    return b


def s_error():
    b = stereo(np.zeros(int(0.30 * SR)))
    for st, f0, f1, g in [(0.0, 250, 185, 1.0), (0.105, 195, 142, 0.82)]:
        dur = 0.17
        t = t_arr(dur)
        f = f1 + (f0 - f1) * np.exp(-t / 0.055)
        ph = 2 * np.pi * np.cumsum(f) / SR
        y = (np.sin(ph) + 0.22 * np.sin(2 * ph)) * env_exp(t, 0.065, 0.004)
        knock = lp(noise(len(t)), 900) * env_exp(t, 0.008, 0.001)
        add(b, y + 0.18 * knock, st, gain=g)
    return b


def s_win():
    b = stereo(np.zeros(int(0.80 * SR)))
    notes = [(523.25, 0.0, -0.22), (659.25, 0.055, 0.16),
             (783.99, 0.110, -0.10), (1046.5, 0.165, 0.20)]
    for f, st, pan in notes:
        t = t_arr(0.55)
        add(b, marimba(t, f, 0.22, 0.55) + 0.32 * bell(t, f, 0.28), st, gain=0.62, pan=pan, width=0.15)
    # лёгкий праздничный «блеск»
    for st, f, pan in [(0.17, 2093, -0.3), (0.22, 2637, 0.26), (0.27, 3136, 0.0)]:
        t = t_arr(0.30)
        add(b, bell(t, f, 0.09), st, gain=0.11, pan=pan)
    add(b, crinkle(0.22, 4500, 11000, density=32), 0.16, gain=0.09, width=0.4)
    return b


def s_lose():
    b = stereo(np.zeros(int(0.52 * SR)))
    for st, f, g, pan in [(0.0, 392.0, 0.95, -0.10), (0.13, 311.1, 0.85, 0.08), (0.26, 246.9, 0.72, 0.0)]:
        dur = 0.28
        t = t_arr(dur)
        f_curve = f * (1 - 0.035 * (t / dur))
        ph = 2 * np.pi * np.cumsum(f_curve) / SR
        y = (np.sin(ph) + 0.18 * np.sin(2 * ph)) * env_exp(t, 0.13, 0.012)
        y += 0.08 * bp(noise(len(t)), 500, 1800) * env_exp(t, 0.09, 0.01)
        add(b, y, st, gain=g, pan=pan, width=0.12)
    return b


def s_pack_fail():
    b = stereo(np.zeros(int(0.50 * SR)))
    # короткий воздушный «сдулся» + грустный нисходящий мотив
    t = t_arr(0.22)
    puff = bp(noise(len(t)), 350, 1700) * env_exp(t, 0.075, 0.008)
    add(b, puff, 0.0, gain=0.45, width=0.3)
    for st, f, g in [(0.03, 349.2, 0.85), (0.18, 233.1, 0.85)]:
        tt = t_arr(0.30)
        f_curve = f * (1 - 0.045 * (tt / 0.30))
        ph = 2 * np.pi * np.cumsum(f_curve) / SR
        y = (np.sin(ph) + 0.15 * np.sin(2 * ph)) * env_exp(tt, 0.13, 0.010)
        add(b, y, st, gain=g)
    return b


def s_riser():
    b = stereo(np.zeros(int(0.60 * SR)))
    dur = 0.55
    t = t_arr(dur)
    # нарастающий воздушный «вжух»: три полосы с нарастающей яркостью
    n = len(t)
    attack = np.power(t / dur, 1.7) * env_attack(t, 0.02) * np.exp(-np.maximum(0, t - 0.47) / 0.035)
    lo = bp(noise(n, "pink"), 280, 900) * (1 - t / dur)
    mid = bp(noise(n, "pink"), 700, 2400) * np.sin(np.pi * np.minimum(1, t / dur))
    hi = bp(noise(n), 1900, 6200) * np.power(t / dur, 1.4)
    add(b, (0.85 * lo + 1.1 * mid + 0.95 * hi) * attack, 0.0, gain=0.65, width=0.45)
    # лёгкий восходящий обертон + пульсация
    f = 150 + 520 * (t / dur) ** 1.6
    ph = 2 * np.pi * np.cumsum(f) / SR
    shimmer = np.sin(ph) * 0.10 * attack * (0.7 + 0.3 * np.sin(2 * np.pi * 16 * t))
    add(b, shimmer, 0.0, gain=0.55)
    # финальный мягкий щелчок запуска
    t2 = t_arr(0.06)
    add(b, modal(t2, [260, 620], [1, 0.35], [0.018, 0.01]), 0.02, gain=0.25)
    return b


def s_open_pack():
    """Реалистичное вскрытие упаковки: целлофан →(zip) отрыв шва → фойл → поп → аккорд."""
    dur = 0.92
    b = stereo(np.zeros(int(dur * SR)))

    # 1) 0.00–0.16: сминаем пакет руками — плотный целлофановый шорох
    add(b, crinkle(0.17, 1800, 7800, density=85, bright=0.85), 0.00, gain=0.85, pan=-0.12, width=0.62)
    add(b, crinkle(0.10, 900, 4200, density=35, bright=0.5), 0.03, gain=0.45, pan=0.08, width=0.45)

    # 2) 0.13 и 0.17: два «пик-пик» — зацепили надрез / застёжку
    for st, f, g, pan in [(0.125, 3100, 0.65, -0.20), (0.168, 3900, 0.75, 0.18)]:
        t = t_arr(0.04)
        tick = modal(t, [f, f * 1.62, f * 2.3], [1.0, 0.55, 0.25], [0.007, 0.005, 0.003], 0.0004)
        tick += bp(noise(len(t)), 2000, 9500) * env_exp(t, 0.003, 0.0003)
        add(b, tick, st, gain=g, pan=pan)

    # 3) 0.18–0.48: отрыв запаянного шва — нарастающий «ззззрррп» с микрозацепами
    pdur = 0.30
    n = int(pdur * SR)
    t = t_arr(pdur)
    base = noise(n, "pink")
    low = bp(base, 1100, 2900)
    mid = bp(base, 2700, 5800)
    hi = bp(noise(n), 5000, 11000)
    u = np.minimum(1.0, t / pdur)
    wlow = np.clip(1 - u * 1.1, 0, 1)
    wmid = np.sin(np.pi * u) ** 0.6
    whi = np.clip((u - 0.10) / 0.90, 0, 1)
    # неровный ритм разрыва: быстрые микро-щелчки на фоне непрерывного шелеста
    rip_mod = 0.60 + 0.40 * np.abs(np.sin(2 * np.pi * (31 * t + 4.0 * t * t)))
    rip_mod *= 0.75 + 0.25 * np.sin(2 * np.pi * 8.1 * t + 0.5)
    peel = (0.85 * low * wlow + 1.35 * mid * wmid + 1.15 * hi * whi) * rip_mod
    peel *= env_attack(t, 0.010) * np.minimum(1, (pdur - t) / 0.030)
    add(b, peel, 0.18, gain=1.05, pan=-0.08, width=0.65)
    add(b, crinkle(pdur, 2600, 10500, density=110, bright=0.9), 0.18, gain=0.60, width=0.70)
    # отдельные хрустящие разрывы вдоль шва
    for st in [0.205, 0.255, 0.305, 0.365, 0.425]:
        t = t_arr(0.022)
        snap = bp(noise(len(t)), 3000, 10000) * env_exp(t, 0.002, 0.0003)
        snap += modal(t, [4200, 6800], [1.0, 0.5], [0.004, 0.0025], 0.0003) * 0.5
        add(b, snap, st, gain=rng.uniform(0.35, 0.65), pan=rng.uniform(-0.35, 0.35))

    # 4) 0.44–0.68: раздвигаем фойловые края — шелест + металлический блеск
    foil = crinkle(0.24, 3000, 12000, density=130, bright=1.15)
    add(b, foil, 0.44, gain=0.80, pan=0.10, width=0.75)
    for st, f, g in [(0.48, 5400, 0.07), (0.54, 6600, 0.06), (0.60, 7800, 0.05)]:
        t = t_arr(0.09)
        add(b, bell(t, f, 0.032), st, gain=g, pan=rng.uniform(-0.3, 0.3))

    # 5) 0.66: мягкий «поп» при полном раскрытии пакета
    add(b, pop_sound(0.12, 230, 78), 0.655, gain=1.10, width=0.25)
    t = t_arr(0.10)
    add(b, bp(noise(len(t)), 900, 3600) * env_exp(t, 0.018, 0.001), 0.655, gain=0.40, width=0.5)

    # 6) 0.70–0.92: короткий тёплый праздничный аккорд (фонарь награды)
    for st, f, g, pan in [(0.70, 1046.5, 0.22, -0.22), (0.735, 1318.5, 0.20, 0.20),
                          (0.77, 1568.0, 0.18, -0.08), (0.805, 2093.0, 0.14, 0.0)]:
        t = t_arr(0.18)
        add(b, bell(t, f, 0.075), st, gain=g, pan=pan)
    return b


def s_wheel_tick():
    b = stereo(np.zeros(int(0.05 * SR)))
    t = t_arr(0.045)
    click = modal(t, [2250, 3950, 6100], [1.0, 0.62, 0.28], [0.0055, 0.004, 0.0025], 0.0003)
    body = modal(t, [340, 710], [0.45, 0.22], [0.011, 0.006], 0.0005)
    imp = bp(noise(len(t)), 1600, 8500) * env_exp(t, 0.0025, 0.0002)
    add(b, click + body + 0.65 * imp, gain=0.8)
    return b


def s_plant():
    b = stereo(np.zeros(int(0.32 * SR)))
    # земля / семечко
    t = t_arr(0.09)
    plop_f = 95 + 120 * np.exp(-t / 0.02)
    plop = np.sin(2 * np.pi * np.cumsum(plop_f) / SR) * env_exp(t, 0.025, 0.002)
    add(b, plop, 0.0, gain=0.65)
    soil = crinkle(0.14, 350, 2200, density=65)
    add(b, lp(soil, 2400), 0.015, gain=0.65, width=0.35)
    add(b, crinkle(0.10, 2200, 6000, density=35), 0.13, gain=0.20, width=0.4)
    return b


def s_water():
    b = stereo(np.zeros(int(0.50 * SR)))
    n = int(0.45 * SR)
    t = t_arr(0.45)
    # льющаяся вода + пузырьки
    stream = bp(noise(n, "pink"), 450, 3600) * env_attack(t, 0.02) * np.minimum(1, (0.45 - t) / 0.09)
    stream *= 0.8 + 0.2 * np.sin(2 * np.pi * 11 * t)
    add(b, stream, 0.0, gain=0.75, width=0.5)
    for _ in range(14):
        st = rng.uniform(0.02, 0.38)
        dur = rng.uniform(0.025, 0.06)
        tt = t_arr(dur)
        f = rng.uniform(420, 950) * (1 + 1.1 * tt / dur)
        drop = np.sin(2 * np.pi * np.cumsum(f) / SR) * env_exp(tt, dur * 0.25, 0.002)
        add(b, drop, st, gain=rng.uniform(0.12, 0.30), pan=rng.uniform(-0.4, 0.4))
    splash = bp(noise(int(0.08 * SR)), 1200, 6000) * env_exp(t_arr(0.08), 0.02, 0.002)
    add(b, splash, 0.0, gain=0.35, width=0.55)
    return b


def s_harvest():
    b = stereo(np.zeros(int(0.46 * SR)))
    add(b, crinkle(0.16, 1400, 6200, density=70), 0.0, gain=0.45, width=0.55)
    t = t_arr(0.10)
    pluck = modal(t, [620, 1480], [1.0, 0.4], [0.022, 0.010], 0.001)
    add(b, pluck, 0.0, gain=0.45)
    for st, f, pan in [(0.08, 784.0, -0.12), (0.16, 1046.5, 0.14)]:
        tt = t_arr(0.25)
        add(b, marimba(tt, f, 0.13), st, gain=0.65, pan=pan)
    return b


def s_till():
    b = stereo(np.zeros(int(0.34 * SR)))
    t = t_arr(0.26)
    scrape = bp(noise(len(t), "pink"), 220, 1600) * env_exp(t, 0.085, 0.006)
    grit = crinkle(0.22, 900, 4200, density=85)
    add(b, scrape, 0.0, gain=0.95, width=0.35)
    add(b, grit, 0.0, gain=0.45, width=0.45)
    t2 = t_arr(0.16)
    f = 65 + 75 * np.exp(-t2 / 0.025)
    thud = np.sin(2 * np.pi * np.cumsum(f) / SR) * env_exp(t2, 0.038, 0.002)
    add(b, thud, 0.01, gain=0.75)
    return b


def s_sleep():
    b = stereo(np.zeros(int(0.95 * SR)))
    add(b, bp(noise(int(0.85 * SR), "pink"), 200, 1100) * env_exp(t_arr(0.85), 0.35, 0.08),
        0.0, gain=0.10, width=0.6)
    for st, f, pan in [(0.0, 784.0, -0.18), (0.16, 659.3, 0.15), (0.32, 523.25, -0.05)]:
        t = t_arr(0.55)
        add(b, bell(t, f, 0.26), st, gain=0.52, pan=pan, width=0.25)
    return b


def s_level():
    b = stereo(np.zeros(int(0.95 * SR)))
    notes = [(523.25, 0.0, -0.25), (659.25, 0.075, 0.20),
             (783.99, 0.15, -0.10), (1046.5, 0.235, 0.22)]
    for f, st, pan in notes:
        t = t_arr(0.60)
        add(b, marimba(t, f, 0.24, 0.5) + 0.38 * bell(t, f, 0.30), st, gain=0.58, pan=pan, width=0.2)
    add(b, crinkle(0.25, 5000, 11000, density=30), 0.24, gain=0.08, width=0.5)
    return b


def s_egg():
    b = stereo(np.zeros(int(0.30 * SR)))
    t = t_arr(0.06)
    crack = modal(t, [2600, 4100, 6300], [1.0, 0.6, 0.3], [0.007, 0.005, 0.003], 0.0004)
    crack += bp(noise(len(t)), 2000, 9000) * env_exp(t, 0.003, 0.0003)
    add(b, crack, 0.0, gain=0.65, pan=-0.08)
    add(b, crack * 0.55, 0.045, gain=0.6, pan=0.10)
    t2 = t_arr(0.22)
    add(b, bell(t2, 1318.5, 0.09), 0.055, gain=0.35)
    return b


def s_buy():
    b = stereo(np.zeros(int(0.40 * SR)))
    t = t_arr(0.16)
    coin = modal(t, [2350, 3300, 4900], [1.0, 0.6, 0.3], [0.055, 0.04, 0.025], 0.0008)
    add(b, coin, 0.0, gain=0.52, pan=-0.16)
    add(b, crinkle(0.12, 1600, 6000, density=45), 0.04, gain=0.22, width=0.45)
    for st, f, pan in [(0.05, 659.3, 0.0), (0.125, 880.0, 0.16)]:
        tt = t_arr(0.24)
        add(b, marimba(tt, f, 0.11), st, gain=0.62, pan=pan)
    return b


def s_buy_err():
    b = stereo(np.zeros(int(0.32 * SR)))
    for st, f, g in [(0.0, 330, 1.0), (0.105, 255, 0.9)]:
        t = t_arr(0.14)
        y = modal(t, [f, f * 2.1, f * 3.4], [1.0, 0.35, 0.12], [0.04, 0.022, 0.012], 0.002)
        add(b, y, st, gain=g)
    return b


def s_day():
    b = stereo(np.zeros(int(0.80 * SR)))
    add(b, bp(noise(int(0.72 * SR), "pink"), 300, 2200) * env_exp(t_arr(0.72), 0.30, 0.09),
        0.0, gain=0.13, width=0.7)
    # два-три утренних щебета
    for st, f0, f1, dur, pan in [(0.06, 2600, 3900, 0.11, -0.28),
                                 (0.20, 3100, 4300, 0.10, 0.25),
                                 (0.34, 2400, 3500, 0.12, -0.10)]:
        t = t_arr(dur)
        f = f0 + (f1 - f0) * np.sin(np.pi * t / dur) + 120 * np.sin(2 * np.pi * 28 * t)
        ph = 2 * np.pi * np.cumsum(f) / SR
        chirp = np.sin(ph) * env_exp(t, dur * 0.38, 0.008)
        add(b, chirp, st, gain=0.42, pan=pan)
    return b


def s_chicken():
    b = stereo(np.zeros(int(0.42 * SR)))
    for st, f0, f1, g in [(0.0, 820, 490, 1.0), (0.115, 760, 450, 0.85), (0.235, 690, 420, 0.65)]:
        dur = 0.095
        f = lambda u, a=f0, c=f1: a + (c - a) * u ** 0.7
        v = formant_voice(dur, f, [(1180, 6, 1.0), (2450, 9, 0.55), (3600, 10, 0.22)],
                          vib=(18, 12), breath=0.10)
        v *= env_exp(t_arr(dur), 0.032, 0.004)
        add(b, v, st, gain=0.85 * g, pan=rng.uniform(-0.15, 0.15))
        t = t_arr(0.018)
        add(b, bp(noise(len(t)), 2200, 6500) * env_exp(t, 0.005, 0.0005), st, gain=0.38 * g)
    return b


def s_cow():
    b = stereo(np.zeros(int(1.05 * SR)))
    dur = 0.92
    def f0(u):
        t = dur * u
        return 135 + 18 * np.sin(np.pi * np.minimum(1, t / 0.22)) - 30 * (t / dur) ** 1.6
    v = formant_voice(dur, f0, [(460, 5, 1.0), (980, 8, 0.65), (2350, 10, 0.25)],
                      vib=(5.2, 2.8), breath=0.08)
    env = env_attack(t_arr(dur), 0.085) * np.minimum(1, (dur - t_arr(dur)) / 0.18)
    add(b, v * env, 0.0, gain=0.85, width=0.22)
    return b


def s_pig():
    b = stereo(np.zeros(int(0.44 * SR)))
    for st, g in [(0.0, 1.0), (0.19, 0.85)]:
        dur = 0.15
        def f0(u):
            return 175 - 45 * u + 9 * np.sin(2 * np.pi * 22 * dur * u)
        v = formant_voice(dur, f0, [(510, 5, 1.0), (1150, 7, 0.55), (1950, 9, 0.22)],
                          trem=0.55, breath=0.18)
        v *= env_exp(t_arr(dur), 0.055, 0.008)
        add(b, v, st, gain=g, pan=rng.uniform(-0.1, 0.1))
        sn = bp(noise(int(0.08 * SR)), 500, 1800) * env_exp(t_arr(0.08), 0.025, 0.004)
        add(b, sn, st, gain=0.35 * g, width=0.2)
    return b


def s_sheep():
    b = stereo(np.zeros(int(0.78 * SR)))
    dur = 0.66
    def f0(u):
        t = dur * u
        return 420 + 50 * np.sin(np.pi * np.minimum(1, t / 0.25)) - 75 * (t / dur) ** 1.4
    v = formant_voice(dur, f0, [(820, 6, 1.0), (1850, 9, 0.55), (3100, 10, 0.2)],
                      vib=(8.8, 24), breath=0.14, trem=0.18)
    v *= env_attack(t_arr(dur), 0.035) * np.minimum(1, (dur - t_arr(dur)) / 0.14)
    add(b, v, 0.0, gain=0.8, width=0.25)
    return b


def s_bee():
    dur = 0.68
    b = stereo(np.zeros(int(dur * SR)))
    t = t_arr(dur)
    f = 202 + 12 * np.sin(2 * np.pi * 0.8 * t) + 8 * np.sin(2 * np.pi * 31 * t)
    ph = 2 * np.pi * np.cumsum(f) / SR
    src = np.zeros(len(t))
    for k in range(1, 15):
        src += (1 / k) * np.sin(k * ph)
    buzz = bp(src, 620, 2400, order=2)
    trem = 0.72 + 0.28 * np.sin(2 * np.pi * 14 * t)
    env = env_attack(t, 0.07) * np.minimum(1, (dur - t) / 0.13)
    wing = bp(noise(len(t), "pink"), 1400, 5500) * 0.22 * trem
    pan = 0.25 * np.sin(2 * np.pi * 1.5 * t)
    left = (buzz * trem + wing) * env * np.cos((pan + 1) * np.pi / 4)
    right = (buzz * trem + wing) * env * np.sin((pan + 1) * np.pi / 4)
    b[:, 0] += left * 0.75
    b[:, 1] += right * 0.75
    return b


SOUNDS = {
    "tap": s_tap,
    "collect": s_collect,
    "coin": s_coin,
    "error": s_error,
    "win": s_win,
    "lose": s_lose,
    "pack_fail": s_pack_fail,
    "riser": s_riser,
    "open_pack": s_open_pack,
    "wheel_tick": s_wheel_tick,
    "chicken": s_chicken,
    "cow": s_cow,
    "pig": s_pig,
    "sheep": s_sheep,
    "bee": s_bee,
    "plant": s_plant,
    "water": s_water,
    "harvest": s_harvest,
    "till": s_till,
    "sleep": s_sleep,
    "level": s_level,
    "egg": s_egg,
    "buy": s_buy,
    "buyErr": s_buy_err,
    "day": s_day,
}


def encode(name, wav):
    outs = [
        (".ogg", ["-c:a", "libvorbis", "-q:a", "5"]),
        (".mp3", ["-c:a", "libmp3lame", "-b:a", "128k"]),
        (".webm", ["-c:a", "libopus", "-b:a", "96k"]),
    ]
    for ext, opts in outs:
        dst = os.path.join(OUT, name + ext)
        cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", wav] + opts + [dst]
        subprocess.run(cmd, check=True)
        yield dst


def main():
    os.makedirs(TMP, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    for name, fn in SOUNDS.items():
        sig = loudness_max(fn(), target=-14.0, peak_ceil=0.88)
        peak = float(np.max(np.abs(sig)))
        rms = float(np.sqrt(np.mean(sig ** 2)))
        wav = os.path.join(TMP, name + ".wav")
        pcm = np.clip(sig * 32767, -32768, 32767).astype(np.int16)
        # wave Doctrine
        import wave
        with wave.open(wav, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        paths = list(encode(name, wav))
        sizes = ", ".join("%s=%.1fK" % (os.path.splitext(p)[1], os.path.getsize(p) / 1024) for p in paths)
        print("%-11s dur=%.2fs peak=%.3f rms=%.3f  %s" % (name, len(sig) / SR, peak, rms, sizes))
    # убираем временные wav, чтобы не занимать место
    for f in os.listdir(TMP):
        os.remove(os.path.join(TMP, f))
    os.rmdir(TMP)
    print("Готово:", len(SOUNDS), "звуков,", len(SOUNDS) * 3, "файлов")


if __name__ == "__main__":
    main()
