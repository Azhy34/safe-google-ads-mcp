import sys
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse
from google.api_core import protobuf_helpers

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import policy
from core.client import get_ads_client
from core.config import CUSTOMER_ID
from shield.error_shield import ApiError, ServiceResult, Telemetry, handle_google_ads_errors
from shield.models_ad import (
    GoogleRSAAdRecord, DeployGoldenRSARequest, AdStatusUpdateRequest,
    PinRsaHeadline2Request, UnpinRsaHeadline2Request, HeadlineAsset, DescriptionAsset
)

@handle_google_ads_errors
def list_campaign_ads(campaign_id: str, customer_id: str = CUSTOMER_ID) -> List[GoogleRSAAdRecord]:
    """
    Fetches all Responsive Search Ads in a campaign with headline/description arrays and approval status.
    """
    client = get_ads_client()
    ga_service = client.get_service("GoogleAdsService")
    
    query = f"""
        SELECT
            ad_group_ad.ad.id,
            ad_group_ad.ad_group,
            ad_group_ad.status,
            ad_group_ad.ad.final_urls,
            ad_group_ad.ad.responsive_search_ad.headlines,
            ad_group_ad.ad.responsive_search_ad.descriptions,
            ad_group_ad.policy_summary.approval_status
        FROM ad_group_ad
        WHERE campaign.id = {campaign_id}
          AND ad_group_ad.status != 'REMOVED'
          AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
    """
    response = ga_service.search(customer_id=customer_id, query=query)
    
    results = []
    for row in response:
        aga = row.ad_group_ad
        ad = aga.ad
        rsa = ad.responsive_search_ad
        
        headlines = []
        for h in rsa.headlines:
            pinned = h.pinned_field.name if hasattr(h.pinned_field, "name") and h.pinned_field else None
            perf = h.asset_performance_label.name if hasattr(h.asset_performance_label, "name") and h.asset_performance_label else None
            headlines.append(HeadlineAsset(
                text=h.text,
                pinned_field=pinned,
                asset_performance_label=perf
            ))
            
        descriptions = []
        for d in rsa.descriptions:
            pinned = d.pinned_field.name if hasattr(d.pinned_field, "name") and d.pinned_field else None
            perf = d.asset_performance_label.name if hasattr(d.asset_performance_label, "name") and d.asset_performance_label else None
            descriptions.append(DescriptionAsset(
                text=d.text,
                pinned_field=pinned,
                asset_performance_label=perf
            ))
            
        approval = aga.policy_summary.approval_status.name if hasattr(aga.policy_summary.approval_status, "name") else str(aga.policy_summary.approval_status)
        ag_id = aga.ad_group.split("/")[-1] if hasattr(aga, "ad_group") else ""
        
        results.append(GoogleRSAAdRecord(
            id=str(ad.id),
            resource_name=aga.resource_name,
            ad_group_id=ag_id,
            status=aga.status.name if hasattr(aga.status, "name") else str(aga.status),
            headlines=headlines,
            descriptions=descriptions,
            final_urls=list(ad.final_urls),
            approval_status=approval
        ))
    return results


