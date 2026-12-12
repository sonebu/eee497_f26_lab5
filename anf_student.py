# Lab 5: the function you write. live_anf.py calls it ten times a second, on
# each new block of the station, before the FM is turned into audio.
#
# This is the adaptive notch of Lecture 9: one zero at z0, one pole at RHO*z0,
# and z0 moved by a normalized LMS step on every sample. The samples are
# complex, as the dongle gives them, so one zero is enough: the interferer is at
# one frequency, not at +f and -f.
#
# Write the filter and its update yourself, with numpy or plain Python. No
# library adaptive filter. print() works in here, if you want to look at a block.

import numpy as np

from lab5_config import RHO     # the pole radius, 0.99, fixed for this lab

MU = 0.0                        # the step size: yours to choose (step 6). 0: z0 never moves


def notch_block(x, state):
    """Run the notch over one block, one sample at a time, and return its output.

    x       complex samples of the station, cfg.FS (128 000) per second,
            BLOCK_N (12 800) of them. The station is at 0 Hz; the interferer
            is somewhere inside it.
    state   a dict. The program fills it once, before the first block:
              state["z0"]      the zero. It starts at 0 for the adaptive notch,
                               and at exp(j 2 pi f / fs) for the fixed one
              state["r_prev"]  the last internal sample r[n-1], 0 at the start
            The same dict comes back with the next block: whatever you leave in
            it is what the next block starts from.

    Use MU and RHO from above. In the division of the update, add 1e-6 to
    |r[n-1]|^2, as in HW5: r[n-1] is 0 at the very first sample. For the fixed
    notch (--fixed-hz) the program sets MU to 0, so z0 stays where it was put.

    Return (y, z0s):
      y     the output, one complex sample per sample of x
      z0s   the value of z0 after each sample (the program plots the notch
            frequency, fs * angle(z0) / (2 pi), against the interferer)
    """
    pass
