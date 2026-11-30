"""t19：CI 工作流程與 dependabot 設定檔存在且內容合理（不解析 YAML 函式庫，只看關鍵字）。"""
import os
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as f:
        return f.read()


class Ci(unittest.TestCase):
    def test_workflow(self):
        w = read(".github", "workflows", "ci.yml")
        for k in ("ubuntu-latest", "windows-latest", '"3.13"', '"3.14"', "unittest discover -s tests",
                  "tools/check.py --no-ui", "pip-audit -r requirements.txt", "pip install -r requirements.txt",
                  "pip check", "permissions:\n  contents: read"):
            self.assertIn(k, w)
        self.assertNotIn("secrets.", w)          # 不需要任何 secret

    def test_dependabot(self):
        d = read(".github", "dependabot.yml")
        self.assertIn("package-ecosystem: pip", d)
        self.assertIn("package-ecosystem: github-actions", d)


if __name__ == "__main__":
    unittest.main()
