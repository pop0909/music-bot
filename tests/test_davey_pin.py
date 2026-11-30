"""davey 一定要 <0.2：0.2.0 的金鑰要 prepare/execute_transition 才會生效，discord.py 2.7.1 沒呼叫 → 播放完全沒聲音
執行：python -m unittest discover -s tests
"""
import os
import re
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


class DaveyPinTest(unittest.TestCase):
    def test_requirements_caps_davey_below_0_2(self):
        with open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8") as f:
            req = f.read()
        m = re.search(r"^davey\s*([^\n#]*)", req, re.M | re.I)
        self.assertIsNotNone(m, "requirements.txt 要列 davey")
        spec = m.group(1).replace(" ", "")
        cap = re.search(r"<([\d.]+)", spec)
        self.assertIsNotNone(cap, "davey 要有上限 <0.2")
        self.assertLessEqual(_ver(cap.group(1)), (0, 2, 0), "davey 上限不能超過 0.2")

    def test_installed_davey_compatible_with_discord_py(self):
        """裝的 davey 若需要 transition API，discord.py 就必須真的有呼叫它，否則語音沒聲音"""
        try:
            import davey
        except ImportError:
            self.skipTest("沒裝 davey")
        import discord.gateway as gw
        import discord.voice_state as vs
        needs_transition = hasattr(davey.DaveSession, "prepare_transition")
        if not needs_transition:
            return
        src = open(gw.__file__, encoding="utf-8").read() + open(vs.__file__, encoding="utf-8").read()
        self.assertIn("dave_session.prepare_transition", src,
                      f"davey {davey.__version__} 需要 prepare_transition，但這版 discord.py 沒呼叫 → 播放沒聲音；"
                      "請 pip install 'davey>=0.1.6,<0.2'")


if __name__ == "__main__":
    unittest.main()
