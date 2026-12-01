# SPDX-License-Identifier: GPL-2.0-only
"""numpy port of pacnull.h (pacnull_word + pacnull_compat_word): rewrite an array of instruction words in one pass."""
import numpy as np

NOP = np.uint32(0xD503201F)


def rewrite(w):
    """w: uint32 array. Returns (new array, number of words changed)."""
    w = np.asarray(w, dtype=np.uint32)
    out = w.copy()
    done = np.zeros(w.shape, dtype=bool)

    def put(mask, value):
        nonlocal done
        m = mask & ~done
        out[m] = value[m] if isinstance(value, np.ndarray) else value
        done |= m

    # pacnull_word, in the same order as the C
    put(((w & 0xFFFFC000) == 0xDAC10000) & (((w & 0x2000) == 0) | ((w & 0x3E0) == 0x3E0)), NOP)
    put((w & 0xFFFFFBE0) == 0xDAC143E0, NOP)
    put((w & 0xFFE0FC00) == 0x9AC03000, 0xCA000000 | (w & 0x001F0000) | (w & 0x3E0) | (w & 0x1F))
    put(((w & 0xFFFFF81F) == 0xD61F081F) | ((w & 0xFFFFF800) == 0xD71F0800), 0xD61F0000 | (w & 0x3E0))
    put(((w & 0xFFFFF81F) == 0xD63F081F) | ((w & 0xFFFFF800) == 0xD73F0800), 0xD63F0000 | (w & 0x3E0))
    put((w & 0xFFC0001F) == 0x5500001F, np.uint32(0xD65F03C0))
    put(((w & 0xFFC0001F) == 0xF380001F) | ((w & 0xFFFFFBFF) == 0xDAC1A3FE), NOP)
    put((w == 0xD65F0BFF) | (w == 0xD65F0FFF), np.uint32(0xD65F03C0))
    put((w == 0xD69F0BFF) | (w == 0xD69F0FFF), np.uint32(0xD69F03E0))
    # pacnull_compat_word
    put(((w & 0xFFFFF0FF) == 0xD503405F) | ((w & 0xFFFFFFE0) == 0xD51B42A0), NOP)
    put((w & 0xFFFFFFE0) == 0xD53B42A0, 0xD2800000 | (w & 0x1F))
    put(w == 0xD50330FF, np.uint32(0xD5033FDF))
    put((w & 0x3FFFFC00) == 0x19400000, (w & 0xC00003FF) | 0x08DFFC00)
    put((w & 0x3FFFFC00) == 0x19000000, (w & 0xC00003FF) | 0x089FFC00)
    return out, int(done.sum())
