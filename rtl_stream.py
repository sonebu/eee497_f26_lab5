# The machinery behind live_anf.py: the dongle, the radio around your notch, the
# measurements, the sound and the files. You do not have to read or change it.
#
# Dongle    One rtl_sdr process, read through a pipe into a ring buffer that
#           holds the last 4 s. Every sample has a running index, so the program
#           knows how far it is behind the dongle.
# Receiver  One block at a time, the way a radio does it: shift the station to
#           0 Hz, low-pass, keep every DECIM-th sample (into your notch). Then
#           FM to audio: the phase step from one sample to the next, low-pass,
#           keep every AUDIO_DECIM-th sample (once for the input, once for the
#           output of your notch). Every step keeps what it needs from the end
#           of one block for the start of the next: the mixer's phase, the
#           filters' memory, the last sample for the FM step. Your notch has to
#           do the same.
# Meter     Where the interferer is, where your notch is, how much of the
#           interferer is gone, and how much of the station is kept.
# Speaker   The audio, played as it comes.

import collections
import importlib.util
import os
import subprocess
import sys
import threading
import time
import wave

import numpy as np

import lab5_config as cfg

SUB_N = cfg.BLOCK_N // 40          # the interferer is measured every 2.5 ms (it moves fast)


def load(path):
    """anf_student.py, or another file with notch_block() and MU (--solution)."""
    spec = importlib.util.spec_from_file_location("solution", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "MU"):
        raise SystemExit(f"{path} has no MU: put the step size at its top, e.g. MU = 1e-3")
    return module


# ------------------------------------------------------------------ the dongle

