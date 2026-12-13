import json
import pathlib
import re
import subprocess
import unittest

DOCS = pathlib.Path(__file__).resolve().parents[1] / "docs"


class TestAppStoreDocsSite(unittest.TestCase):
    def test_required_files_and_schema(self):
        for name in ("index.html", "app.js", "robots.txt", "sitemap.xml", "d8f4a92c6b1e4073a5c8f19e2d4b7a63.txt"):
            self.assertTrue((DOCS / name).exists(), f"Missing docs/{name}")
        html = (DOCS / "index.html").read_text(encoding="utf-8")
        self.assertIn("28a9e392ba214ce3b0c98f9e4c1db54a", html)
        self.assertIn("accommodating_fuel/appstore-reviews-delta-monitor", html)
        m = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertIsNotNone(m)
        schema = json.loads(m.group(1))
        self.assertEqual(len(schema["@graph"]), 2)

    def test_node_syntax_and_exports(self):
        subprocess.run(["node", "--check", str(DOCS / "app.js")], check=True)
        script = (
            "const a = require('./docs/app.js');"
            "const p = a.parseTarget('https://apps.apple.com/gb/app/foo/id1232780281');"
            "if (p.appId !== '1232780281' || p.countryHint !== 'gb') process.exit(1);"
            "const tags = a.detectPainTags('Crash', 'overpriced subscription');"
            "if (!tags.includes('crash_bug') || !tags.includes('pricing_billing')) process.exit(2);"
            "const csv = a.toCsv([{reviewId:'1',appName:'A',country:'us',rating:1,appVersion:'1.0',painTags:['crash_bug'],title:'Hi, \"x\"',content:'bad',author:'u',updatedAt:'2026-12-13',reviewUrl:'https://x'}]);"
            "if (!csv.includes('\"Hi, \"\"x\"\"\"')) process.exit(3);"
        )
        subprocess.run(["node", "-e", script], cwd=DOCS.parent, check=True)


if __name__ == "__main__":
    unittest.main()
