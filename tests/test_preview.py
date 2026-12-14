"""Tests for local preview server, atomic rebuilds, watching, and port fallback."""
import contextlib
import errno
import http.client
import importlib.util
import io
import os
import subprocess
import tempfile
import unittest
from functools import partial
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("preview", Path(__file__).resolve().parents[1] / "preview.py")
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)


class PreviewTests(unittest.TestCase):
    def preview_root(self, root):
        for name in ("assets", "scripts", "_site"):
            (root / name).mkdir(parents=True)
        (root / "index.html").write_text("source")
        (root / "robots.txt").write_text("robots")
        (root / "_site/index.html").write_text("last good build")

    def test_build_only_does_not_bind_preview_port(self):
        with patch.object(preview.sys, "argv", ["preview.py", "--build-only"]), \
                patch.object(preview, "ensure_dependencies"), \
                patch.object(preview, "rebuild", return_value=True) as rebuild, \
                patch.object(preview, "PreviewServer") as server:
            preview.main()
        self.assertTrue(rebuild.call_args.kwargs["initial"])
        self.assertTrue(rebuild.call_args.kwargs["options"].build_only)
        server.assert_not_called()

    def test_help_and_check_dependencies_do_not_require_third_party_packages(self):
        script = str(Path(preview.__file__).resolve())
        help_run = subprocess.run([preview.sys.executable, "-S", "-B", script, "--help"],
                                  capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn("--build-only", help_run.stdout)
        check_run = subprocess.run([preview.sys.executable, "-S", "-B", script, "--check-dependencies"],
                                   capture_output=True, encoding="utf-8", errors="replace")
        self.assertIn(check_run.returncode, (0, 1))
        self.assertEqual(check_run.stderr, "")

    def test_startup_failure_serves_last_good_site_and_watches(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.preview_root(root)
            with patch.object(preview, "ROOT", root), patch.object(preview, "SITE", root / "_site"), \
                    patch.object(preview.sys, "argv", ["preview.py", "--port", "0"]), \
                    patch.object(preview, "ensure_dependencies"), \
                    patch.object(preview, "rebuild", return_value=False), \
                    patch.object(preview, "watch", side_effect=KeyboardInterrupt) as watch, \
                    contextlib.redirect_stdout(io.StringIO()):
                preview.main()
            watch.assert_called_once()
            self.assertEqual((root / "_site/index.html").read_text(), "last good build")

    def test_failed_or_broken_build_preserves_last_good_site(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.preview_root(root)

            def broken_render(source, staged, options):
                staged.mkdir()
                (staged / "index.html").write_text('<a href="missing.html">Broken</a>')
                return ([], [])

            with patch.object(preview, "ROOT", root), patch.object(preview, "SITE", root / "_site"), \
                    patch.object(preview.builder, "build", side_effect=broken_render):
                with self.assertRaisesRegex(ValueError, "missing local resource"):
                    preview.build()
            self.assertEqual((root / "_site/index.html").read_text(), "last good build")
            self.assertEqual(list(root.glob(".preview-*")), [])

    def test_publish_waits_for_readers_replaces_stale_and_recovers_on_rename_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.preview_root(root)
            (root / "_site/stale.txt").write_text("old resource")
            ready = Event()
            errors = []

            def assemble(source, staged, options):
                staged.mkdir()
                (staged / "index.html").write_text("new build")
                ready.set()
                return ([], [])

            def run_build():
                try:
                    preview.build()
                except Exception as error:
                    errors.append(error)

            with patch.object(preview, "ROOT", root), patch.object(preview, "SITE", root / "_site"), \
                    patch.object(preview.builder, "build", side_effect=assemble):
                worker = Thread(target=run_build)
                try:
                    with preview.SERVING_LOCK:
                        worker.start()
                        self.assertTrue(ready.wait(2))
                        self.assertEqual((root / "_site/index.html").read_text(), "last good build")
                finally:
                    worker.join(3)
                self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual((root / "_site/index.html").read_text(), "new build")
            self.assertFalse((root / "_site/stale.txt").exists())

            rename = Path.rename

            def fail_staged(path, destination):
                if path.name == "site":
                    raise OSError("publication failed")
                return rename(path, destination)

            with patch.object(preview, "ROOT", root), patch.object(preview, "SITE", root / "_site"), \
                    patch.object(preview.builder, "build", side_effect=assemble), \
                    patch.object(Path, "rename", fail_staged):
                with self.assertRaises(OSError):
                    preview.build()
            self.assertEqual((root / "_site/index.html").read_text(), "new build")

    def test_build_refuses_source_and_ancestor_destinations(self):
        with patch.object(preview.builder, "build") as render:
            for path in (preview.ROOT, preview.ROOT.parent, preview.ROOT / "assets"):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    preview.build(destination=path)
            render.assert_not_called()

    def test_dependency_validation_and_skip(self):
        with patch.object(preview, "REQUIREMENTS", ("packaging>=24,<27",)), \
                patch.object(preview.sys, "prefix", "venv"), \
                patch.object(preview.sys, "base_prefix", "system"), \
                patch.object(preview, "version", side_effect={"packaging": "25.0"}.get), \
                patch.object(preview.subprocess, "run") as install:
            preview.ensure_dependencies()
        install.assert_not_called()
        for value in ("not-a-version", "23.0", "27.0"):
            with self.subTest(version=value), patch.object(preview, "REQUIREMENTS", ("packaging>=24,<27",)), \
                    patch.object(preview, "version", return_value=value):
                self.assertFalse(preview.dependencies_valid())

    def test_source_watch_tracks_inputs_only_and_recovers_from_errors(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(preview, "ROOT", Path(directory)), \
                patch.object(preview.builder, "SOURCE_FILES", ("robots.txt",)), \
                patch.object(preview.builder, "SOURCE_DIRS", ("content",)):
            root = Path(directory)
            for folder in ("content", "assets", "scripts", "_site", ".venv", ".git"):
                (root / folder).mkdir(parents=True, exist_ok=True)
            original = preview.source_state()
            (root / "_site/index.html").write_text("generated")
            (root / ".git/config").write_text("git")
            self.assertEqual(preview.source_state(), original)
            watched = root / "content/new.md"
            watched.write_text("source")
            self.assertIn(watched, preview.source_state())
            watched.unlink()
            self.assertEqual(preview.source_state(), original)

        with patch.object(preview, "source_state", side_effect=[{1: 1}, {1: 1}, {1: 2}, {1: 2}]), \
                patch.object(preview.time, "sleep", side_effect=[None] * 4 + [KeyboardInterrupt]), \
                patch.object(preview, "build", side_effect=[subprocess.CalledProcessError(1, "build"), (["2 articles"], [])]) as build_fn, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(KeyboardInterrupt):
                preview.watch({})
        self.assertEqual(build_fn.call_count, 2)
        self.assertIn("Build failed", output.getvalue())
        self.assertIn("Refresh your browser", output.getvalue())

    def test_http_handler_disables_cache_and_local_submission(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            page = root / "index.html"
            page.write_bytes(b"old")
            original = page.stat()
            server = preview.PreviewServer(("127.0.0.1", 0), partial(preview.PreviewHandler, directory=directory))
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port)
            try:
                with contextlib.redirect_stderr(io.StringIO()) as log:
                    conn.request("GET", "/index.html")
                    resp = conn.getresponse()
                    modified = resp.getheader("Last-Modified")
                    self.assertEqual(resp.read(), b"old")
                    self.assertEqual(log.getvalue(), "")
                    page.write_bytes(b"new")
                    os.utime(page, ns=(original.st_atime_ns, original.st_mtime_ns))
                    for method in ("GET", "HEAD"):
                        conn.request(method, "/index.html", headers={"If-Modified-Since": modified})
                        resp = conn.getresponse()
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
                        self.assertEqual(resp.read(), b"new" if method == "GET" else b"")
                    conn.request("GET", "/assets/js/submission-config.js")
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), b"window.HKUST_SUBMISSION_CONFIG={enabled:false,localPreview:true};\n")
                    conn.request("GET", "/missing.html")
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 404)
                    resp.read()
                    self.assertIn("/missing.html", log.getvalue())
            finally:
                conn.close()
                server.shutdown()
                worker.join()
                server.server_close()

    def fake_server(self, address, handler=None, ephemeral_port=54321):
        class Server:
            server_address = (address[0], ephemeral_port if address[1] == 0 else address[1])
            __enter__ = lambda self: self
            __exit__ = lambda self, *error: False
            serve_forever = shutdown = lambda self: None

        return Server()

    def run_preview_main(self, argv, server_side_effect, occupant=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.preview_root(root)
            with patch.object(preview, "ROOT", root), patch.object(preview, "SITE", root / "_site"), \
                    patch.object(preview.sys, "argv", ["preview.py", *argv]), \
                    patch.object(preview, "ensure_dependencies"), \
                    patch.object(preview, "rebuild", return_value=True), \
                    patch.object(preview, "watch", side_effect=KeyboardInterrupt), \
                    patch.object(preview, "PreviewServer", side_effect=server_side_effect) as server_cls, \
                    patch.object(preview, "inspect_port_occupant", return_value=occupant) as inspect_occupant, \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                try:
                    preview.main()
                    code = None
                except SystemExit as exc:
                    code = exc.code
        return code, stdout.getvalue(), stderr.getvalue(), server_cls, inspect_occupant

    def test_port_binding_fallback_and_occupant_diagnostics(self):
        code, out, _, server_cls, inspect_occupant = self.run_preview_main([], self.fake_server)
        self.assertIsNone(code)
        self.assertEqual([c.args[0] for c in server_cls.call_args_list], [("127.0.0.1", 8765)])
        inspect_occupant.assert_not_called()
        self.assertIn(f"{preview.SITE_NAME} http://127.0.0.1:8765/", out)

        busy = OSError(errno.EADDRINUSE, "in use")
        occupant = {"pid": 4321, "name": "python.exe", "cmdline": 'python "E:\\GitHub\\ExampleSite\\preview.py"'}
        code, out, _, server_cls, inspect_occupant = self.run_preview_main(
            [], [busy, self.fake_server(("127.0.0.1", 0), None, 54321)], occupant=occupant
        )
        self.assertIsNone(code)
        self.assertEqual([c.args[0] for c in server_cls.call_args_list], [("127.0.0.1", 8765), ("127.0.0.1", 0)])
        inspect_occupant.assert_called_once_with(8765)
        self.assertIn("端口 8765 已被占用：ExampleSite 本地预览（python.exe，PID 4321）", out)
        self.assertIn(f"{preview.SITE_NAME} 已切换到 http://127.0.0.1:54321/", out)

        code, _, err, server_cls, _ = self.run_preview_main(
            ["--port", "8765"], busy, occupant={"pid": 9001, "name": "nginx.exe", "cmdline": "nginx"}
        )
        self.assertEqual(code, 1)
        self.assertIn("端口 8765 已被占用：nginx.exe（PID 9001）", err)
        self.assertNotIn("已切换到", err)

        code, out, _, server_cls, _ = self.run_preview_main(["--port", "0"], self.fake_server)
        self.assertIsNone(code)
        self.assertIn(f"{preview.SITE_NAME} http://127.0.0.1:54321/", out)
        self.assertEqual(preview.format_port_in_use(8765, None), "端口 8765 已被占用（无法识别占用进程）")


if __name__ == "__main__":
    unittest.main()
