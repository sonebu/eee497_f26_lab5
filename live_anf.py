# Lab 5: clean an FM station of an interferer, live.
#
#   python live_anf.py scan     the station's frequency S, the interferer, and clipping
#   python live_anf.py live     the station through your notch, with plots and sound
#
# Every 0.1 s, one block of the dongle's samples goes through three steps:
#   the station shifted to 0 Hz  ->  notch_block(), yours  ->  FM to audio
# The first and the last are in rtl_stream.py. MU is at the top of anf_student.py.
#
# In the live window, press b to hear the station without your notch, and b again
# to hear it with your notch. Close the window to stop: it prints the numbers and
# saves the window and the audio, without (_in.wav) and with (_out.wav) the notch,
# in captures/.

# Set these two from scan:
STATION_HZ = 200_000        # S: the station's frequency at the dongle's baseband
GAIN_DB = 40.0              # the dongle gain: lower it until scan shows clip under 0.1 %

# For the report: a recording from the room, played in place of the dongle by live.
# It knows its own S. Example: RECORDING = "room_1220_60s.npz". None: the dongle.
RECORDING = None

import sys
import time

import numpy as np

import lab5_config as cfg
import rtl_stream
from anf_student import MU, notch_block

N_RX = cfg.DECIM * cfg.BLOCK_N          # dongle samples in one block of 0.1 s


def scan():
    dongle = rtl_stream.Dongle(GAIN_DB)
    print("Every second: S, the interferer measured from it, and clipping. Ctrl-C to stop.\n")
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


def live():
    import matplotlib.pyplot as plt

    if RECORDING:
        dongle = rtl_stream.Recording(RECORDING)
        rx = rtl_stream.Receiver(dongle.station_hz)
    else:
        dongle = rtl_stream.Dongle(GAIN_DB)
        rx = rtl_stream.Receiver(STATION_HZ)
    meter, speaker = rtl_stream.Meter(), rtl_stream.Speaker()
    state = {"z0": 0j, "r_prev": 0j}    # what notch_block() starts from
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
                plt.pause(0.01)
                continue
            xc = rx.channel(x)                          # the station at 0 Hz, FS samples per second
            y, z0s = notch_block(xc, state)             # <-- your function
            meter.add(xc, y, z0s)
            audio_in, audio_out = rx.audio(xc, y)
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
            ax_f.set_title(f"mu {MU:g}{'   WITHOUT the notch (b)' if bypass[0] else ''}   "
                           f"behind {dongle.behind_s():.2f} s   clip {dongle.clip_percent():.2f} %")
            ax_s.set_title(f"suppression {np.mean(supp_db[-400:]):.1f} dB over the last second")
            plt.pause(0.001)
    except KeyboardInterrupt:
        pass
    finally:
        dongle.stop()
        speaker.stop()

    if meter.t:
        meter.report(f"mu {MU:g}, rho {cfg.RHO}")
        base = rtl_stream.save(f"mu{MU:g}", rx)
        fig.savefig(base + ".png", dpi=100)
        print(f"saved {base}.png, _in.wav and _out.wav")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "scan":
        scan()
    elif mode == "live":
        live()
    else:
        print("python live_anf.py scan   or   python live_anf.py live")
