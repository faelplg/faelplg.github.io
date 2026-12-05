"""Servidor local da galeria e dos design systems.

O `python3 -m http.server` só manda `Last-Modified`, sem `Cache-Control`. O
navegador então estima por conta própria quanto tempo uma cópia vale (cerca de
10% da idade do arquivo) e serve CSS e JS velhos do cache sem perguntar nada,
nem no Cmd+R: a página nova sai com o estilo antigo. Aqui toda resposta leva
`Cache-Control: no-cache`, que obriga a revalidar a cada carga. Arquivo que
não mudou volta como 304, sem corpo.

    python3 scripts/serve.py            # porta $PORT, ou 4174
    python3 scripts/serve.py 8000
    python3 scripts/serve.py 0          # porta livre escolhida pelo sistema
"""
import argparse
import errno
import functools
import html
import http.server
import io
import os
import pathlib
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent


class NoCacheHandler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        path = urllib.parse.unquote(self.path.split("?", 1)[0].split("#", 1)[0])
        if any(segment.startswith(".") for segment in path.split("/")):
            self.send_error(404, "File not found")
            return None
        return super().send_head()

    def list_directory(self, path):
        """Lista somente entradas visíveis, inclusive em subpastas."""
        try:
            names = sorted(name for name in os.listdir(path) if not name.startswith("."))
        except OSError:
            self.send_error(404, "Directory not found")
            return None
        title = html.escape(urllib.parse.unquote(self.path.split("?", 1)[0].split("#", 1)[0]))
        lines = [f'<!doctype html><html><head><meta charset="utf-8">'
                 f'<title>Directory listing for {title}</title></head>',
                 f'<body><h1>Directory listing for {title}</h1><ul>']
        for name in names:
            label = name + ("/" if os.path.isdir(os.path.join(path, name)) else "")
            href = urllib.parse.quote(label, errors="surrogatepass")
            lines.append(f'<li><a href="{href}">{html.escape(label)}</a></li>')
        lines.append("</ul></body></html>")
        body = "\n".join(lines).encode("utf-8", errors="surrogateescape")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        return io.BytesIO(body)

    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


def port_number(value):
    if not value.isascii() or not value.isdecimal():
        raise argparse.ArgumentTypeError(f"invalid port / PORT value: {value!r}")
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid port / PORT value: {value!r}") from None
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"invalid port / PORT value: {value!r} (expected 0..65535)")
    return port


def main():
    parser = argparse.ArgumentParser(description="Servidor local sem cache heurístico.")
    parser.add_argument("port", nargs="?", type=port_number, default=os.environ.get("PORT", "4174"))
    parser.add_argument("--directory", default=str(ROOT), help="pasta servida (padrão: raiz do repositório)")
    args = parser.parse_args()
    if not os.path.isdir(args.directory):
        parser.error(f"invalid directory: {args.directory!r} (expected an existing directory)")

    handler = functools.partial(NoCacheHandler, directory=args.directory)
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", args.port), handler)
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            print(f"Port {args.port} is already in use.", file=sys.stderr)
        else:
            print(f"Cannot listen on port {args.port}: {error}", file=sys.stderr)
        return 1
    with server:
        print(f"Servindo {args.directory} em http://localhost:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    sys.exit(main())