@handle_google_ads_errors
def deploy_golden_rsa(req: DeployGoldenRSARequest, customer_id: str = CUSTOMER_ID) -> str:
    """
    Deploys or updates a Golden 15/4 RSA in-place with Headline 1 DKI pinning and URL compliance.
    - If `req.ad_id` is provided, or if the ad group already has an ENABLED RSA, updates that existing RSA
      in-place via AdService.mutate_ads (preserving its ad_id and history without creating duplicates)
      and pauses any extra enabled RSAs so only 1 clean RSA stays active.
    - Only creates a new AdGroupAd if the ad group currently has 0 enabled RSAs (and `req.ad_id` is None).
    """
    client = get_ads_client()
    aga_service = client.get_service("AdGroupAdService")
    ad_service = client.get_service("AdService")
    ga_service = client.get_service("GoogleAdsService")

    query_existing = f"""
        SELECT ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status
        FROM ad_group_ad
        WHERE ad_group.id = {req.ad_group_id}
          AND ad_group_ad.status != 'REMOVED'
          AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
        ORDER BY ad_group_ad.ad.id ASC
    """
    all_rows = list(ga_service.search(customer_id=customer_id, query=query_existing))
    enabled_rows = [r for r in all_rows if r.ad_group_ad.status.name == "ENABLED"]

    target_ad_id = req.ad_id
    if target_ad_id:
        matching = [r for r in all_rows if str(r.ad_group_ad.ad.id) == target_ad_id]
        if not matching:
            raise ValueError(f"RSA Ad {target_ad_id} not found in AdGroup {req.ad_group_id}.")
    elif enabled_rows:
        # Default to updating the newest enabled RSA in-place instead of creating a duplicate
        target_ad_id = str(enabled_rows[-1].ad_group_ad.ad.id)

    if target_ad_id:
        # This update rewrites the ad from plain texts and pins Headline 1 only: any other pin (pin_rsa_headline2) would
        # disappear without a word, so such an ad is refused.
        live = _read_rsa(ga_service, customer_id, req.ad_group_id, target_ad_id)
        if live:
            extra = [f"{pin}: '{text}'" for i, (text, pin) in enumerate(live["headlines"])
                     if pin and not (pin == "HEADLINE_1" and "{keyword:" in text.lower())]
            extra += [f"{pin}: '{text}'" for text, pin in live["descriptions"] if pin]
            if extra:
                return _ad_refusal(
                    "EXTRA_PINS_WOULD_BE_LOST",
                    f"RSA {target_ad_id} has pins that this tool would drop: {'; '.join(extra)}. Nothing was written. "
                    "Change headlines with pin_rsa_headline2, or take the pins off with unpin_rsa_headline2.", target_ad_id)

        ad_op = client.get_type("AdOperation")
        ad = ad_op.update
        ad.resource_name = ad_service.ad_path(customer_id, target_ad_id)
        ad.final_urls.append(req.final_url)

        for i, text in enumerate(req.headlines):
            h = client.get_type("AdTextAsset")
            h.text = text
            if i == 0:
                h.pinned_field = client.enums.ServedAssetFieldTypeEnum.HEADLINE_1
            ad.responsive_search_ad.headlines.append(h)

        for text in req.descriptions:
            d = client.get_type("AdTextAsset")
            d.text = text
            ad.responsive_search_ad.descriptions.append(d)

        if req.path1:
            ad.responsive_search_ad.path1 = req.path1
        if req.path2:
            ad.responsive_search_ad.path2 = req.path2

        ad_op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, ad._pb))
        ad_service.mutate_ads(customer_id=customer_id, operations=[ad_op])

        paused = []
        pause_ops = []
        for r in enabled_rows:
            rid = str(r.ad_group_ad.ad.id)
            if rid != target_ad_id:
                op = client.get_type("AdGroupAdOperation")
                ad_to_pause = op.update
                ad_to_pause.resource_name = r.ad_group_ad.resource_name
                ad_to_pause.status = client.enums.AdGroupAdStatusEnum.PAUSED
                op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, ad_to_pause._pb))
                pause_ops.append(op)
                paused.append(rid)
        if pause_ops:
            aga_service.mutate_ad_group_ads(customer_id=customer_id, operations=pause_ops)

        paused_note = f" Paused extra enabled ad(s): {', '.join(paused)}." if paused else ""
        return f"Successfully updated existing Golden RSA {target_ad_id} in-place in AdGroup {req.ad_group_id} (15/4 Matrix + DKI).{paused_note}"

    # No existing enabled RSA in the ad group -> create a new one
    create_operation = client.get_type("AdGroupAdOperation")
    ad_group_ad = create_operation.create
    ad_group_ad.ad_group = client.get_service("AdGroupService").ad_group_path(customer_id, req.ad_group_id)
    ad_group_ad.status = client.enums.AdGroupAdStatusEnum.ENABLED

    rsa_ad = ad_group_ad.ad
    rsa_ad.final_urls.append(req.final_url)

    for i, text in enumerate(req.headlines):
        h = client.get_type("AdTextAsset")
        h.text = text
        if i == 0:
            h.pinned_field = client.enums.ServedAssetFieldTypeEnum.HEADLINE_1
        rsa_ad.responsive_search_ad.headlines.append(h)

    for text in req.descriptions:
        d = client.get_type("AdTextAsset")
        d.text = text
        rsa_ad.responsive_search_ad.descriptions.append(d)

    if req.path1:
        rsa_ad.responsive_search_ad.path1 = req.path1
    if req.path2:
        rsa_ad.responsive_search_ad.path2 = req.path2

    response = aga_service.mutate_ad_group_ads(customer_id=customer_id, operations=[create_operation])
    new_ad_resource = response.results[-1].resource_name
    return f"Successfully created new Golden RSA {new_ad_resource} in AdGroup {req.ad_group_id} (15/4 Matrix + DKI)."


