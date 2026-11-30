import argparse
import csv
import json
import os
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .assess import assess, evaluate_suite, extract_notice_fields, get_chooser
from .companies import competitor_intel, decode_gstin, enrich_company_online, ingest_companies, list_companies
from .discovery import STARTER_CATALOGUES, onboard_customer, run_product_pipeline
from .erp import ErpNextConnector
from .ledger import (
    assess_tenant,
    authenticate_partner,
    compare_sources,
    connect,
    create_partner,
    feed,
    get_tender,
    ingest,
    poll_source,
    poll_status,
    register_tenant,
    revoke_source,
    snapshot,
    tenant_feed,
)
from .companies import decode_gstin
from .predict import predict_tender_competition
from .sources import parse_cancellation, parse_extension, parse_notice


def make_handler(db, require_auth=False):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, result, status=200):
            payload = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            url = urlsplit(self.path)
            if url.path == "/v1/onboard":
                try:
                    length = int(self.headers.get("Content-Length", 0))
                    raw = self.rfile.read(length).decode("utf-8")
                    payload = json.loads(raw) if raw else {}
                    result = onboard_customer(
                        db,
                        payload["company_name"],
                        gstin=payload.get("gstin"),
                        raw_products=payload.get("products_text") or payload.get("products_csv"),
                        starter_pack=payload.get("starter_pack"),
                        partner_id=payload.get("partner_id", "pilot-erp"),
                    )
                except (ValueError, KeyError) as error:
                    self._send_json({"error": str(error)}, status=400)
                    return
                self._send_json(result)
                return
            self.send_error(404)

        def do_GET(self):
            url = urlsplit(self.path)
            auth_header = self.headers.get("Authorization")
            try:
                scope = authenticate_partner(db, auth_header) if (require_auth or auth_header) else None
            except PermissionError as error:
                self._send_json({"error": str(error)}, status=401)
                return
            origins = scope["origins"] if scope else None

            if url.path == "/v1/changes":
                try:
                    q = parse_qs(url.query)
                    result = feed(
                        db,
                        int(q.get("after", ["0"])[0]),
                        int(q.get("limit", ["100"])[0]),
                        origins=origins,
                    )
                except ValueError as error:
                    self.send_error(400, str(error))
                    return
                self._send_json(result)
                return
            if url.path == "/v1/snapshot":
                self._send_json(snapshot(db, origins=origins))
                return
            if url.path == "/v1/portals":
                self._send_json({"families": PORTAL_FAMILIES, "portals": DEFAULT_PORTALS})
                return
            if url.path == "/v1/starter-packs":
                self._send_json({"packs": {k: {"name": v["name"], "description": v["description"], "product_count": len(v["products"])} for k, v in STARTER_CATALOGUES.items()}})
                return
            if url.path == "/v1/onboard/decode-gstin":
                q = parse_qs(url.query)
                self._send_json(decode_gstin(q.get("gstin", [""])[0]))
                return
            if url.path == "/v1/companies":
                self._send_json({"companies": list_companies(db)})
                return
            if url.path == "/v1/competitors":
                q = parse_qs(url.query)
                result = competitor_intel(db, item=q.get("item", [None])[0], buyer=q.get("buyer", [None])[0], origins=origins)
                self._send_json(result)
                return
            if url.path.startswith("/v1/tenders/") and url.path.endswith("/predict"):
                tail = unquote(url.path[len("/v1/tenders/"):-len("/predict")])
                q = parse_qs(url.query)
                tenant = q.get("tenant", [None])[0]
                provider = q.get("provider", [None])[0]
                try:
                    if scope and tenant:
                        trow = db.execute("SELECT partner_id FROM tenants WHERE tenant_id=?", (tenant,)).fetchone()
                        if not trow or trow["partner_id"] != scope["partner_id"]:
                            raise PermissionError("Tenant belongs to a different partner")
                    result = predict_tender_competition(db, tail, tenant_id=tenant, provider=provider)
                except (KeyError, PermissionError) as error:
                    self._send_json({"error": str(error)}, status=404)
                    return
                self._send_json(result)
                return
            if url.path == "/v1/assessments":
                q = parse_qs(url.query)
                tenant_id = q.get("tenant", [""])[0]
                after = int(q.get("after", ["0"])[0])
                try:
                    if scope:
                        tenant = db.execute("SELECT partner_id FROM tenants WHERE tenant_id=?", (tenant_id,)).fetchone()
                        if not tenant or tenant["partner_id"] != scope["partner_id"]:
                            raise PermissionError("Tenant not found or belongs to a different partner")
                    result = tenant_feed(db, tenant_id, after=after)
                except (PermissionError, KeyError) as error:
                    self._send_json({"error": str(error)}, status=403)
                    return
                self._send_json(result)
                return
            if url.path.startswith("/v1/tenders/"):
                tail = unquote(url.path[len("/v1/tenders/"):])
                try:
                    if "/releases/" in tail:
                        pub_id, ver = tail.rsplit("/releases/", 1)
                        result = get_tender(db, pub_id, version=int(ver), origins=origins)
                    else:
                        result = get_tender(db, tail, origins=origins)
                except (KeyError, ValueError) as error:
                    self.send_error(404, str(error))
                    return
                self._send_json(result)
                return
            self.send_error(404)

    return Handler


