"""Build, verification, Markdown, i18n, and metadata tests."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from scripts import build
from scripts.markdown_render import render_markdown
from scripts.site_i18n import Localize, generate as generate_i18n
from scripts.site_metadata import Metadata, generate as generate_metadata, site_origin, verify_metadata
from scripts.verify import verify

ROOT = Path(__file__).resolve().parents[1]


class BuildAndVerifyTests(unittest.TestCase):
    def test_removing_last_article_clears_pages_and_index(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "content").mkdir()
            for name in ("data", "scripts", "assets"):
                shutil.copytree(ROOT / name, root / name)
            shutil.copy2(ROOT / "PUBLISHED_README.md", root / "PUBLISHED_README.md")
            for name in ("index.html", "submit.html", "community.html"):
                (root / name).write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
            meta = dict(author="Fixture", destination="Fixture destination", campus="hk",
                        year="2026", term="fall", degree="BSc", field="Original field",
                        category="career", published_at="2026-11-25T00:00:00Z")
            article = root / "content/fixture.md"
            article.write_text("---\n" + yaml.safe_dump(meta) + "---\n## Body\n\nFixture body", encoding="utf-8")
            with patch.multiple(build, ROOT=root, CONTENT=root / "content",
                                OUTPUT=root / "articles", INDEX=root / "data/articles.json"):
                build.main()
                self.assertTrue((root / "articles/fixture.html").is_file())
                article.unlink()
                build.main()
            self.assertEqual(list((root / "articles").glob("*.html")), [])
            self.assertEqual(json.loads((root / "data/articles.json").read_text(encoding="utf-8")), [])
            self.assertNotIn('class="article-item"', (root / "index.html").read_text(encoding="utf-8"))
            build.build(root, root / "empty-site", {})
            self.assertEqual(json.loads((root / "empty-site/data/articles.json").read_text(encoding="utf-8")), [])

    def test_archive_rebuild_is_idempotent(self):
        entry = dict(author="Test", title="Example", campus="hk", year="2026", term="fall",
                     degree="BSc", field="Computing", category="career", destination="Example",
                     excerpt="Example body", published_at="2026-11-25T00:00:00Z", url="articles/example.html")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "index.html"
            source.write_text((ROOT / "index.html").read_text(encoding="utf-8"), encoding="utf-8")
            with patch.object(build, "ROOT", root):
                first = build.render_home([entry])
                source.write_text(first, encoding="utf-8")
                second = build.render_home([entry])
            self.assertEqual(first, second)
            self.assertEqual(second.count('class="article-item"'), 1)

    def test_verify_rejects_missing_resources_and_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "index.html").write_text('<a href="missing.html">Broken</a>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing local resource"):
                verify(root)
            (root / "index.html").write_text('<div id="dup"></div><div id="dup"></div>', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Duplicate HTML id"):
                verify(root)

    def test_article_title_metadata_and_toc_rendering(self):
        meta = dict(category="career", author="Test author", year="2026", term="fall",
                    campus="hk", degree="BSc", field="Computing",
                    published_at="2026-11-25T00:00:00Z", destination="Example")
        self.assertEqual(build.display_title(meta), "Example")
        page = build.render(meta, "## First\n\nBody\n\n## Second\n\nBody", "articles/example.html")
        self.assertRegex(page, r"<h1\b[^>]*>Example</h1>")
        self.assertRegex(page, r"<p\b[^>]*>Test author · 2026 Fall</p>")
        self.assertRegex(page, r"<details\b[^>]*article-toc")
        self.assertIn("data-pagefind-body", page)

    def test_schema_required_fields_limits_and_patterns_enforced(self):
        meta = dict(category="career", author="Test author", year="2026", term="fall",
                    campus="hk", degree="BSc", field="Computing",
                    published_at="2026-11-25T00:00:00Z", destination="Example")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "test.md"
            for field in build.SCHEMA["fields"]:
                if field.get("required"):
                    values, body = dict(meta), "Article body"
                    if field["name"] == "body":
                        body = ""
                    else:
                        values.pop(field["name"], None)
                    source.write_text("---\n" + yaml.safe_dump(values) + "---\n" + body, encoding="utf-8")
                    with self.subTest(missing=field["name"]), self.assertRaises(ValueError):
                        build.parse(source)
                if field.get("maxLength"):
                    values, body = dict(meta), "Body"
                    excessive = "x" * (field["maxLength"] + 1)
                    if field["name"] == "body":
                        body = excessive
                    else:
                        values[field["name"]] = excessive
                    source.write_text("---\n" + yaml.safe_dump(values) + "---\n" + body, encoding="utf-8")
                    with self.subTest(limit=field["name"]), self.assertRaises(ValueError):
                        build.parse(source)
            for category, year in (("unknown", "2026"), ("career", "abcd"), ("career", True)):
                values = {"category": category, "year": year, "author": "Test", "destination": "Example"}
                source.write_text("---\n" + yaml.safe_dump(values) + "---\nBody", encoding="utf-8")
                with self.subTest(category=category, year=year), self.assertRaises(ValueError):
                    build.parse(source)

    def test_demo_is_marked_fictional(self):
        sample = (ROOT / "data/demo-submission.md").read_text(encoding="utf-8")
        self.assertIn("不是真實投稿", sample)


class MarkdownRenderTests(unittest.TestCase):
    def test_blockquote_and_lists_render_as_markup(self):
        body = "# 标题\n\n> 引用段落。\n\n1. 第一项\n2. 第二项\n\n**加粗**"
        rendered = render_markdown(body)
        self.assertIn("<blockquote>", rendered)
        self.assertIn("<p>引用段落。</p>", rendered)
        self.assertNotIn("&gt; 引用", rendered)
        self.assertIn("<ol>", rendered)
        self.assertIn("<strong>", rendered)

    def test_extended_markdown_and_sanitization(self):
        body = (
            "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
            "- [x] Done\n\n~~strike~~\n\n```python\nprint('hi')\n```\n\n"
            "> **Tip** <script>alert(1)</script>\n\n"
            "[bad](javascript:alert%281%29) [ok](https://example.com)\n\n"
            "<img src=x onerror=alert(1)>"
        )
        output = render_markdown(body)
        for tag in ("<table>", "<del>", "<pre>", "<code>", "<blockquote>"):
            self.assertIn(tag, output)
        self.assertIn('type="checkbox"', output)
        self.assertNotIn("<script", output)
        self.assertNotIn("<img src=x", output)
        self.assertNotIn('href="javascript:', output)
        self.assertIn('href="https://example.com"', output)


class I18nTests(unittest.TestCase):
    def test_embedded_dictionary_escapes_script_and_preserves_original_data(self):
        translations = {"en": {"首页": "</script><script>alert(1)</script>"}, "zh": {"首页": "首頁"}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "data").mkdir()
            (root / "data/i18n.json").write_text(json.dumps(translations), encoding="utf-8")
            (root / "index.html").write_text(
                '<html><head></head><body><h1 data-i18n-ignore>原文 / العربية 🙂</h1></body></html>',
                encoding="utf-8",
            )
            generate_i18n(root)
            result = (root / "index.html").read_text(encoding="utf-8")
            payload = re.search(r'<script id="site-translations" type="application/json">(.*?)</script>', result)[1]
            self.assertEqual(json.loads(payload), translations)
            self.assertNotIn("</script><script>alert(1)", result)
            self.assertIn("原文 / العربية 🙂", result)

    def test_default_english_and_content_boundary(self):
        source = (
            '<html lang="zh-CN"><head><title>首页</title>'
            '<meta name="description" content="首页" data-i18n-ignore></head>'
            '<body><a aria-label="首页">首页</a><select><option>首页</option></select>'
            '<h1 data-i18n-ignore>首页</h1><div class="article-body"><p>首页 / My story</p></div>'
            '<p><span data-i18n="返回{category}" data-i18n-params="{&quot;category&quot;:&quot;就业&quot;}">返回就业</span></p>'
            '<script>const title = "首页";</script></body></html>'
        )
        result = Localize(source, {"首页": "Home", "返回{category}": "Back to {category}", "就业": "Careers"}).result()
        self.assertRegex(result, r'<html\b[^>]*\blang="en"')
        self.assertRegex(result, r'<title\b[^>]*>Home</title>')
        self.assertRegex(result, r'<a\b(?=[^>]*\baria-label="Home")(?=[^>]*\bdata-i18n-aria-label="首页")[^>]*>')
        self.assertRegex(result, r'<h1\b[^>]*\bdata-i18n-ignore[^>]*>首页</h1>')
        self.assertIn("<p>首页 / My story</p>", result)
        self.assertIn(">Back to Careers</span>", result)
        self.assertIn('const title = "首页";', result)

    def test_translation_coverage_for_schema_owned_interface(self):
        translations = json.loads((ROOT / "data/i18n.json").read_text(encoding="utf-8"))
        self.assertEqual(translations["en"].keys(), translations["zh"].keys())
        dictionary = translations["en"]
        schema = json.loads((ROOT / "data/schema.json").read_text(encoding="utf-8"))
        for category in schema["categories"]:
            for name in ("label", "description"):
                self.assertTrue(dictionary[category[name]])
        for field in schema["fields"]:
            for name in ("label", "hint", "group", "suffix"):
                if field.get(name):
                    self.assertTrue(dictionary[field[name]])
            for value in [field.get("placeholder"), *field.get("placeholders", {}).values()]:
                if value and value != "2026":
                    self.assertTrue(dictionary[value])


class SiteMetadataTests(unittest.TestCase):
    def fixture(self, root):
        (root / "assets").mkdir()
        (root / "assets/logo.png").write_bytes(b"image")
        (root / "articles").mkdir()
        home = (
            '<html><head><title>Example · Home</title>'
            '<meta name="description" content="A &amp; B">'
            '<link rel="canonical" href="https://portable.example/">'
            '<meta property="og:image" content="./assets/logo.png">'
            '<meta property="og:image:alt" content="Example"></head></html>'
        )
        (root / "index.html").write_text(home, encoding="utf-8")
        (root / "articles/example.html").write_text(
            home.replace("Example · Home", "Article &amp; author"), encoding="utf-8"
        )

    def test_generated_metadata_is_complete_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            generate_metadata(root)
            verify_metadata(root)
            article = Metadata((root / "articles/example.html").read_text(encoding="utf-8"))
            self.assertEqual(article.canonicals, ["https://portable.example/articles/example.html"])
            self.assertEqual(article.meta["og:type"], "article")
            self.assertEqual(article.meta["og:title"], "Article & author")
            self.assertEqual(article.meta["twitter:image"], "https://portable.example/assets/logo.png")
            before = (root / "index.html").read_bytes()
            generate_metadata(root)
            self.assertEqual((root / "index.html").read_bytes(), before)

    def test_metadata_verification_rejects_drift_and_invalid_origins(self):
        for target, replacement in (
            ("articles/example.html", "<html><head><title>Broken</title></head></html>"),
            ("sitemap.xml", '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"/>'),
            ("robots.txt", "User-agent: *\nDisallow: /"),
            ("assets/logo.png", None),
        ):
            with self.subTest(target=target), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                generate_metadata(root)
                if replacement is None:
                    (root / target).unlink()
                else:
                    (root / target).write_text(replacement, encoding="utf-8")
                with self.assertRaises(ValueError):
                    verify_metadata(root)
        for url in ("http://example.org/", "https://example.org/path/", "https://example.org/?q=1", "https://example.org/#main"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                site_origin(f'<link rel="canonical" href="{url}">')


if __name__ == "__main__":
    unittest.main()