def _pin_of(asset) -> Optional[str]:
    """'HEADLINE_2', 'DESCRIPTION_1' ... or None for an unpinned text."""
    name = getattr(asset.pinned_field, "name", None) if asset.pinned_field else None
    return None if name in (None, "UNSPECIFIED", "UNKNOWN") else name


def _texts_and_pins(assets) -> List[Tuple[str, Optional[str]]]:
    return [(a.text, _pin_of(a)) for a in assets]


def _read_rsa(ga_service, customer_id: str, ad_group_id: str, ad_id: str) -> Optional[dict]:
    """Everything of one RSA that a headline update must keep; None when the group has no such ad."""
    query = f"""
        SELECT
            ad_group.id,
            ad_group_ad.ad.id,
            ad_group_ad.ad.final_urls,
            ad_group_ad.ad.responsive_search_ad.headlines,
            ad_group_ad.ad.responsive_search_ad.descriptions,
            ad_group_ad.ad.responsive_search_ad.path1,
            ad_group_ad.ad.responsive_search_ad.path2
        FROM ad_group_ad
        WHERE ad_group.id = {ad_group_id}
          AND ad_group_ad.ad.id = {ad_id}
          AND ad_group_ad.status != 'REMOVED'
          AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
    """
    rows = list(ga_service.search(customer_id=customer_id, query=query))
    if not rows:
        return None
    ad = rows[0].ad_group_ad.ad
    rsa = ad.responsive_search_ad
    return {
        "headlines": _texts_and_pins(rsa.headlines),
        "descriptions": _texts_and_pins(rsa.descriptions),
        "final_urls": list(ad.final_urls),
        "paths": (rsa.path1, rsa.path2),
    }


def _ad_refusal(code: str, message: str, ad_id: str) -> ServiceResult:
    """A refusal of the shield (not a bug): typed, so the health report does not count it as a crash."""
    return ServiceResult(
        success=False,
        error=ApiError(code=code, message=message, trigger=ad_id, field_path=["ad_id"]),
        telemetry=Telemetry(latency_ms=0.0))


def _forbidden_in_new_texts(texts: List[str], final_urls: List[str]) -> Optional[str]:
    """The URL rules and the site words of the policy, judged against the URL the live ad really has."""
    urls = [u.lower() for u in final_urls]
    banned = [word for rule in policy.url_rules() if any(rule.host_contains in u for u in urls) for word in rule.forbid_text]
    if any((urlparse(u).hostname or "") in policy.site_hosts() for u in urls):
        banned += list(policy.site_forbidden_terms())
    for text in texts:
        for word in banned:
            if word.lower() in text.lower():
                return f"'{word}' is not allowed in an ad that leads to {final_urls}: '{text}'"
    return None


