"""requirements.txt 要能在全新環境裝起來（以前 discord.py[voice] 把 PyNaCl 鎖在 <1.6，跟 PyNaCl>=1.6.2 衝突）"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _reqs():
    out = {}
    with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            m = re.match(r"([A-Za-z0-9_.\-]+)(\[[^\]]*\])?(.*)", line)
            out[m.group(1).lower()] = (m.group(2) or "", m.group(3).strip())
    return out


class Requirements(unittest.TestCase):
    def test_no_voice_extra_conflict(self):
        r = _reqs()
        self.assertNotIn("voice", r["discord.py"][0], "discord.py[voice] 會把 PyNaCl 鎖在 <1.6")
        self.assertIn(">=2.7.1", r["discord.py"][1], "語音 DAVE 加密要 discord.py 2.7 以上")

    def test_voice_deps_listed(self):
        r = _reqs()
        self.assertIn("pynacl", r)
        self.assertIn("davey", r)
        self.assertIn(">=3.14.4", r["aiohttp"][1])

    def test_ytdlp_default_extra(self):
        r = _reqs()
        self.assertIn("default", r["yt-dlp"][0], "yt-dlp[default] 帶 yt-dlp-ejs（YouTube JS 驗證）")
