"""t19：音量 >100% 的防爆音限幅器（audio.LimitedVolumeTransformer）
執行：python -m unittest discover -s tests -p "test_t19_limiter.py"
"""
import array
import math
import os
import sys
import unittest

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import audioop  # noqa: E402
import discord  # noqa: E402
from musicbot import audio  # noqa: E402

FRAME = 960 * 2     # 20ms 立體聲取樣數


class Src(discord.AudioSource):
    """正弦波（峰值 0.9 FS，跟 dynaudnorm p=0.9 一樣），n 格之後回空"""
    def __init__(self, n, amp=0.9):
        self.n, self.i, self.amp = n, 0, amp

    def read(self):
        if self.n <= 0:
            return b""
        self.n -= 1
        a = array.array("h", (int(32767 * self.amp * math.sin(2 * math.pi * 440 * (self.i + k // 2) / 48000))
                              for k in range(FRAME)))
        self.i += 960
        return a.tobytes()


def clipped(frames):
    c = 0
    for f in frames:
        a = array.array("h", f)
        c += sum(1 for x in a if abs(x) >= 32767)
    return c


def run(tr, n):
    out = []
    while True:
        f = tr.read()
        if not f:
            return out
        out.append(f)


class Limiter(unittest.TestCase):
    def test_under_100_identical(self):
        for v in (0.01, 0.5, 1.0):
            a = run(discord.PCMVolumeTransformer(Src(20), volume=v), 20)
            b = run(audio.LimitedVolumeTransformer(Src(20), volume=v), 20)
            self.assertEqual(a, b, v)

    def test_200_no_clipping(self):
        plain = run(discord.PCMVolumeTransformer(Src(50), volume=2.0), 50)
        lim = run(audio.LimitedVolumeTransformer(Src(50), volume=2.0), 50)
        self.assertGreater(clipped(plain), 1000)      # 原本：大量硬切
        self.assertEqual(clipped(lim), 0)
        peak = max(audioop.max(f, 2) for f in lim)
        self.assertLessEqual(peak, audio.LIMIT_PEAK)
        self.assertGreater(peak, audio.LIMIT_PEAK * 0.95)   # 有放大到上限附近（不是直接不放大）

    def test_quiet_part_gets_full_gain(self):
        # 小聲（0.3 FS）開 200% 不會碰到上限：倍數就是 2.0
        tr = audio.LimitedVolumeTransformer(Src(10, amp=0.3), volume=2.0)
        run(tr, 10)
        self.assertAlmostEqual(tr._gain, 2.0)

    def test_release_is_gradual(self):
        tr = audio.LimitedVolumeTransformer(Src(5), volume=2.0)
        run(tr, 5)
        g_loud = tr._gain
        tr.original = Src(1, amp=0.2)
        tr.read()
        self.assertLess(tr._gain, g_loud * 1.05)   # 每格最多回升 0.25 dB

    def test_make_volume(self):
        tr = audio.make_volume(Src(1), 1.5)
        self.assertIsInstance(tr, audio.LimitedVolumeTransformer)
        self.assertEqual(tr.volume, 1.5)
        tr.volume = 0.3      # 音量條即時調整照舊
        self.assertEqual(tr.volume, 0.3)


if __name__ == "__main__":
    unittest.main()
