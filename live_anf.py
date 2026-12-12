# Lab 5: clean an FM station of an interferer, live.
#
#   python live_anf.py scan                       the station's frequency S, and the interferer
#   python live_anf.py live --station-hz S        the live window, with the audio
#   python live_anf.py run --replay FILE.npz      a recording through your notch, as fast as it
#                                                 goes: the numbers, a plot and the audio as WAV
#
#   --fixed-hz F      the fixed notch: z0 at F Hz from the station, and MU set to 0
#   --off             no notch (the output is the input)
#   --record 30       live: keep the first 30 s of what the dongle gives, as a recording
#   --replay FILE     live: a recording in place of the dongle
#   --gain 30         a lower dongle gain, if scan shows clip above 0.1 % (never 0)
#   --device 0        rtl_sdr device index
#   --rtl-sdr PATH    where rtl_sdr (rtl_sdr.exe) is, if it is not found
#
# Every 0.1 s, one block of the dongle's samples goes through three steps:
#   the station shifted to 0 Hz  ->  notch_block(), yours  ->  FM to audio
# The first and the last are in rtl_stream.py. MU is at the top of anf_student.py,
# RHO in lab5_config.py.
#
# In the live window, press b to hear the station without the notch, and b again
# to hear it with the notch. Every live and run saves both in captures/: _in.wav
# without the notch, _out.wav with it.

import argparse
import time

import numpy as np

import lab5_config as cfg
import rtl_stream

N_RX = cfg.DECIM * cfg.BLOCK_N          # dongle samples in one block of 0.1 s


def setup(args):
    """Your notch, and the state it starts from."""
    sol = rtl_stream.load(args.solution)
    state = {"z0": 0j, "r_prev": 0j}
    if args.fixed_hz is not None:       # the fixed notch: z0 put at F Hz, and no update
        sol.MU = 0.0
        state["z0"] = np.exp(2j * np.pi * args.fixed_hz / cfg.FS)
    return sol, state


def process(x, sol, state, rx, meter, off):
    """One block: the station, your notch, the measurements, the audio."""
    xc = rx.channel(x)                              # the station at 0 Hz, FS samples per second
    if off:
        y, z0s = xc, np.full(len(xc), state["z0"])
    else:
        y, z0s = sol.notch_block(xc, state)         # <-- your function
    meter.add(xc, y, z0s)
    audio_in, audio_out = rx.audio(xc, y)
    return xc, y, audio_in, audio_out


def label(args, mu):
    if args.off:
        return "no notch"
    if args.fixed_hz is not None:
        return f"fixed notch at {args.fixed_hz:+.0f} Hz, rho {cfg.RHO}"
    return f"adaptive notch, mu {mu:g}, rho {cfg.RHO}"


def name(args, mu):
    if args.off:
        return "off"
    if args.fixed_hz is not None:
        return f"fixed_{args.fixed_hz:+.0f}"
    return f"mu{mu:g}"


# ---------------------------------------------------------------- scan