def serve(db, port, require_auth=False, host="127.0.0.1"):
    """Serve the reader. The default stays loopback-only; a container passes an explicit bind address."""
    with HTTPServer((host, port), make_handler(db, require_auth=require_auth)) as server:
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".local/tenders.sqlite")
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("ingest").add_argument("file", nargs="+", type=Path)
    commands.add_parser("notice").add_argument("text", type=Path)
    commands.add_parser("extension").add_argument("text", type=Path)
    commands.add_parser("cancellation").add_argument("text", type=Path)
    commands.add_parser("extract").add_argument("text", type=Path)
    commands.add_parser("snapshot")
    commands.add_parser("portals")
    commands.add_parser("revoke").add_argument("origin")
    partner_cmd = commands.add_parser("partner-create")
    partner_cmd.add_argument("partner_id")
    partner_cmd.add_argument("origins", nargs="+")
    tenant_cmd = commands.add_parser("tenant-register")
    tenant_cmd.add_argument("tenant_id")
    tenant_cmd.add_argument("partner_id")
    tenant_cmd.add_argument("catalogue", type=Path)
    tenant_cmd.add_argument("--version", type=int, default=1)
    assess_tenant_cmd = commands.add_parser("tenant-assess")
    assess_tenant_cmd.add_argument("tenant_id")
    assess_tenant_cmd.add_argument("--provider", choices=["baseline", "openrouter", "gemini-decision-1", "jev"], default="baseline")
    assess_tenant_cmd.add_argument("--after", type=int, default=0)
    tenant_feed_cmd = commands.add_parser("tenant-feed")
    tenant_feed_cmd.add_argument("tenant_id")
    tenant_feed_cmd.add_argument("--after", type=int, default=0)
    cmp_cmd = commands.add_parser("compare")
    cmp_cmd.add_argument("direct_origin")
    cmp_cmd.add_argument("paid_origin")
    commands.add_parser("poll-status")
    poll_cmd = commands.add_parser("poll-once")
    poll_cmd.add_argument("origin")
    poll_cmd.add_argument("file", type=Path)
    comp_ingest_cmd = commands.add_parser("company-ingest")
    comp_ingest_cmd.add_argument("file", type=Path)
    commands.add_parser("companies")
    commands.add_parser("company-enrich").add_argument("name_or_url")
    comp_cmd = commands.add_parser("competitors")
    comp_cmd.add_argument("--item")
    comp_cmd.add_argument("--buyer")
    predict_cmd = commands.add_parser("predict")
    predict_cmd.add_argument("publisher_id")
    predict_cmd.add_argument("--tenant")
    predict_cmd.add_argument("--provider", choices=["jev"], default=None)
    upload_cmd = commands.add_parser("upload-catalogue")
    upload_cmd.add_argument("file", type=Path)
    upload_cmd.add_argument("--tenant", required=True)
    upload_cmd.add_argument("--partner", required=True)
    upload_cmd.add_argument("--no-ai", action="store_true")
    upload_cmd.add_argument("--competitors", action="store_true")
    onboard_cmd = commands.add_parser("onboard")
    onboard_cmd.add_argument("company_name")
    onboard_cmd.add_argument("--gstin")
    onboard_cmd.add_argument("--file", type=Path)
    onboard_cmd.add_argument("--text")
    onboard_cmd.add_argument("--starter-pack", choices=list(STARTER_CATALOGUES.keys()))
    onboard_cmd.add_argument("--partner", default="pilot-erp")
    commands.add_parser("starter-packs")
    erp_cmd = commands.add_parser("erp-sync")
    erp_cmd.add_argument("tenant_id")
    erp_cmd.add_argument("--base-url", required=True)
    erp_cmd.add_argument("--token", required=True)
    erp_cmd.add_argument("--after", type=int, default=0)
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
    serve_cmd = commands.add_parser("serve")
    serve_cmd.add_argument("--port", type=int, default=8765)
    serve_cmd.add_argument("--require-auth", action="store_true")
    serve_cmd.add_argument("--host", default="127.0.0.1", help="Bind address. Use 0.0.0.0 only behind a trusted proxy.")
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
    if args.cmd == "extract":
        print(json.dumps(extract_notice_fields(args.text.read_text()), indent=2))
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
            serve(db, args.port, require_auth=args.require_auth, host=args.host)
        elif args.cmd == "ingest":
            for file in args.file:
                print(ingest(db, file.read_bytes()))
        elif args.cmd == "snapshot":
            print(json.dumps(snapshot(db), indent=2))
        elif args.cmd == "revoke":
            print(json.dumps(revoke_source(db, args.origin), indent=2))
        elif args.cmd == "partner-create":
            print(json.dumps(create_partner(db, args.partner_id, args.origins), indent=2))
        elif args.cmd == "tenant-register":
            catalogue = json.loads(args.catalogue.read_text())
            print(json.dumps(register_tenant(db, args.tenant_id, args.partner_id, catalogue, catalogue_version=args.version), indent=2))
        elif args.cmd == "tenant-assess":
            chooser, method_name = get_chooser(args.provider)
            print(json.dumps(assess_tenant(db, args.tenant_id, after=args.after, chooser=chooser, method_name=method_name), indent=2))
        elif args.cmd == "tenant-feed":
            print(json.dumps(tenant_feed(db, args.tenant_id, after=args.after), indent=2))
        elif args.cmd == "poll-status":
            print(json.dumps(poll_status(db), indent=2))
        elif args.cmd == "poll-once":
            path = args.file
            print(json.dumps(poll_source(db, args.origin, lambda: path.read_bytes()), indent=2))
        elif args.cmd == "company-ingest":
            print(json.dumps(ingest_companies(db, args.file.read_bytes()), indent=2))
        elif args.cmd == "companies":
            print(json.dumps({"companies": list_companies(db)}, indent=2))
        elif args.cmd == "company-enrich":
            profile = enrich_company_online(args.name_or_url)
            print(json.dumps(ingest_companies(db, [profile]), indent=2))
            print(json.dumps(profile, indent=2))
        elif args.cmd == "competitors":
            print(json.dumps(competitor_intel(db, item=args.item, buyer=args.buyer), indent=2))
        elif args.cmd == "predict":
            print(json.dumps(predict_tender_competition(db, args.publisher_id, tenant_id=args.tenant, provider=args.provider), indent=2))
        elif args.cmd == "upload-catalogue":
            raw = args.file.read_bytes()
            result = run_product_pipeline(db, args.tenant, args.partner, raw, use_ai=not args.no_ai)
            if not args.competitors:
                result.pop("competitor_analysis", None)
            print(json.dumps(result, indent=2))
        elif args.cmd == "onboard":
            if args.gstin:
                print("GSTIN decoded:", json.dumps(decode_gstin(args.gstin), indent=2))
            raw = args.file.read_bytes() if args.file else args.text
            result = onboard_customer(
                db,
                args.company_name,
                gstin=args.gstin,
                raw_products=raw,
                starter_pack=args.starter_pack,
                partner_id=args.partner,
            )
            print(json.dumps(result, indent=2))
        elif args.cmd == "starter-packs":
            print(json.dumps({k: {"name": v["name"], "description": v["description"], "product_count": len(v["products"])} for k, v in STARTER_CATALOGUES.items()}, indent=2))
        elif args.cmd == "erp-sync":
            client = ErpNextConnector(args.base_url, args.token)
            page = tenant_feed(db, args.tenant_id, after=args.after)
            for item in page["events"]:
                release = db.execute("SELECT * FROM releases WHERE cursor=?", (item["cursor"],)).fetchone()
                from .ledger import _row_to_event
                event = _row_to_event(release)
                print(json.dumps(client.sync_event(event, item, args.tenant_id)))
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
