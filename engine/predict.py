"""Predictive competitor participation, L1 price band, and next-bid preparation model."""
import json

from .assess import _openrouter_post
from .companies import competitor_intel, get_company
from .ledger import get_tender


def _hard_turnover_filter(company, required_turnover, mse_exempt=True, startup_exempt=True):
    """Apply tender turnover requirement with MSE/Startup exemptions."""
    if required_turnover is None:
        return True, "no_turnover_requirement"
    turnover = company.get("avg_annual_turnover_lakhs")
    if turnover is not None and turnover >= required_turnover:
        return True, "meets_turnover"
    if mse_exempt and company.get("msme_tier") in ("Micro", "Small"):
        return True, "mse_exempt"
    if startup_exempt and company.get("startup_recognized"):
        return True, "startup_exempt"
    return False, "below_turnover"


def predict_tender_competition(db, publisher_id, tenant_id=None, provider=None):
    """Predict applicants, technical qualification, quoted L1 band, and preparation steps for a new tender."""
    event = get_tender(db, publisher_id)
    facts = event["facts"]
    item = facts.get("item") or (facts.get("lines") or [{}])[0].get("item")
    quantity = int(facts.get("quantity") or 1)
    buyer = facts.get("buyer") or facts.get("organisation")
    required_turnover = facts.get("min_turnover_lakhs")
    if required_turnover is None:
        for clause in facts.get("eligibility_clauses", []):
            if clause.get("clause") == "min_turnover_lakhs":
                required_turnover = float(clause["value"])

    intel = competitor_intel(db, item=item)
    historical = intel["competitors"]
    candidates = []
    for comp in historical:
        company_id = comp["company_id"]
        try:
            profile = get_company(db, company_id)
        except KeyError:
            profile = {"legal_name": comp["seller_name"], "avg_annual_turnover_lakhs": None, "msme_tier": "Micro" if comp["mse_seller"] else "None", "startup_recognized": False, "mii_class": "Class-I", "oem_brands": comp["offered_brands"], "active_states": []}

        eligible, eligibility_note = _hard_turnover_filter(profile, required_turnover)
        hard_score = 1.0 if eligible else 0.0
        historical_qual = comp["technical_qualification_rate"]
        qual_prob = round(0.4 * hard_score + 0.6 * historical_qual, 4)
        if not eligible and historical_qual == 0:
            qual_prob = 0.05

        buyer_affinity = 0.9 if (buyer and any(buyer in b or b in buyer for b in comp.get("buyers", []))) else 0.55
        category_affinity = 0.85 if item and item in profile.get("active_categories", []) else 0.6
        regional_affinity = 0.75 if profile.get("active_states") else 0.5
        ticket_size_fit = 0.9 if profile.get("avg_annual_turnover_lakhs", 0) and profile["avg_annual_turnover_lakhs"] >= 1 else 0.6
        p_apply = round(
            qual_prob * (0.35 * buyer_affinity + 0.35 * category_affinity + 0.15 * regional_affinity + 0.15 * ticket_size_fit),
            4,
        )

        unit_stats = comp["unit_price_stats_inr"]
        base_unit = unit_stats.get("last_l1") or unit_stats.get("median") or unit_stats.get("last_quoted") or 1000.0
        quote_variance = -0.025 if comp["l1_wins"] > 0 else 0.03
        predicted_quote = round(base_unit * (1 + quote_variance), 2)
        is_mse = profile.get("msme_tier") in ("Micro", "Small") or comp["mse_seller"]
        mii_class = profile.get("mii_class", "Class-I")

        candidates.append({
            "seller_name": comp["seller_name"],
            "company_id": company_id,
            "offered_brands": profile.get("oem_brands") or comp["offered_brands"],
            "financials_lakhs": {
                "avg_annual_turnover": profile.get("avg_annual_turnover_lakhs"),
                "paid_up_capital": profile.get("paid_up_capital_lakhs"),
                "net_worth": profile.get("net_worth_lakhs"),
            },
            "msme_tier": profile.get("msme_tier"),
            "mii_class": mii_class,
            "eligibility_note": eligibility_note,
            "technical_qualification_probability": qual_prob,
            "p_apply": p_apply,
            "predicted_unit_quote_inr": predicted_quote,
            "historical_l1_wins": comp["l1_wins"],
            "mse_price_match_right": is_mse,
            "mii_price_match_right": mii_class == "Class-I",
        })
    candidates.sort(key=lambda c: -c["p_apply"])

    active_candidates = [c for c in candidates if c["p_apply"] >= 0.3]
    pool = active_candidates if active_candidates else candidates
    qualified = [c for c in pool if c["technical_qualification_probability"] >= 0.5]
    if not qualified:
        qualified = pool

    if qualified:
        predicted_l1_unit = round(min(c["predicted_unit_quote_inr"] for c in qualified), 2)
        l1_winner = min(qualified, key=lambda c: (c["predicted_unit_quote_inr"], -c["p_apply"]))["seller_name"]
        mse_threats = [
            c["seller_name"] for c in qualified
            if c["mse_price_match_right"] and predicted_l1_unit <= c["predicted_unit_quote_inr"] <= round(predicted_l1_unit * 1.15, 2)
        ]
        mii_threats = [
            c["seller_name"] for c in qualified
            if c["mii_price_match_right"] and predicted_l1_unit <= c["predicted_unit_quote_inr"] <= round(predicted_l1_unit * 1.20, 2)
        ]
    else:
        predicted_l1_unit = 1000.0
        l1_winner = None
        mse_threats = []
        mii_threats = []

    mse_ceiling = round(predicted_l1_unit * 1.15, 2)
    mii_ceiling = round(predicted_l1_unit * 1.20, 2)
    safe_quote = round(predicted_l1_unit * 0.995, 2)
    projected_total = round(predicted_l1_unit * quantity, 2)

    tenant_summary = None
    if tenant_id:
        row = db.execute(
            "SELECT assessment FROM tenant_assessments WHERE tenant_id=? AND publisher_id=? ORDER BY cursor DESC LIMIT 1",
            (tenant_id, publisher_id),
        ).fetchone()
        if row:
            tenant_summary = json.loads(row["assessment"])

    technical_checklist = []
    if tenant_summary and tenant_summary.get("eligibility_checks"):
        for clause in tenant_summary["eligibility_checks"]:
            technical_checklist.append(f"Submit: {clause.get('clause')} = {clause.get('value')} (source: {clause.get('locator')})")
    for reason in intel["common_disqualification_reasons"]:
        technical_checklist.append(f"Avoid past Phase-I rejection pitfall: {reason['reason']} ({reason['occurrences']} historical disqualification(s))")
    if required_turnover:
        technical_checklist.append(f"Document 3-year average annual turnover >= Rs {required_turnover} lakh, or upload valid MSE/Startup exemption certificate.")
    technical_checklist.append("Upload tender-specific OEM Authorization Certificate from the manufacturer.")

    result = {
        "target_tender": {
            "publisher_id": publisher_id,
            "revision": facts.get("revision"),
            "item": item,
            "quantity": quantity,
            "buyer": buyer,
            "deadline": facts.get("deadline"),
            "min_turnover_lakhs": required_turnover,
        },
        "tenant_assessment": tenant_summary,
        "historical_bids_analyzed": intel["historical_bids_analyzed"],
        "predicted_applicants": candidates,
        "price_prediction": {
            "predicted_l1_unit_inr": predicted_l1_unit,
            "projected_l1_total_inr": projected_total,
            "predicted_l1_winner": l1_winner,
            "mse_l1_plus_15_ceiling_unit_inr": mse_ceiling,
            "mii_l1_plus_20_ceiling_unit_inr": mii_ceiling,
            "mse_matching_threats": mse_threats,
            "mii_matching_threats": mii_threats,
            "recommended_winning_unit_quote_inr": safe_quote,
            "recommended_total_quote_inr": round(safe_quote * quantity, 2),
        },
        "preparation_playbook": {
            "technical_document_checklist": technical_checklist,
            "pricing_strategy": (
                f"Target unit quote <= Rs {safe_quote} to beat predicted L1 Rs {predicted_l1_unit}. "
                + (f"MSE sellers {mse_threats} can match L1 within 15% band up to Rs {mse_ceiling}; hold margin for counter-matching." if mse_threats else "No immediate MSE L1+15% counter-matching threat detected.")
            ),
        },
        "model_version": "deterministic-competitor-financial-v1",
    }

    if provider:
        decision_state = {
            "tender": result["target_tender"],
            "tenant_assessment": tenant_summary,
            "top_candidates": candidates[:5],
            "price_prediction": result["price_prediction"],
        }
        payload = {
            "model": "typesafe/jev-1.13",
            "state": json.dumps(decision_state, default=str),
            "questions": {
                "most_likely_competitor": {
                    "type": "choice",
                    "instructions": "Which competitor is most likely to win L1 on this tender, or NONE?",
                    "criteria": {c["seller_name"]: f"p_apply={c['p_apply']}, quote={c['predicted_unit_quote_inr']}" for c in candidates[:5]} | {"NONE": "No clear competitor"},
                },
                "high_price_war_risk": {
                    "type": "noul",
                    "instructions": "Is there a high risk of aggressive price undercutting and MSE/MII matching competition?",
                },
                "bid_readiness": {
                    "type": "score",
                    "instructions": "How ready is the tenant to bid and win on technical and pricing grounds?",
                    "criteria": ["0 = not ready (spec or documents missing)", "1 = review required", "2 = ready to bid confidently"],
                },
            },
        }
        body = _openrouter_post("https://openrouter.ai/api/alpha/decisions", payload)
        answers = body.get("answers", {})
        result["ai_decision"] = {
            "model": body.get("model", "typesafe/jev-1.13"),
            "most_likely_competitor": answers.get("most_likely_competitor", {}).get("choice"),
            "high_price_war_probability": answers.get("high_price_war_risk", {}).get("noul"),
            "bid_readiness_score": answers.get("bid_readiness", {}).get("score"),
            "cost_usd": body.get("usage", {}).get("cost"),
        }
        result["model_version"] = "deterministic-v1+typesafe/jev-1.13"

    return result