class Dongle:
    def __init__(self, device, gain_db, record_s=0):
        if gain_db <= 0:
            raise SystemExit("--gain 0 is the automatic gain in rtl_sdr: give 1 or more")
        self.fs = cfg.FS_RX
        self.n_ring = 4 * self.fs                        # the last 4 s
        self.ring = np.zeros(2 * self.n_ring, np.uint8)  # I, Q, I, Q, ... as rtl_sdr writes them
        self.count = 0                                   # samples received so far
        self.next = None                                 # where next_block() reads
        self.jumps = 0                                   # times it fell more than the ring behind
        self.clipped = self.received = 0
        self.log = collections.deque(maxlen=20)          # what rtl_sdr prints
        self.record = []                                 # raw bytes kept for --record
        self.record_left = 2 * int(record_s * self.fs)
        cmd = [cfg.RTL_SDR, "-d", str(device), "-f", str(cfg.RTL_CENTER_HZ),
               "-s", str(self.fs), "-g", str(gain_db), "-"]
        if cfg.REPLAY:                                  # a recording, played by play_iq.py
            here = os.path.dirname(os.path.abspath(__file__))
            cmd = [sys.executable, os.path.join(here, "play_iq.py"), cfg.REPLAY]
        try:
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        except OSError as e:
            raise SystemExit(f"could not start {cfg.RTL_SDR} ({e}). Give its path with --rtl-sdr.")
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: [self.log.append(line.decode(errors="replace").strip())
                                         for line in self.proc.stderr], daemon=True).start()
        t0 = time.monotonic()
        while self.count < self.fs:                     # wait for the first second
            if time.monotonic() - t0 > 5:
                self.stop()
                raise SystemExit(f"dongle {device}: no samples. rtl_sdr said:\n    " + "\n    ".join(self.log))
            time.sleep(0.1)

    def _read(self):
        text_mode = os.name == "nt" and not cfg.REPLAY
        cr = odd = b""
        while True:
            chunk = os.read(self.proc.stdout.fileno(), 1 << 16)
            if not chunk:
                return
            if text_mode:
                # rtl_sdr.exe leaves its output in text mode, so Windows writes every
                # byte 10 as the two bytes 13, 10. Take the 13s out again. A 10
                # without its 13 means this rtl_sdr.exe writes binary after all.
                chunk, cr = cr + chunk, b""
                if chunk.count(b"\n") > chunk.count(b"\r\n"):
                    text_mode = False
                else:
                    if chunk.endswith(b"\r"):
                        chunk, cr = chunk[:-1], b"\r"
                    chunk = chunk.replace(b"\r\n", b"\n")
            chunk, odd = odd + chunk, b""
            if len(chunk) % 2:                          # keep I and Q together
                chunk, odd = chunk[:-1], chunk[-1:]
            self._push(np.frombuffer(chunk, np.uint8))

    def _push(self, a):
        i = 2 * (self.count % self.n_ring)
        k = min(len(a), len(self.ring) - i)
        self.ring[i:i + k] = a[:k]
        self.ring[:len(a) - k] = a[k:]
        self.clipped += np.count_nonzero((a == 0) | (a == 255))
        self.received += len(a)
        self.count += len(a) // 2
        if self.record_left > 0:
            self.record.append(a[:self.record_left].copy())
            self.record_left -= len(self.record[-1])

    def get(self, start, n):
        """n complex samples from index start, or None if they are not in the ring."""
        if start < self.count - self.n_ring + self.fs // 4 or start < 0 or start + n > self.count:
            return None
        i = 2 * (start % self.n_ring)
        return raw_to_iq(np.take(self.ring, np.arange(i, i + 2 * n), mode="wrap"))

    def next_block(self, n):
        """The next n samples after the last block, or None if they have not come in
        yet. The first block is the newest one; if the program falls so far behind
        that a block has left the ring, it jumps to the newest one."""
        if self.next is None:
            self.next = self.count - n
        x = self.get(self.next, n)
        if x is None and self.next + n <= self.count:
            self.jumps += 1
            self.next = self.count - n
            x = self.get(self.next, n)
        if x is not None:
            self.next += n
        return x

    def behind_s(self):
        return 0.0 if self.next is None else (self.count - self.next) / self.fs

    def clip_percent(self):
        return 100 * self.clipped / max(self.received, 1)

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        self.proc.terminate()

    def save_recording(self, station_hz):
        os.makedirs(CAPTURES, exist_ok=True)
        path = os.path.join(CAPTURES, time.strftime("recording_%H%M%S.npz"))
        np.savez(path, raw=np.concatenate(self.record), station_hz=station_hz,
                 center_hz=cfg.RTL_CENTER_HZ, fs=cfg.FS_RX)
        return path


def raw_to_iq(raw):
    """rtl_sdr bytes (I, Q, I, Q, ...) to complex samples."""
    raw = raw.astype(np.float32) - 127.5
    return (raw[0::2] + 1j * raw[1::2]) / 127.5


# ------------------------------------------------------------ the radio

def lowpass(n_taps, cutoff_hz, fs):
    """A windowed sinc (Lecture 5): the low-pass FIR, gain 1 at 0 Hz."""
    m = np.arange(n_taps) - (n_taps - 1) / 2
    h = np.sinc(2 * cutoff_hz / fs * m) * np.hamming(n_taps)
    return h / np.sum(h)


class Decimator:
    """Low-pass and keep every k-th sample, block after block, as if it were one long signal.
    The last len(h) - 1 inputs of a block are kept for the start of the next one."""

    def __init__(self, h, k, dtype):
        self.h, self.k = h[::-1].copy(), k
        self.tail = np.zeros(len(h) - 1, dtype)

    def __call__(self, x):
        xx = np.concatenate([self.tail, x])
        self.tail = xx[len(x):]
        windows = np.lib.stride_tricks.sliding_window_view(xx, len(self.h))[::self.k]
        return windows @ self.h