def _swap_headlines(req, customer_id: str, new_pin: Optional[str], replaceable_pins: Tuple, wrong_pin_code: str,
                    new_label: str):
    """
    The shared mechanics of pin_rsa_headline2 and unpin_rsa_headline2: each swap puts new_headline, with new_pin, into the
    slot of remove_headline. Google replaces the headline list as a whole, so the ad is read first, every other headline is
    sent back with its text and pin, and the update mask names only the headlines: descriptions, URL and display paths are
    not sent at all. The ad is read again afterwards and compared with the plan.
    Safeguards: the removed text must exist word for word and carry one of replaceable_pins; no duplicate headline;
    the policy words are checked against the live ad's own URL.
    """
    client = get_ads_client()
    ga_service = client.get_service("GoogleAdsService")
    ad_service = client.get_service("AdService")

    before = _read_rsa(ga_service, customer_id, req.ad_group_id, req.ad_id)
    if before is None:
        return _ad_refusal("RSA_NOT_FOUND", f"RSA Ad {req.ad_id} not found in AdGroup {req.ad_group_id}.", req.ad_id)

    current = before["headlines"]
    wanted = list(current)
    replaced_slots = set()
    for swap in req.swaps:
        slot = next((i for i, (text, _) in enumerate(current) if text == swap.remove_headline), None)
        if slot is None:
            return _ad_refusal(
                "HEADLINE_NOT_FOUND",
                f"The ad has no headline '{swap.remove_headline}'. It has: {[text for text, _ in current]}", req.ad_id)
        pin = current[slot][1]
        if pin not in replaceable_pins:
            return _ad_refusal(
                wrong_pin_code,
                f"'{swap.remove_headline}' is pinned to {pin or 'no position'}; this tool does not touch it.", req.ad_id)
        wanted[slot] = (swap.new_headline, new_pin)
        replaced_slots.add(slot)

    seen = set()
    for text, _ in wanted:
        if text.casefold() in seen:
            return _ad_refusal("DUPLICATE_HEADLINE", f"The ad would carry the headline '{text}' twice.", req.ad_id)
        seen.add(text.casefold())

    forbidden = _forbidden_in_new_texts([s.new_headline for s in req.swaps], before["final_urls"])
    if forbidden:
        return _ad_refusal("FORBIDDEN_TEXT", forbidden, req.ad_id)

    plan = {
        "ad_group_id": req.ad_group_id,
        "ad_id": req.ad_id,
        "dry_run": req.dry_run,
        "final_urls": before["final_urls"],
        "replaced": [{"removed": s.remove_headline, new_label: s.new_headline} for s in req.swaps],
        "headline_2_rotation": [text for text, pin in wanted if pin == "HEADLINE_2"],
        "other_headline_2_pins": [text for i, (text, pin) in enumerate(wanted)
                                  if pin == "HEADLINE_2" and i not in replaced_slots],
        "headlines_total": len(wanted),
    }
    if wanted == current:
        plan["result"] = "NOTHING_TO_CHANGE"
        return plan
    if req.dry_run:
        plan["result"] = "DRY_RUN: nothing written"
        return plan

    ad_op = client.get_type("AdOperation")
    ad = ad_op.update
    ad.resource_name = ad_service.ad_path(customer_id, req.ad_id)
    for text, pin in wanted:
        asset = client.get_type("AdTextAsset")
        asset.text = text
        if pin:
            asset.pinned_field = getattr(client.enums.ServedAssetFieldTypeEnum, pin)
        ad.responsive_search_ad.headlines.append(asset)
    ad_op.update_mask.paths.append("responsive_search_ad.headlines")
    ad_service.mutate_ads(customer_id=customer_id, operations=[ad_op])

    after = _read_rsa(ga_service, customer_id, req.ad_group_id, req.ad_id)
    if after is None or sorted(after["headlines"], key=str) != sorted(wanted, key=str):
        return _ad_refusal(
            "NOT_APPLIED",
            f"Google accepted the update but the headlines read back differ from the plan: {after and after['headlines']}",
            req.ad_id)
    changed = [key for key in ("descriptions", "final_urls", "paths") if after[key] != before[key]]
    if changed:
        return _ad_refusal("UNEXPECTED_CHANGE", f"Besides the headlines these changed: {changed}. Check the ad.", req.ad_id)
    plan["result"] = "APPLIED and read back; Google reviews an edited ad again"
    return plan


