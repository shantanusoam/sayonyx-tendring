"""ERPNext / Frappe Opportunity reference connector using the standard Frappe REST API."""
import json
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


class ErpNextConnector:
    """Synchronize Sayonyx-owned custom fields on ERPNext Opportunities, preserving ERP-owned state."""

    def __init__(self, base_url, api_token):
        self.base_url = base_url.rstrip("/")
        self.api_token = api_token

    def _request(self, method, path, payload=None):
        req = Request(
            f"{self.base_url}{path}",
            method=method,
            headers={
                "Authorization": f"token {self.api_token}",
                "Content-Type": "application/json",
                "User-Agent": "sayonyx-engine/1.0",
            },
            data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        )
        try:
            with urlopen(req, timeout=30) as resp:
                return json.load(resp)
        except HTTPError as error:
            raise ValueError(f"ERPNext REST error ({error.code}): {error.read().decode()}") from error

    def find_opportunity(self, process_id):
        path = (
            '/api/resource/Opportunity?filters=[["custom_sayonyx_process_id","=",'
            + json.dumps(process_id)
            + ']]&fields=["*"]'
        )
        body = self._request("GET", path)
        records = body.get("data", [])
        return records[0] if records else None

    def sync_event(self, event, assessment, tenant_id):
        """Create or update an ERPNext Opportunity from a Sayonyx release and tenant assessment."""
        ev = event["evidence"]
        facts = event["facts"]
        process_id = f"{ev['origin']}:{ev['publisher_id']}"
        existing = self.find_opportunity(process_id)
        current_revision = facts["revision"]
        review_required = 1 if assessment.get("status") != "spec_match" or event.get("changes") else 0
        sayonyx_fields = {
            "custom_sayonyx_process_id": process_id,
            "custom_sayonyx_revision": current_revision,
            "custom_sayonyx_tenant_id": tenant_id,
            "custom_sayonyx_deadline": facts.get("deadline"),
            "custom_sayonyx_sku": assessment.get("sku"),
            "custom_sayonyx_status": assessment.get("status"),
            "custom_sayonyx_review_required": review_required,
        }
        if existing:
            if current_revision <= existing.get("custom_sayonyx_revision", 0):
                return {"action": "stale", "opportunity": existing.get("name")}
            self._request(
                "PUT",
                f"/api/resource/Opportunity/{quote(str(existing['name']), safe='')}",
                {"data": sayonyx_fields},
            )
            return {"action": "updated", "opportunity": existing.get("name")}
        create_payload = {
            "data": {
                "opportunity_type": "Sales",
                "status": "Open",
                "title": f"Sayonyx Tender {ev['publisher_id']}",
                **sayonyx_fields,
            }
        }
        body = self._request("POST", "/api/resource/Opportunity", create_payload)
        name = body.get("data", {}).get("name")
        return {"action": "created", "opportunity": name}
