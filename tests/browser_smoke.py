"""End-to-end browser journeys across Chromium and WebKit on an isolated build fixture."""
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Event, Thread
from urllib.parse import parse_qs, urljoin, urlsplit

from playwright.sync_api import sync_playwright
import yaml

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/HKUST-Feiyue.github.io"
API = "https://submissions.example/submit"
TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit"
TURNSTILE_MOCK = """window.qaAuto=true;window.qaRenders=0;window.qaExecutes=0;
window.turnstile={
  render:(host,options)=>{window.qaOptions=options;window.qaRenders++;host.replaceChildren();return 'qa';},
  execute:()=>{window.qaExecutes++;if(window.qaAuto)setTimeout(()=>window.qaOptions.callback('qa-token'),0);},
  remove:()=>{}
};"""

sys.path.insert(0, str(ROOT))
from preview import PreviewHandler


class Handler(SimpleHTTPRequestHandler):
    hold_i18n = False
    i18n_requested = Event()
    i18n_release = Event()

    def translate_path(self, path):
        if path.startswith(PREFIX + "/"):
            path = path[len(PREFIX):]
        return super().translate_path(path)

    def do_GET(self):
        if self.hold_i18n and urlsplit(self.path).path.endswith("/assets/js/i18n.js"):
            self.i18n_requested.set()
            self.i18n_release.wait(5)
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_request(self, *args):
        pass


@contextmanager
def browser_site(source):
    with tempfile.TemporaryDirectory(prefix="hkust-browser-") as directory:
        root = Path(directory)
        for name in ("assets", "data", "scripts"):
            shutil.copytree(source / name, root / name)
        for name in ("index.html", "submit.html", "community.html", "preview.py", "PUBLISHED_README.md"):
            shutil.copy2(source / name, root / name)
        (root / "content").mkdir()
        categories = ("further-studies", "research", "career", "exchange", "entrepreneurship")
        for i, (category, degree) in enumerate(zip(categories, ("BSc", "MPhil", "MSc", "BEng", "MBA")), 1):
            meta = dict(
                author=f"Fixture author {i}", destination=f"Fixture destination {i}",
                campus="hk" if i % 2 else "gz", year=str(2019 + i),
                term="spring" if i == 3 else "fall", degree=degree,
                field=f"Fixture field {i}", category=category,
                published_at=f"2026-11-{19 + i}T00:00:00Z",
                contact=[dict(type="QA", value="contactexcluded7x9")],
            )
            body = "## Preparation\n\nbodytokenqa test content.\n\n## Reflection\n\n" + ("Independent browser fixture paragraph.\n\n" * 12)
            (root / f"content/fixture-{category}.md").write_text("---\n" + yaml.safe_dump(meta) + "---\n" + body, encoding="utf-8")
        subprocess.run([sys.executable, "preview.py", "--build-only"], cwd=root, check=True)
        yield root


def stub_closed_submission(context):
    context.route(
        "**/assets/js/submission-config.js*",
        lambda route: route.fulfill(content_type="application/javascript", body="window.HKUST_SUBMISSION_CONFIG={enabled:false};"),
    )