class Chain:
    """Into the notch: the dongle's samples to the station at 0 Hz, FS samples per second."""

    def __init__(self, station_hz):
        self.station_hz = round(float(station_hz))     # whole Hz, so the mixer repeats every second
        self.n = 0                                      # dongle samples so far, for the mixer's phase
        self.dec = Decimator(lowpass(129, cfg.CHANNEL_HZ, cfg.FS_RX), cfg.DECIM, complex)

    def channel(self, x):
        k = (self.n + np.arange(len(x))) % cfg.FS_RX
        self.n += len(x)
        return self.dec(x * np.exp(-2j * np.pi * self.station_hz * k / cfg.FS_RX))


class FMAudio:
    """Out of the notch: FM to audio. The phase step between samples, scaled to the
    deviation, then low-pass and AUDIO_DECIM. One of these per output, since each
    keeps its own last sample and filter memory."""

    def __init__(self):
        self.last = 1 + 0j
        self.dec = Decimator(lowpass(129, cfg.AUDIO_HZ, cfg.FS), cfg.AUDIO_DECIM, float)
        self.dc = 0.0                                   # a station a little off frequency leaves an offset

    def __call__(self, y):
        y = np.asarray(y, complex)
        prev = np.concatenate([[self.last], y[:-1]])
        self.last = y[-1]
        d = np.angle(y * np.conj(prev)) * cfg.FS / (2 * np.pi * cfg.DEVIATION_HZ)
        a = self.dec(d)
        self.dc = 0.95 * self.dc + 0.05 * np.mean(a)
        return a - self.dc


class Receiver:
    """The station in, the audio out: the radio around your notch."""

    def __init__(self, station_hz):
        self.chain = Chain(station_hz)
        self.fm_in, self.fm_out = FMAudio(), FMAudio()
        self.audio_in, self.audio_out = [], []          # all of it, for the WAVs

    def channel(self, x):
        return self.chain.channel(x)

    def audio(self, x, y):
        """Audio of the notch's input and of its output, for this block."""
        self.audio_in.append(self.fm_in(x))
        self.audio_out.append(self.fm_out(y))
        return self.audio_in[-1], self.audio_out[-1]


# ------------------------------------------------------------ measuring

def spectrum_db(x):
    """Hann-windowed spectrum of x in dB, 0 Hz in the middle, and its frequencies in kHz."""
    w = np.hanning(len(x))
    p = np.abs(np.fft.fftshift(np.fft.fft(np.asarray(x) * w))) ** 2 / np.sum(w) ** 2
    return np.fft.fftshift(np.fft.fftfreq(len(x), 1 / cfg.FS)) / 1e3, 10 * np.log10(p + 1e-20)


def tone_at(x, hz):
    """Power of x at hz (one Hann-windowed DFT value), dB."""
    w = np.hanning(len(x))
    m = np.arange(len(x))
    return 10 * np.log10(np.abs(np.sum(x * w * np.exp(-2j * np.pi * hz * m / cfg.FS))) ** 2
                         / np.sum(w) ** 2 + 1e-20)


def peak_hz(x, fs=cfg.FS):
    """The strongest tone in x, with the three-bin parabola of Lecture 6."""
    p = np.abs(np.fft.fft(x * np.hanning(len(x)), 4 * len(x))) ** 2
    f = np.fft.fftfreq(len(p), 1 / fs)
    band = np.flatnonzero(np.abs(f) < cfg.CHANNEL_HZ)
    k = band[np.argmax(p[band])]
    a, b, c = np.log(p[[k - 1, k, (k + 1) % len(p)]] + 1e-30)
    return f[k] + 0.5 * (a - c) / (a - 2 * b + c) * fs / len(p)


