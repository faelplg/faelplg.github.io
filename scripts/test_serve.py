"""Testes do serve.py. Cada teste sobe o servidor de verdade numa porta livre,
servindo uma pasta temporária, e faz requisições HTTP como o navegador faz.

    python3 -m unittest discover -s scripts
"""
import errno
import http.client
import os
import pathlib
import selectors
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock
from urllib.parse import urlsplit

import serve as server_module

SCRIPT = pathlib.Path(__file__).resolve().parent / "serve.py"


class ServeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name) / "site"
        self.root.mkdir()
        (self.root / "assets").mkdir()
        (self.root / "assets/site.css").write_text(".site-node { border-radius: 16px; }")
        (self.root / "index.html").write_text("<!doctype html>")

    def serve(self, *args, env=None, timeout=3, command=None):
        """Espera a URL com prazo e encerra o processo em qualquer falha."""
        environment = {key: value for key, value in os.environ.items() if key != "PORT"}
        proc = subprocess.Popen([*(command or [sys.executable, str(SCRIPT)]),
                                 *args, "--directory", str(self.root)],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env={**environment, **(env or {})})

        def stop():
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=2)

        self.addCleanup(stop)
        self.last_process = proc
        output = b""
        deadline = time.monotonic() + timeout
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        self.fail(f"Startup timeout after {timeout}s: {output.decode(errors='replace')}")
                    chunk = os.read(proc.stdout.fileno(), 4096)
                    if not chunk:
                        self.fail(f"Server exited before startup: {output.decode(errors='replace')}")
                    output += chunk
                    for line in output.decode(errors="replace").splitlines(keepends=True):
                        if line.endswith("\n") and "http://localhost:" in line:
                            return line.strip().split()[-1]
        except BaseException:
            stop()
            raise

    def get(self, url, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=3) as res:
                return res.status, res.headers
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers

    def test_every_response_asks_the_browser_to_revalidate(self):
        base = self.serve("0")
        for path in ("assets/site.css", "index.html", ""):
            status, headers = self.get(base + path)
            self.assertEqual(status, 200, path)
            self.assertEqual(headers["Cache-Control"], "no-cache", path)
            self.assertIsNotNone(headers["Last-Modified"], path)

    def test_unchanged_file_revalidates_with_304(self):
        base = self.serve("0")
        _, headers = self.get(base + "assets/site.css")
        status, headers = self.get(base + "assets/site.css",
                                   {"If-Modified-Since": headers["Last-Modified"]})
        self.assertEqual(status, 304)
        self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_changed_file_is_served_again(self):
        base = self.serve("0")
        _, headers = self.get(base + "assets/site.css")
        later = time.time() + 5
        os.utime(self.root / "assets/site.css", (later, later))
        status, _ = self.get(base + "assets/site.css", {"If-Modified-Since": headers["Last-Modified"]})
        self.assertEqual(status, 200)

    def test_port_comes_from_the_environment_when_not_given(self):
        base = self.serve(env={"PORT": "0"})
        self.assertRegex(base, r"^http://localhost:\d+/$")
        self.assertNotEqual(base, "http://localhost:0/")

    def request(self, base, path, method="GET"):
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(base).port, timeout=3)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def assert_startup_error(self, *args, env=None):
        result = subprocess.run([sys.executable, str(SCRIPT), *args],
                                env={**os.environ, **(env or {})},
                                capture_output=True, text=True, timeout=3)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertNotIn("Traceback", output)
        return result, output

    def test_invalid_ports_fail_cleanly(self):
        for value in ("abc", " 80 ", "1_000", "+5", "-1", "65536"):
            with self.subTest(value=value):
                _, output = self.assert_startup_error(env={"PORT": value})
                self.assertIn("invalid port / PORT value", output)
        for value in ("abc", " 80 ", "1_000", "+5", "-1", "65536"):
            with self.subTest(cli=value):
                result, _ = self.assert_startup_error(value)
                self.assertEqual(result.returncode, 2)

    def test_invalid_directories_fail_cleanly(self):
        for directory in (self.root / "missing", self.root / "index.html"):
            with self.subTest(directory=directory):
                result, output = self.assert_startup_error("0", "--directory", str(directory))
                self.assertEqual(result.returncode, 2)
                self.assertIn("invalid directory", output)
                self.assertIn(str(directory), output)

    def test_cli_port_overrides_invalid_environment(self):
        base = self.serve("0", env={"PORT": "abc"})
        self.assertEqual(self.request(base, "/")[0], 200)

    def test_busy_port_fails_cleanly(self):
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen()
            port = holder.getsockname()[1]
            _, output = self.assert_startup_error(str(port))
        self.assertIn(str(port), output)
        self.assertIn("in use", output.lower())

    def test_dotfiles_are_blocked_and_omitted_from_listings(self):
        (self.root / ".hidden").write_text("hidden")
        (self.root / ".git").mkdir()
        (self.root / ".git/config").write_text("private")
        (self.root / "assets/.nested").write_text("hidden")
        base = self.serve("0")
        for path in ("/.hidden", "/.git/config", "//.hidden", "//.git/config",
                     "/%2ehidden", "/.git%2fconfig",
                     "/assets/.nested", "/assets/%2Enested"):
            for method in ("GET", "HEAD"):
                with self.subTest(path=path, method=method):
                    status, headers, _ = self.request(base, path, method)
                    self.assertEqual(status, 404)
                    self.assertEqual(headers["Cache-Control"], "no-cache")
        (self.root / "index.html").unlink()
        for path in ("/", "/assets/"):
            status, headers, body = self.request(base, path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Cache-Control"], "no-cache")
            for hidden in (b".hidden", b".git", b".nested"):
                self.assertNotIn(hidden, body)

    def test_path_traversal_never_serves_outside_root(self):
        sentinel = self.root.parent / "secret.txt"
        content = f"outside-root-sentinel:{self.root.parent.name}".encode()
        sentinel.write_bytes(content)
        self.assertTrue(sentinel.is_file())
        (self.root / "sub").mkdir()
        base = self.serve("0")
        for path in ("/../secret.txt", "/%2e%2e/secret.txt",
                     "/..%2fsecret.txt", "/sub/../../secret.txt"):
            for method in ("GET", "HEAD"):
                with self.subTest(path=path, method=method):
                    status, headers, body = self.request(base, path, method)
                    self.assertEqual(status, 404)
                    self.assertNotIn(content, body)
                    self.assertEqual(headers["Cache-Control"], "no-cache")

    def test_loopback_binding_and_default_port(self):
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(sys, "argv", [str(SCRIPT)]), \
                mock.patch.object(server_module.http.server, "ThreadingHTTPServer") as server, \
                mock.patch("builtins.print"):
            server.return_value.__enter__.return_value.serve_forever.side_effect = KeyboardInterrupt
            server_module.main()
            self.assertEqual(server.call_args.args[0], ("127.0.0.1", 4174))
        base = self.serve("0")
        self.assertEqual(urlsplit(base).hostname, "localhost")
        self.assertEqual(self.request(base, "/")[0], 200)

    def test_other_bind_errors_are_reported(self):
        with mock.patch.object(sys, "argv", [str(SCRIPT), "0"]), \
                mock.patch.object(server_module.http.server, "ThreadingHTTPServer",
                                  side_effect=OSError(errno.EACCES, "Permission denied")), \
                mock.patch("sys.stderr") as stderr:
            self.assertNotEqual(server_module.main(), 0)
            output = "".join(call.args[0] for call in stderr.write.call_args_list)
            self.assertIn("Permission denied", output)
            self.assertNotIn("in use", output)

    def test_startup_timeout_stops_silent_server(self):
        for output in ("", "partial output"):
            with self.subTest(output=output):
                start = time.monotonic()
                with self.assertRaisesRegex(AssertionError, "Startup timeout.*" + output):
                    self.serve(timeout=0.5, command=[sys.executable, "-c",
                               f"import sys, time; sys.stdout.write({output!r}); "
                               "sys.stdout.flush(); time.sleep(60)"])
                self.assertLess(time.monotonic() - start, 3)
                self.assertIsNotNone(self.last_process.poll())
                self.assertTrue(self.last_process.stdout.closed)

    def test_early_exit_stops_startup_helper(self):
        with self.assertRaisesRegex(AssertionError, "Server exited.*startup failed"):
            self.serve(command=[sys.executable, "-c", "print('startup failed')"])
        self.assertIsNotNone(self.last_process.poll())
        self.assertTrue(self.last_process.stdout.closed)


if __name__ == "__main__":
    unittest.main()
