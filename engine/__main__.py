import argparse
import csv
import json
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .assess import assess, model_choice
from .ledger import connect, ingest, feed
from .sources import parse_extension, parse_notice


def serve(db, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            url = urlsplit(self.path)
            if url.path != "/v1/changes":
                self.send_error(404)
                return
            try:
                q = parse_qs(url.query)
                result = feed(db, int(q.get("after", ["0"])[0]), int(q.get("limit", ["100"])[0]))
            except ValueError as error:
                self.send_error(400, str(error))
                return
            payload = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
    with HTTPServer(("127.0.0.1", port), Handler) as server:
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".local/tenders.sqlite")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("ingest").add_argument("file", nargs="+", type=Path)
    commands.add_parser("notice").add_argument("text", type=Path)
    commands.add_parser("extension").add_argument("text", type=Path)
    out = commands.add_parser("changes")
    out.add_argument("--after", type=int, default=0)
    out.add_argument("--limit", type=int, default=100)
    out.add_argument("--csv", action="store_true")
    match = commands.add_parser("assess")
    match.add_argument("catalogue", type=Path)
    match.add_argument("--model", action="store_true")
    match.add_argument("--after", type=int, default=0)
    commands.add_parser("serve").add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.cmd == "notice":
        print(json.dumps(parse_notice(args.text.read_text()), indent=2))
        return
    if args.cmd == "extension":
        print(json.dumps(parse_extension(args.text.read_text()), indent=2))
        return
    with closing(connect(args.db)) as db:
        if args.cmd == "serve":
            serve(db, args.port)
        elif args.cmd == "ingest":
            for file in args.file:
                print(ingest(db, file.read_bytes()))
        elif args.cmd == "assess":
            catalogue = json.loads(args.catalogue.read_text())
            page = feed(db, args.after)
            for event in page["events"]:
                result = assess(event, catalogue, model_choice if args.model else None)
                print(json.dumps({"cursor": event["cursor"], "tender": event["facts"]["tender"], **result}))
        else:
            page = feed(db, args.after, args.limit)
            if args.csv:
                writer = csv.writer(sys.stdout)
                writer.writerow(["cursor","tender","revision","deadline","quantity","item","poles","amps","sha256"])
                for e in page["events"]:
                    def safe(value):
                        return "'" + value if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")) else value
                    writer.writerow([e["cursor"], *(safe(e["facts"].get(k, "")) for k in
                                     ("tender","revision","deadline","quantity","item","poles","amps")), e["evidence"]["sha256"]])
            else:
                print(json.dumps(page, indent=2))


if __name__ == "__main__":
    main()