def check_reading_and_search(browser, base, articles):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('hkust-feiyue-lang', 'zh')")
    stub_closed_submission(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    # Canonical metadata and icon links across all generated routes.
    for route in ("/", "/submit.html", "/community.html", "/" + articles[0]["url"]):
        page.goto(base + route, wait_until="domcontentloaded")
        canonical = page.locator('link[rel="canonical"]').get_attribute("href")
        if route == "/":
            origin = canonical.rstrip("/")
        assert canonical == origin + route
        for href in page.locator('link[rel="icon"], link[rel="manifest"]').evaluate_all("els => els.map(el => el.href)"):
            assert context.request.get(href).ok, href

    # Archive filtering, URL sync, article -> reload -> Back restoration, and reset.
    page.set_viewport_size({"width": 1440, "height": 520})
    page.goto(base + PREFIX + "/?view=all", wait_until="networkidle")
    assert page.locator(".article-item:visible").count() == len(articles)
    page.locator("#campus-trigger").click()
    page.locator("#campus-options [data-value=hk]").click()
    assert page.locator("#campus-filter").input_value() == "hk"
    article_link = page.locator(".article-item:visible h3 a").last
    article_link.scroll_into_view_if_needed()
    archive_url, archive_top = page.url, page.evaluate("scrollY")
    assert archive_top > 100
    article_link.click()
    page.wait_for_load_state("networkidle")
    page.reload(wait_until="networkidle")
    page.locator(".article-back").click()
    page.wait_for_load_state("networkidle")
    assert page.url == archive_url
    page.wait_for_function("(top)=>Math.abs(scrollY-top)<2", arg=archive_top)
    assert page.locator("#campus-filter").input_value() == "hk"

    page.set_viewport_size({"width": 1440, "height": 900})
    page.locator("#degree-trigger").click()
    page.locator("#degree-options [data-value=BSc]").click()
    assert page.locator(".article-item:visible").count() == 1
    page.reload(wait_until="networkidle")
    assert page.locator("#campus-filter").input_value() == "hk"
    page.locator("#category-nav [data-category='research']").click()
    page.wait_for_function("document.querySelector('#degree-filter').value === 'all'")
    page.locator("#reset-filters").click()
    assert "category=research" in page.url and page.locator(".article-item:visible").count() == 1

    # Pagefind search covers body/metadata and excludes contact details.
    page.goto(base + "/?view=all", wait_until="networkidle")
    page.keyboard.press("Control+k")
    page.locator("#search-dialog").wait_for(state="visible")
    for query in (articles[0]["author"], articles[0]["destination"], articles[0]["field"], "bodytokenqa"):
        page.locator("#search").fill(query)
        page.locator("#search-results li a").first.wait_for(state="visible")
    page.locator("#search").fill("contactexcluded7x9")
    page.wait_for_function("document.querySelectorAll('#search-results li a').length === 0 && document.querySelector('#search-results').textContent.includes('沒有找到匹配內容')")
    page.locator("#search").fill("bodytokenqa")
    page.locator("#search-results li a").first.wait_for(state="visible")
    page.locator("#search-results li a").first.click()
    page.wait_for_selector(".article-body")
    assert page.locator(".article-toc").count() == 1
    page.locator(".article-toc summary").click()
    assert page.locator(".article-toc").get_attribute("open") is not None
    page.locator(".article-toc a").last.click()
    page.wait_for_function("[...document.querySelectorAll('.article-toc a')].at(-1)?.classList.contains('is-active')")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2")
    assert errors == [], errors
    context.close()

    # No-JS static rendering fallback.
    nojs = browser.new_context(java_script_enabled=False)
    page = nojs.new_page()
    page.goto(base + PREFIX + "/")
    assert page.locator(".article-item:visible").count() == len(articles)
    nojs.close()


def check_trilingual_and_first_paint(browser, base, articles):
    for locale, html_lang, home_label in (("zh", "zh-Hant", "首頁"), ("zh-CN", "zh-CN", "首页")):
        context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        context.add_init_script(f"localStorage.setItem('hkust-feiyue-lang',{json.dumps(locale)});" + """
            window.englishFrames=[];
            (function inspect(){
              const nav=document.querySelector('#category-nav [data-view=home]');
              if(nav && document.body && getComputedStyle(document.body).visibility==='visible' && nav.textContent.trim()==='Home')
                window.englishFrames.push(location.href);
              requestAnimationFrame(inspect);
            })();""")
        context.route("**/data/i18n.json", lambda route: route.abort())
        stub_closed_submission(context)
        page = context.new_page()
        try:
            for route in ("/", "/submit.html", "/" + articles[0]["url"]):
                Handler.i18n_requested.clear()
                Handler.i18n_release.clear()
                Handler.hold_i18n = True
                page.goto(base + route, wait_until="commit")
                assert Handler.i18n_requested.wait(5), f"i18n.js not requested for {route}"
                assert page.evaluate("window.englishFrames") == []
                Handler.i18n_release.set()
                page.wait_for_function(
                    "label=>!document.documentElement.hasAttribute('data-language-pending') && document.querySelector('#category-nav [data-view=home]').textContent.trim()===label",
                    arg=home_label,
                )
                assert page.evaluate("window.englishFrames") == []
                assert page.locator("html").get_attribute("lang") == html_lang
        finally:
            Handler.hold_i18n = False
            Handler.i18n_release.set()
        context.close()


def check_mobile_navigation(browser, base):
    context = browser.new_context(
        viewport={"width": 390, "height": 780}, device_scale_factor=2,
        is_mobile=True, has_touch=True, reduced_motion="reduce",
    )
    context.add_init_script("localStorage.setItem('hkust-feiyue-lang', 'zh')")
    stub_closed_submission(context)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(base + PREFIX + "/", wait_until="networkidle")

    # Stable 72px fixed header and inert closed sidebar.
    assert page.locator(".topbar").evaluate("el => getComputedStyle(el).position === 'fixed' && Math.abs(el.getBoundingClientRect().height - 72) < 1")
    assert page.locator("#sidebar").evaluate("el => el.inert")
    page.locator("#menu-toggle").click()
    assert page.locator("#menu-toggle").get_attribute("aria-expanded") == "true"
    assert not page.locator("#sidebar").evaluate("el => el.inert")

    # Theme cycling inside mobile menu and Escape dismissal.
    for expected in ("light", "dark", "system"):
        page.locator("#theme-toggle").click()
        assert page.locator("#theme-toggle").get_attribute("data-mode") == expected
    page.keyboard.press("Escape")
    assert page.locator("#menu-toggle").get_attribute("aria-expanded") == "false"

    # Transition-free reset on outgoing cross-document navigation and BFCache back.
    page.locator("#menu-toggle").click()
    page.evaluate("""() => {
      document.addEventListener('click', event => {
        if (!event.target.closest('#category-nav a.nav-contribute')) return;
        const menu = document.querySelector('#sidebar'), shell = document.querySelector('.shell');
        sessionStorage.setItem('outgoing-menu', JSON.stringify({
          reset: shell.classList.contains('nav-reset'), open: shell.classList.contains('menu-open'),
          inert: menu.inert, transition: getComputedStyle(menu).transitionDuration
        }));
      });
    }""")
    page.locator("#category-nav a.nav-contribute").click()
    page.wait_for_url("**/submit.html")
    assert page.evaluate("() => JSON.parse(sessionStorage.getItem('outgoing-menu'))") == {
        "reset": True, "open": False, "inert": True, "transition": "0s"
    }
    assert page.locator("#sidebar").evaluate("el => el.inert")
    page.go_back(wait_until="networkidle")
    assert page.locator("#menu-toggle").get_attribute("aria-expanded") == "false"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 2")
    assert errors == [], errors
    context.close()


def check_submission_journey(browser, base, root):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
    page = context.new_page()
    errors, submissions = [], []
    mode = "success"
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route(
        "**/assets/js/submission-config.js*",
        lambda route: route.fulfill(
            content_type="application/javascript",
            body=f"window.HKUST_SUBMISSION_CONFIG={{enabled:true,apiEndpoint:'{API}',turnstileSiteKey:'qa'}};",
        ),
    )
    page.route(TURNSTILE_URL, lambda route: route.fulfill(content_type="application/javascript", body=TURNSTILE_MOCK))

    def accept(route):
        payload = route.request.post_data_json
        valid = subprocess.check_output(
            ["node", "--input-type=module", "-e", "import {validate} from './worker/src/index.js';console.log(Boolean(validate(JSON.parse(process.argv[1]))));", json.dumps(payload)],
            cwd=ROOT, text=True,
        )
        assert valid.strip() == "true"
        submissions.append(payload)
        if mode == "abort":
            route.abort()
            return
        if mode == "service":
            route.fulfill(status=503, content_type="application/json", headers={"Access-Control-Allow-Origin": base}, body=json.dumps({"ok": False, "message": "Service closed"}))
            return
        route.fulfill(status=201, content_type="application/json", headers={"Access-Control-Allow-Origin": base}, body=json.dumps({"ok": True, "issueUrl": "https://github.com/HKUST-Feiyue/HKUST-Feiyue/issues/57"}))

    page.route(API, accept)
    page.goto(base + "/submit.html?lang=en", wait_until="networkidle")
    page.wait_for_function("typeof window.qaRenders==='number'")

    # Validation runs before Turnstile renders.
    page.locator("#submit-button").click()
    assert page.locator("#submission-errors").is_visible()
    assert page.evaluate("window.qaRenders") == 0

    # Fill fields, load demo sample, preview sanitized Markdown, and preserve draft on language switch.
    for name, value in {"author": "QA Author / 张同学", "year": "2026", "field": "Computing", "destination": "QA Lab"}.items():
        page.locator("#" + name).fill(value)
    page.locator("[name=campus][value=gz]").check()
    for name, value in {"term": "fall", "degree": "MPhil", "category": "research"}.items():
        page.locator("#" + name + "-trigger").click()
        page.locator("#" + name + "-options [data-value=" + value + "]").click()
    page.locator(".demo-actions button").first.click()
    page.wait_for_function("document.querySelector('#body').value.startsWith('## ')")
    page.locator("#body").fill("> Quoted note\n\n## Section\n\n**Safe** <script>window.__xss=true</script>")
    page.locator('[data-contact="type"]').first.fill("Email")
    page.locator('[data-contact="value"]').first.fill("do-not-persist@example.invalid")
    page.locator("#preview-button").click()
    assert page.locator("#preview").is_visible()
    assert page.locator("#preview-text .article-body blockquote").count() == 1
    assert not page.evaluate("Boolean(window.__xss)")

    # Language switch preserves form values and preview content.
    page.locator(".language-toggle").click()
    assert page.locator("html").get_attribute("lang") == "zh-Hant"
    assert page.locator("#author").input_value() == "QA Author / 张同学"
    page.reload(wait_until="networkidle")
    page.wait_for_selector("#body")
    assert page.locator("#author").input_value() == "QA Author / 张同学"
    assert page.locator('[data-contact="value"]').first.input_value() == ""

    # Error, unknown-receipt, and success states.
    mode = "service"
    page.locator("#submit-button").click()
    page.wait_for_function("document.querySelector('form').dataset.phase==='error'")
    assert page.locator("#body").input_value().startswith("> Quoted")

    mode = "abort"
    page.locator("#submit-button").click()
    page.wait_for_function("document.querySelector('form').dataset.phase==='unknown'")
    assert page.locator("#submission-status a").count() == 1

    mode = "success"
    page.locator("#submit-button").click()
    page.locator("#submission-receipt").wait_for(state="visible")
    assert page.locator("#submission-record").get_attribute("href").endswith("/issues/57")
    assert page.evaluate("sessionStorage.getItem('hkust-draft-v2')") is None
    assert errors == [], errors
    context.close()

    # Local PreviewHandler must disable Turnstile on localhost.
    preview_server = ThreadingHTTPServer(("127.0.0.1", 0), partial(PreviewHandler, directory=str(root / "_site")))
    preview_worker = Thread(target=preview_server.serve_forever, daemon=True)
    preview_worker.start()
    try:
        context = browser.new_context()
        page = context.new_page()
        cf_requests = []
        page.on("request", lambda req: cf_requests.append(req.url) if "challenges.cloudflare.com" in req.url else None)
        page.goto(f"http://127.0.0.1:{preview_server.server_port}/submit.html", wait_until="networkidle")
        assert page.locator("#submit-button").is_disabled()
        assert cf_requests == []
        context.close()
    finally:
        preview_server.shutdown()
        preview_worker.join()
        preview_server.server_close()


def main(root=ROOT):
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(root / "_site")))
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{server.server_port}"
    articles = json.loads((root / "_site/data/articles.json").read_text(encoding="utf-8"))
    try:
        with sync_playwright() as playwright:
            for engine in (playwright.chromium, playwright.webkit):
                browser = engine.launch()
                try:
                    check_reading_and_search(browser, base, articles)
                    check_trilingual_and_first_paint(browser, base, articles)
                    check_mobile_navigation(browser, base)
                    check_submission_journey(browser, base, root)
                    print(f"Browser smoke passed: {engine.name}")
                finally:
                    browser.close()
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


if __name__ == "__main__":
    with browser_site(ROOT) as fixture_root:
        main(fixture_root)
