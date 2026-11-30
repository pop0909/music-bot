"""t19：Opus 編碼走 CELT（音樂模式）而不是 HYBRID。執行：python -m unittest discover -s tests -p "test_t19_opus.py" """
import array
import collections
import math
import os
import sys
import unittest

os.environ.setdefault("DISCORD_TOKEN", "test-dummy")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from musicbot import audio  # noqa: E402


def _modes(**kw):
    from discord import opus
    opus._load_default()
    if not opus.is_loaded():
        raise unittest.SkipTest("沒有 libopus")
    enc = opus.Encoder(bitrate=128, signal_type="music", **kw)
    c = collections.Counter()
    for k in range(50):
        a = array.array("h")
        for i in range(960):
            t = (k * 960 + i) / 48000
            v = int(20000 * (0.3 * math.sin(2 * math.pi * 220 * t) + 0.2 * math.sin(2 * math.pi * 3300 * t)))
            a.append(v)
            a.append(v)
        cfg = enc.encode(a.tobytes(), 960)[0] >> 3
        c["SILK" if cfg < 12 else "HYBRID" if cfg < 16 else "CELT"] += 1
    return c


class OpusMode(unittest.TestCase):
    def test_setting_gives_celt(self):
        self.assertLessEqual(audio.EXPECTED_PACKET_LOSS, 0.05)
        c = _modes(fec=True, expected_packet_loss=audio.EXPECTED_PACKET_LOSS)
        self.assertEqual(set(c), {"CELT"}, c)

    def test_discord_default_is_hybrid(self):
        # 對照組：discord.py 預設（FEC + 0.15）在這版 libopus 會走 HYBRID；之後 libopus 改了就跳過
        c = _modes(fec=True, expected_packet_loss=0.15)
        if "HYBRID" not in c:
            self.skipTest(f"這版 libopus 預設不走 HYBRID：{c}")

    def test_play_call_passes_setting(self):
        src = open(os.path.join(os.path.dirname(audio.__file__), "player.py"), encoding="utf-8").read()
        self.assertIn("expected_packet_loss=audio.EXPECTED_PACKET_LOSS", src)


if __name__ == "__main__":
    unittest.main()