class Meter:
    """Every 2.5 ms: where the interferer is (measured on the input), where the
    notch is (from z0), and how much of the interferer is gone. Every block: how
    much of the station is kept away from the interferer."""

    def __init__(self):
        self.t, self.tone_hz, self.notch_hz, self.supp_db, self.kept_db = [], [], [], [], []
        self.n = 0

    def add(self, x, y, z0s):
        y, z0s = np.asarray(y, complex), np.asarray(z0s, complex)
        t, tone, notch, supp = [], [], [], []
        p_in = p_out = 0.0
        f = np.fft.fftfreq(SUB_N, 1 / cfg.FS)
        for i in range(0, len(x) - SUB_N + 1, SUB_N):
            a, b = x[i:i + SUB_N], y[i:i + SUB_N]
            hz = peak_hz(a)
            t.append((self.n + i + SUB_N / 2) / cfg.FS)
            tone.append(hz)
            notch.append(cfg.FS * np.angle(z0s[i + SUB_N // 2]) / (2 * np.pi))
            supp.append(tone_at(a, hz) - tone_at(b, hz))
            away = (np.abs(f) < 0.8 * cfg.CHANNEL_HZ) & (np.abs(f - hz) > 1000)
            p_in += np.sum(np.abs(np.fft.fft(a))[away] ** 2)
            p_out += np.sum(np.abs(np.fft.fft(b))[away] ** 2)
        # stored together at the end, so a Ctrl-C halfway leaves no block half in
        self.t += t
        self.tone_hz += tone
        self.notch_hz += notch
        self.supp_db += supp
        self.kept_db.append(10 * np.log10(p_out / p_in))
        self.n += len(x)

    def last(self, seconds):
        """The last few seconds: times, interferer and notch in kHz, suppression."""
        k = int(seconds * cfg.FS / SUB_N)
        return (self.t[-k:], np.array(self.tone_hz[-k:]) / 1e3,
                np.array(self.notch_hz[-k:]) / 1e3, self.supp_db[-k:])

    def report(self, label, skip_s=1.0):
        t = np.array(self.t)
        late = t > skip_s
        supp = np.array(self.supp_db)
        err = np.array(self.notch_hz) - np.array(self.tone_hz)
        first = np.mean(supp[~late]) if np.any(~late) else np.nan
        print(f"\n{label}")
        print(f"  suppression, first second   {first:6.1f} dB")
        print(f"  suppression, after that     {np.mean(supp[late]):6.1f} dB")
        print(f"  station kept                {np.mean(self.kept_db[int(skip_s / cfg.BLOCK_S):]):6.1f} dB"
              "   (0 dB is all of it)")
        print(f"  notch minus interferer      {np.median(err[late]):+6.0f} Hz median, "
              f"{np.sqrt(np.mean(err[late] ** 2)):.0f} Hz rms")


def zoom(tone_khz):
    """Plot limits around where the interferer has been, in kHz."""
    lo, hi = np.percentile(tone_khz, [2, 98])
    return lo - 1.5, hi + 1.5


# ------------------------------------------------------------ scan

def station_center(x):
    """Middle of the station, from its spectrum: the frequency with half of its power
    below it. The interferer is narrow, so the strongest bins are clipped first."""
    n = 4096
    blocks = x[:len(x) // n * n].reshape(-1, n)
    p = np.fft.fftshift(np.mean(np.abs(np.fft.fft(blocks * np.hanning(n), axis=1)) ** 2, axis=0))
    f = np.fft.fftshift(np.fft.fftfreq(n, 1 / cfg.FS_RX))
    band = np.abs(f - cfg.STATION_RX_HZ) < 40_000
    floor = np.median(p)
    q = np.clip(np.clip(p[band], None, np.percentile(p[band], 90)) - 2 * floor, 0, None)
    c = np.cumsum(q)
    return float(np.interp(c[-1] / 2, c, f[band])), 10 * np.log10(np.sum(p[band]) / floor / np.sum(band))


def scan_line(dongle):
    """One line of scan, from the last 3 s (two sweeps of the interferer, so S does
    not follow it), or None while the first 3 s are coming in."""
    n = 3 * cfg.FS_RX
    x = dongle.get(dongle.count - n, n)
    if x is None:
        return None
    s, snr = station_center(x)
    xc = Chain(s).channel(x)[200:]
    hz = np.array([peak_hz(xc[i:i + SUB_N]) for i in range(0, len(xc) - SUB_N + 1, SUB_N)])
    f = np.fft.fftfreq(SUB_N, 1 / cfg.FS)
    tone = total = 0.0
    for i, h in zip(range(0, len(xc), SUB_N), hz):   # the interferer: +-1.5 kHz around its peak
        p = np.abs(np.fft.fft(xc[i:i + SUB_N] * np.hanning(SUB_N))) ** 2
        tone += np.sum(p[np.abs(f - h) < 1500])
        total += np.sum(p)
    over = 10 * np.log10(tone / max(total - tone, 1e-12))
    return (f"S = {s:8.0f} Hz ({snr:4.1f} dB over the noise)   interferer {np.mean(hz):+6.0f} Hz from S, "
            f"from {hz.min():+6.0f} to {hz.max():+6.0f}, {over:+5.1f} dB over the station   "
            f"clip {dongle.clip_percent():.3f} %")


# ------------------------------------------------------------ sound and files

class Speaker:
    """The audio, played as it comes: through sounddevice if it is there, else through
    aplay (Linux), else not at all (the WAVs are still saved)."""

    def __init__(self):
        self.q, self.buf = [], np.zeros(0, np.float32)
        self.stream = self.aplay = None
        try:
            import sounddevice as sd
            self.stream = sd.OutputStream(samplerate=cfg.AUDIO_FS, channels=1, dtype="float32",
                                          callback=self._fill, blocksize=1024)
            self.stream.start()
            return
        except Exception as e:      # no module, or no sound card
            why = e
        try:
            self.aplay = subprocess.Popen(["aplay", "-q", "-t", "raw", "-f", "S16_LE", "-c", "1",
                                           "-r", str(cfg.AUDIO_FS), "--buffer-time=300000"],
                                          stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            print(f"no sound ({why}). pip install sounddevice to hear it live. The WAVs are still saved.")

    def _fill(self, out, frames, *_):
        while len(self.buf) < frames and self.q:
            self.buf = np.concatenate([self.buf, self.q.pop(0)])
        k = min(frames, len(self.buf))
        out[:k, 0] = self.buf[:k]
        out[k:, 0] = 0
        self.buf = self.buf[k:]

    def play(self, a):
        if self.aplay is not None:
            try:
                self.aplay.stdin.write((0.3 * 32000 / 3 * np.clip(a, -3, 3)).astype("<i2").tobytes())
                self.aplay.stdin.flush()
            except OSError:
                self.aplay = None
        if self.stream is not None:
            self.q.append((0.3 / 3 * np.clip(a, -3, 3)).astype(np.float32))
            while len(self.q) > 5:          # more than half a second waiting: drop, keep it live
                self.q.pop(0)

    def stop(self):
        if self.stream is not None:
            self.stream.stop()
        if self.aplay is not None:
            self.aplay.terminate()


CAPTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "captures")


def write_wav(path, a):
    """16-bit mono WAV at AUDIO_FS, with the standard library's wave module."""
    a = np.concatenate(a) if len(a) else np.zeros(1)
    a = np.clip(np.nan_to_num(a) / 3, -1, 1)        # 3 is full deviation and more: the same scale for every file
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(cfg.AUDIO_FS)
        w.writeframes((32000 * a).astype("<i2").tobytes())


def save(name, rx, meter, mu, fixed_hz, off):
    """The audio without and with the notch as WAVs, and the measurements as .npz.
    Returns the path without its ending."""
    os.makedirs(CAPTURES, exist_ok=True)
    base = os.path.join(CAPTURES, name)
    write_wav(base + "_in.wav", rx.audio_in)
    write_wav(base + "_out.wav", rx.audio_out)
    np.savez(base + ".npz", t=meter.t, tone_hz=meter.tone_hz, notch_hz=meter.notch_hz,
             suppression_db=meter.supp_db, kept_db=meter.kept_db, mu=mu, rho=cfg.RHO,
             fixed_hz=np.nan if fixed_hz is None else fixed_hz, off=off)
    return base