def scan(args):
    dongle = rtl_stream.Dongle(args.device, args.gain)
    print("Every second: the station's frequency S, and the interferer measured from it. Ctrl-C to stop.\n")
    try:
        while True:
            time.sleep(1)
            line = rtl_stream.scan_line(dongle)
            if line:
                print(line, flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        dongle.stop()


# ---------------------------------------------------------------- live

def live(args):
    import matplotlib.pyplot as plt

    sol, state = setup(args)
    dongle = rtl_stream.Dongle(args.device, args.gain, args.record or 0)
    rx, meter, speaker = rtl_stream.Receiver(args.station_hz), rtl_stream.Meter(), rtl_stream.Speaker()
    bypass = [False]                    # b switches it

    # The window: the spectrum into and out of the notch; the interferer and the
    # notch over the last 10 s; how much of the interferer is gone.
    fig, (ax_f, ax_t, ax_s) = plt.subplots(3, 1, figsize=(9, 9), constrained_layout=True)
    line_in, = ax_f.plot([], [], color="0.6", lw=0.8, label="into the notch")
    line_out, = ax_f.plot([], [], color="C0", lw=0.8, label="out of the notch")
    ax_f.set(xlim=(-30, 30), ylim=(-100, 0), xlabel="kHz from the station", ylabel="dB")
    ax_f.legend(loc="upper left", fontsize=8)
    dots, = ax_t.plot([], [], ".", ms=2, color="C1", label="interferer, measured")
    line_z0, = ax_t.plot([], [], "-", color="C0", label="notch, from z0")
    ax_t.set(xlabel="seconds", ylabel="kHz from the station")
    ax_t.legend(loc="upper left", fontsize=8)
    line_s, = ax_s.plot([], [], color="C2", lw=0.8)
    ax_s.set(ylim=(-5, 60), xlabel="seconds", ylabel="suppression, dB")

    def on_key(event):
        if event.key == "b":
            bypass[0] = not bypass[0]
            print("now playing: " + ("WITHOUT the notch" if bypass[0] else "WITH the notch"), flush=True)
    fig.canvas.mpl_connect("key_press_event", on_key)
    print("Click the plot window, then press b to switch between with and without the notch.", flush=True)

    blocks = 0
    try:
        while plt.fignum_exists(fig.number):
            x = dongle.next_block(N_RX)
            if x is None:               # the next block has not come in yet
                if not dongle.alive():
                    ax_f.set_title("rtl_sdr stopped: " + " ".join(dongle.log))
                plt.pause(0.01)
                continue
            xc, y, audio_in, audio_out = process(x, sol, state, rx, meter, args.off)
            speaker.play(audio_in if bypass[0] else audio_out)
            blocks += 1
            if blocks % 3:              # draw every third block (0.3 s)
                continue
            line_in.set_data(*rtl_stream.spectrum_db(xc))
            line_out.set_data(*rtl_stream.spectrum_db(y))
            t, tone_khz, notch_khz, supp_db = meter.last(10)
            dots.set_data(t, tone_khz)
            line_z0.set_data(t, notch_khz)
            line_s.set_data(t, supp_db)
            ax_t.set_ylim(rtl_stream.zoom(tone_khz))
            for ax in (ax_t, ax_s):
                ax.set_xlim(max(0, t[-1] - 10), max(10, t[-1]))
            ax_f.set_title(f"{label(args, sol.MU)}{'   BYPASSED (b)' if bypass[0] else ''}   "
                           f"behind {dongle.behind_s():.2f} s   jumps {dongle.jumps}   "
                           f"clip {dongle.clip_percent():.2f} %")
            ax_s.set_title(f"suppression {np.mean(supp_db[-400:]):.1f} dB over the last second")
            plt.pause(0.001)
    except KeyboardInterrupt:
        pass
    finally:
        dongle.stop()
        speaker.stop()

    if args.record:
        print(f"recording: {dongle.save_recording(args.station_hz)}")
    if meter.t:
        meter.report(label(args, sol.MU))
        print(f"  jumps (fell more than 4 s behind) {dongle.jumps}")
        base = rtl_stream.save("live_" + name(args, sol.MU), rx, meter, sol.MU, args.fixed_hz, args.off)
        print(f"saved {base}_in.wav, _out.wav and .npz")


# ---------------------------------------------------------------- run

def run(args):
    import matplotlib
    matplotlib.use("Agg")               # no window: the plot goes into a file
    import matplotlib.pyplot as plt

    sol, state = setup(args)
    rec = np.load(args.replay)
    x_all = rtl_stream.raw_to_iq(rec["raw"])
    rx, meter = rtl_stream.Receiver(args.station_hz), rtl_stream.Meter()
    for i in range(0, len(x_all) - N_RX + 1, N_RX):
        process(x_all[i:i + N_RX], sol, state, rx, meter, args.off)
    meter.report(label(args, sol.MU))

    tag = args.replay.replace("\\", "/").split("/")[-1].replace(".npz", "")
    base = rtl_stream.save(f"{tag}_{name(args, sol.MU)}", rx, meter, sol.MU, args.fixed_hz, args.off)

    fig, (ax_t, ax_s) = plt.subplots(2, 1, figsize=(9, 6), sharex=True, constrained_layout=True)
    ax_t.plot(meter.t, np.array(meter.tone_hz) / 1e3, ".", ms=2, color="C1", label="interferer, measured")
    ax_t.plot(meter.t, np.array(meter.notch_hz) / 1e3, "-", color="C0", lw=0.8, label="notch, from z0")
    ax_t.set(ylabel="kHz from the station", ylim=rtl_stream.zoom(np.array(meter.tone_hz) / 1e3),
             title=label(args, sol.MU))
    ax_t.legend(loc="upper right", fontsize=8)
    ax_s.plot(meter.t, meter.supp_db, color="C2", lw=0.8)
    ax_s.set(xlabel="seconds", ylabel="suppression, dB", ylim=(-5, 60))
    fig.savefig(base + ".png", dpi=120)
    print(f"saved {base}_in.wav, _out.wav, .npz and .png")


# ---------------------------------------------------------------- start

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["scan", "live", "run"])
    ap.add_argument("--station-hz", type=float, help="the S that scan prints")
    ap.add_argument("--fixed-hz", type=float, help="fixed notch at this many Hz from the station")
    ap.add_argument("--off", action="store_true", help="no notch")
    ap.add_argument("--record", type=float, help="live: keep this many seconds as a recording")
    ap.add_argument("--replay", help="a recording (.npz) in place of the dongle")
    ap.add_argument("--gain", type=float, default=cfg.RTL_GAIN_DB)
    ap.add_argument("--device", default="0")
    ap.add_argument("--rtl-sdr", help="path of rtl_sdr (rtl_sdr.exe)")
    ap.add_argument("--solution", default="anf_student.py")
    args = ap.parse_args()

    if args.rtl_sdr:
        cfg.RTL_SDR = args.rtl_sdr
    if args.replay:
        cfg.REPLAY = args.replay        # live: play_iq.py plays it in place of rtl_sdr
        if args.station_hz is None:     # a recording knows its S
            args.station_hz = float(np.load(args.replay)["station_hz"])
    if args.station_hz is None:
        args.station_hz = cfg.STATION_RX_HZ

    if args.mode == "scan":
        scan(args)
    elif args.mode == "live":
        live(args)
    elif args.replay:
        run(args)
    else:
        ap.error("run needs --replay FILE.npz")


if __name__ == "__main__":
    main()
