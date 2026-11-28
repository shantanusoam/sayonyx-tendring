import argparse
import csv
import json
import os
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .assess import assess, evaluate_suite, get_chooser
from .ledger import compare_sources, connect, feed, get_tender, ingest, revoke_source, snapshot
from .portals import DEFAULT_PORTALS, PORTAL_FAMILIES
from .sources import parse_cancellation, parse_extension, parse_notice


def make_handler(db):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, result, status=200):
            payload = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            url = urlsplit(self.path)
            if url.path == "/v1/changes":
                try:
                    q = parse_qs(url.query)
                    result = feed(db, int(q.get("after", ["0"])[0]), int(q.get("limit", ["100"])[0]))
                except ValueError as error:
                    self.send_error(400, str(error))
                    return
                self._send_json(result)
                return
            if url.path == "/v1/snapshot":
                self._send_json(snapshot(db))
                return
            if url.path == "/v1/portals":
                self._send_json({"families": PORTAL_FAMILIES, "portals": DEFAULT_PORTALS})
                return
            if url.path.startswith("/v1/tenders/"):
                tail = unquote(url.path[len("/v1/tenders/"):])
                try:
                    if "/releases/" in tail:
                        pub_id, ver = tail.rsplit("/releases/", 1)
                        result = get_tender(db, pub_id, version=int(ver))
                    else:
                        result = get_tender(db, tail)
                except (KeyError, ValueError) as error:
                    self.send_error(404, str(error))
                    return
                self._send_json(result)
                return
            self.send_error(404)

    return Handler


def serve(db, port):
    with HTTPServer(("127.0.0.1", port), make_handler(db)) as server:
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".local/tenders.sqlite")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("ingest").add_argument("file", nargs="+", type=Path)
    commands.add_parser("notice").add_argument("text", type=Path)
    commands.add_parser("extension").add_argument("text", type=Path)
    commands.add_parser("cancellation").add_argument("text", type=Path)
    commands.add_parser("snapshot")
    commands.add_parser("portals")
    commands.add_parser("revoke").add_argument("origin")
    cmp_cmd = commands.add_parser("compare")
    cmp_cmd.add_argument("direct_origin")
    cmp_cmd.add_argument("paid_origin")
    out = commands.add_parser("changes")
    out.add_argument("--after", type=int, default=0)
    out.add_argument("--limit", type=int, default=100)
    out.add_argument("--csv", action="store_true")
    match = commands.add_parser("assess")
    match.add_argument("catalogue", type=Path)
    match.add_argument("--model", action="store_true")
    match.add_argument("--provider", choices=["baseline", "openrouter", "gemini-decision-1", "jev"], default=None)
    match.add_argument("--after", type=int, default=0)
    eval_cmd = commands.add_parser("evaluate")
    eval_cmd.add_argument("catalogue", type=Path)
    eval_cmd.add_argument("--model", action="store_true")
    eval_cmd.add_argument("--provider", choices=["baseline", "openrouter", "gemini-decision-1", "jev"], default=None)
    commands.add_parser("serve").add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.cmd == "notice":
        print(json.dumps(parse_notice(args.text.read_text()), indent=2))
        return
    if args.cmd == "extension":
        print(json.dumps(parse_extension(args.text.read_text()), indent=2))
        return
    if args.cmd == "cancellation":
        print(json.dumps(parse_cancellation(args.text.read_text()), indent=2))
        return
    if args.cmd == "portals":
        print(json.dumps({"families": PORTAL_FAMILIES, "portals": DEFAULT_PORTALS}, indent=2))
        return
    if args.cmd == "evaluate":
        catalogue = json.loads(args.catalogue.read_text())
        provider = args.provider or ("openrouter" if args.model else "baseline")
        chooser, method_name = get_chooser(provider)
        cost = 0.000014 if provider in ("jev", "gemini-decision-1") else (0.00005 if provider == "openrouter" else 0.0)
        print(json.dumps(evaluate_suite(catalogue, chooser=chooser, model_version=method_name, cost_per_call=cost), indent=2))
        return
    with closing(connect(args.db)) as db:
        if args.cmd == "serve":
            serve(db, args.port)
        elif args.cmd == "ingest":
            for file in args.file:
                print(ingest(db, file.read_bytes()))
        elif args.cmd == "snapshot":
            print(json.dumps(snapshot(db), indent=2))
        elif args.cmd == "revoke":
            print(json.dumps(revoke_source(db, args.origin), indent=2))
        elif args.cmd == "compare":
            print(json.dumps(compare_sources(db, args.direct_origin, args.paid_origin), indent=2))
        elif args.cmd == "assess":
            catalogue = json.loads(args.catalogue.read_text())
            provider = args.provider or ("openrouter" if args.model else "baseline")
            chooser, method_name = get_chooser(provider)
            page = feed(db, args.after)
            for event in page["events"]:
                result = assess(event, catalogue, chooser=chooser, method_name=method_name)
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
