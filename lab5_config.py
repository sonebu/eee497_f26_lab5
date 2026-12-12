# Settings for live_anf.py and rtl_stream.py.

import os
import shutil

RTL_CENTER_HZ = 868_000_000   # the dongle tunes here
FS_RX = 1_024_000             # samples per second from the dongle
RTL_GAIN_DB = 40.0            # lower it with --gain if scan shows clip above 0.1 %

STATION_RX_HZ = 200_000       # the FM station lands near here, at baseband; scan measures it
DECIM = 8                     # the station is shifted to 0 Hz and kept at FS_RX / DECIM
FS = FS_RX // DECIM           # 128 000 samples per second: what your notch_block() gets
CHANNEL_HZ = 30_000           # the station is kept from -CHANNEL_HZ to +CHANNEL_HZ
DEVIATION_HZ = 15_000         # the station's FM deviation

AUDIO_DECIM = 8               # audio at FS / AUDIO_DECIM = 16 000 samples per second
AUDIO_FS = FS // AUDIO_DECIM
AUDIO_HZ = 5_000              # the voice is kept up to here

RHO = 0.99                    # the pole radius of the notch, fixed for this lab (as in HW5)

BLOCK_S = 0.1                 # the program hands you blocks of this length
BLOCK_N = int(BLOCK_S * FS)   # 12 800 samples at FS

# The rtl_sdr program. --rtl-sdr PATH overrides this.
RTL_SDR = "/usr/bin/rtl_sdr" if os.path.exists("/usr/bin/rtl_sdr") else (shutil.which("rtl_sdr") or "rtl_sdr")

REPLAY = None                 # a recording to play in place of the dongle (--replay FILE)