@handle_google_ads_errors
def pin_rsa_headline2(req: PinRsaHeadline2Request, customer_id: str = CUSTOMER_ID) -> dict:
    """
    Replaces 1 or 2 headlines of one existing RSA and pins the new texts to HEADLINE_2 (see _swap_headlines).
    A headline pinned to position 1 or 3 is never touched.
    """
    return _swap_headlines(req, customer_id, new_pin="HEADLINE_2", replaceable_pins=(None, "HEADLINE_2"),
                           wrong_pin_code="HEADLINE_PINNED_ELSEWHERE", new_label="pinned_to_headline_2")


@handle_google_ads_errors
def unpin_rsa_headline2(req: UnpinRsaHeadline2Request, customer_id: str = CUSTOMER_ID) -> dict:
    """
    The way back from pin_rsa_headline2: replaces 1 or 2 headlines pinned to HEADLINE_2 with the given texts, unpinned,
    in the same slots (see _swap_headlines). Only a headline that is pinned to HEADLINE_2 is touched.
    """
    return _swap_headlines(req, customer_id, new_pin=None, replaceable_pins=("HEADLINE_2",),
                           wrong_pin_code="HEADLINE_NOT_PINNED_TO_2", new_label="restored_unpinned")


@handle_google_ads_errors
def update_ad_status(req: AdStatusUpdateRequest, customer_id: str = CUSTOMER_ID) -> str:
    """
    Pauses or enables a specific Responsive Search Ad (RSA) in an ad group.
    Safeguard: Refuses to pause the last ENABLED RSA in an ad group so the ad group is never left with zero active ads.
    """
    client = get_ads_client()
    ga_service = client.get_service("GoogleAdsService")
    aga_service = client.get_service("AdGroupAdService")

    query = f"""
        SELECT
            ad_group.name,
            ad_group_ad.resource_name,
            ad_group_ad.ad.id,
            ad_group_ad.status,
            ad_group_ad.ad.type
        FROM ad_group_ad
        WHERE ad_group.id = {req.ad_group_id}
          AND ad_group_ad.status != 'REMOVED'
          AND ad_group_ad.ad.type = 'RESPONSIVE_SEARCH_AD'
    """
    rows = list(ga_service.search(customer_id=customer_id, query=query))
    target_row = None
    enabled_count = 0
    for row in rows:
        if row.ad_group_ad.status.name == "ENABLED":
            enabled_count += 1
        if str(row.ad_group_ad.ad.id) == req.ad_id:
            target_row = row

    if not target_row:
        raise ValueError(f"RSA Ad {req.ad_id} not found in AdGroup {req.ad_group_id}.")

    ag_name = target_row.ad_group.name
    old_status = target_row.ad_group_ad.status.name
    new_status = "ENABLED" if req.enabled else "PAUSED"
    if old_status == new_status:
        return f"RSA {req.ad_id} in '{ag_name}' is already {new_status}; nothing changed."

    if not req.enabled and old_status == "ENABLED" and enabled_count <= 1:
        raise ValueError(
            f"SAFEGUARD: Cannot pause RSA {req.ad_id} because it is the only ENABLED RSA in AdGroup '{ag_name}' ({req.ad_group_id}). Deploy a replacement RSA first."
        )

    op = client.get_type("AdGroupAdOperation")
    ad_to_update = op.update
    ad_to_update.resource_name = aga_service.ad_group_ad_path(customer_id, req.ad_group_id, req.ad_id)
    ad_to_update.status = client.enums.AdGroupAdStatusEnum.ENABLED if req.enabled else client.enums.AdGroupAdStatusEnum.PAUSED
    op.update_mask.CopyFrom(protobuf_helpers.field_mask(None, ad_to_update._pb))

    aga_service.mutate_ad_group_ads(customer_id=customer_id, operations=[op])
    return f"RSA {req.ad_id} in '{ag_name}' ({req.ad_group_id}): {old_status} -> {new_status}."
