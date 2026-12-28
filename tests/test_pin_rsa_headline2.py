"""
pin_rsa_headline2: swap 1-2 headlines of a live RSA and pin them to HEADLINE_2 without touching anything else; and the
guard of deploy_golden_rsa that keeps such pins from disappearing on a later full rewrite.

The Google Ads services are mocked, the operation and asset types are the real ones, so the update mask and the payload
are the ones Google gets. The audit trail goes to a temporary file.

Run:
  <venv>/python.exe -m unittest discover -s google-ads/tests -p "test_pin_rsa_headline2.py" -v
"""
import importlib
import os
import pkgutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
sys.path.insert(0, str(PKG / "tests"))
import policy_env  # noqa: F401  (pins the fictional test policy before anything reads it)

import google.ads.googleads as googleads
from core import policy
from shield import cloud_sink, error_shield
from shield.error_shield import MUTATION_FUNCTIONS
from shield.models_ad import DeployGoldenRSARequest, PinRsaHeadline2Request, UnpinRsaHeadline2Request
from tools.eval_tools import LEVER_GROUPS
from tools.history_tools import _is_dry_run
from tools.rsa_tools import deploy_golden_rsa, pin_rsa_headline2, unpin_rsa_headline2

VERSION = sorted(m.name for m in pkgutil.iter_modules(googleads.__path__) if m.name.startswith("v"))[-1]
ROOT = f"google.ads.googleads.{VERSION}"
AdOperation = importlib.import_module(f"{ROOT}.services.types.ad_service").AdOperation
AdTextAsset = importlib.import_module(f"{ROOT}.common.types.ad_asset").AdTextAsset
Served = importlib.import_module(f"{ROOT}.enums.types.served_asset_field_type").ServedAssetFieldTypeEnum.ServedAssetFieldType

DKI = "{KeyWord:Sample Produkt}"
URL = "https://example.org/page"
HEADLINES = [(DKI, "HEADLINE_1")] + [(f"Headline number {i:02d}", None) for i in range(2, 16)]
DESCRIPTIONS = [(f"Description text {i}", None) for i in range(1, 5)]
SWAPS = [{"remove_headline": "Headline number 14", "new_headline": "Sample from 10 EUR"},
         {"remove_headline": "Headline number 15", "new_headline": "Wall sample from 10 EUR"}]


def _asset(text, pin):
    asset = AdTextAsset(text=text)
    if pin:
        asset.pinned_field = getattr(Served, pin)
    return asset


class FakeAds:
    """One RSA; mutate_ads applies the sent headlines unless apply is False."""

    def __init__(self, headlines=None, descriptions=None, url=URL, apply=True, exists=True):
        self.headlines = list(headlines or HEADLINES)
        self.descriptions = list(descriptions or DESCRIPTIONS)
        self.url, self.apply, self.exists = url, apply, exists
        self.ad_service = mock.MagicMock()
        self.ad_service.ad_path.side_effect = lambda cid, aid: f"customers/{cid}/ads/{aid}"
        self.ad_service.mutate_ads.side_effect = self._mutate
        self.aga_service = mock.MagicMock()
        self.ga_service = mock.MagicMock()
        self.ga_service.search.side_effect = self._search
        self.client = mock.MagicMock()
        self.client.get_type.side_effect = lambda name: {"AdOperation": AdOperation, "AdTextAsset": AdTextAsset}[name]()
        self.client.enums = SimpleNamespace(ServedAssetFieldTypeEnum=Served)
        services = {"AdService": self.ad_service, "AdGroupAdService": self.aga_service, "GoogleAdsService": self.ga_service}
        self.client.get_service.side_effect = services.__getitem__

    def _mutate(self, customer_id, operations):
        if self.apply:
            sent = operations[0].update.responsive_search_ad.headlines
            self.headlines = [(a.text, Served(a.pinned_field).name if a.pinned_field else None) for a in sent]
        return mock.MagicMock()

    def _search(self, customer_id, query):
        if "WHERE ad_group.id" in query and "ad_group.id," not in query.split("FROM")[0] and "path1" in query:
            raise AssertionError("live API would refuse: ad_group.id must be in SELECT")
        if not self.exists:
            return []
        if "ad_group_ad.resource_name, ad_group_ad.ad.id, ad_group_ad.status" in query:  # deploy_golden_rsa lookup
            ad = SimpleNamespace(id=77)
            return [SimpleNamespace(ad_group_ad=SimpleNamespace(ad=ad, status=SimpleNamespace(name="ENABLED"),
                                                                resource_name="customers/1/adGroupAds/5~77"))]
        rsa = SimpleNamespace(headlines=[_asset(*h) for h in self.headlines],
                              descriptions=[_asset(*d) for d in self.descriptions], path1="Shop", path2="Sale")
        return [SimpleNamespace(ad_group_ad=SimpleNamespace(
            ad=SimpleNamespace(id=77, final_urls=[self.url], responsive_search_ad=rsa)))]


class _Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (mock.patch.object(error_shield, "AUDIT_FILE", Path(tmp.name) / "audit.jsonl"),
                        mock.patch.dict(cloud_sink._state, {"started": True, "logger": None, "tracer": None}),
                        mock.patch.dict(os.environ, {"MCP_PREFLIGHT_REQUIRED": "0"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, function, fake, req):
        with mock.patch("tools.rsa_tools.get_ads_client", return_value=fake.client):
            return function(req, customer_id="1")


class PinHeadline2Tests(_Isolated):
    def pin(self, fake, swaps=None, dry_run=False):
        req = PinRsaHeadline2Request(ad_group_id="5", ad_id="77", swaps=swaps or SWAPS, dry_run=dry_run)
        return self.call(pin_rsa_headline2, fake, req)

    def test_dry_run_is_the_default_and_writes_nothing(self):
        fake = FakeAds()
        result = self.call(pin_rsa_headline2, fake, PinRsaHeadline2Request(ad_group_id="5", ad_id="77", swaps=SWAPS))
        self.assertTrue(result.success)
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(result.data["headline_2_rotation"], ["Sample from 10 EUR", "Wall sample from 10 EUR"])
        fake.ad_service.mutate_ads.assert_not_called()

    def test_only_the_headlines_are_in_the_mask_and_every_other_one_is_kept(self):
        fake = FakeAds()
        result = self.pin(fake)
        self.assertTrue(result.success, result.error)
        operation = fake.ad_service.mutate_ads.call_args.kwargs["operations"][0]
        self.assertEqual(list(operation.update_mask.paths), ["responsive_search_ad.headlines"])
        self.assertEqual(len(operation.update.responsive_search_ad.descriptions), 0)
        self.assertEqual(list(operation.update.final_urls), [])
        self.assertEqual(fake.headlines[:13], HEADLINES[:13])
        self.assertEqual(fake.headlines[13:], [("Sample from 10 EUR", "HEADLINE_2"),
                                               ("Wall sample from 10 EUR", "HEADLINE_2")])

    def test_a_price_pinned_before_can_be_replaced(self):
        headlines = HEADLINES[:14] + [("Sample from 10 EUR", "HEADLINE_2")]
        fake = FakeAds(headlines=headlines)
        result = self.pin(fake, swaps=[{"remove_headline": "Sample from 10 EUR", "new_headline": "Sample from 12 EUR"}])
        self.assertTrue(result.success, result.error)
        self.assertEqual(fake.headlines[14], ("Sample from 12 EUR", "HEADLINE_2"))

    def test_a_pin_it_was_not_asked_about_is_reported(self):
        headlines = HEADLINES[:12] + [("Old second headline", "HEADLINE_2")] + HEADLINES[13:]
        result = self.pin(FakeAds(headlines=headlines), swaps=SWAPS, dry_run=True)
        self.assertEqual(result.data["other_headline_2_pins"], ["Old second headline"])

    def assert_refused(self, result, fake, code):
        self.assertFalse(result.success)
        self.assertEqual(result.error.code, code)
        fake.ad_service.mutate_ads.assert_not_called()

    def test_a_text_the_ad_does_not_have_is_refused(self):
        fake = FakeAds()
        self.assert_refused(self.pin(fake, swaps=[{"remove_headline": "headline number 14", "new_headline": "X"}]),
                            fake, "HEADLINE_NOT_FOUND")

    def test_headline_1_is_never_touched(self):
        fake = FakeAds()
        self.assert_refused(self.pin(fake, swaps=[{"remove_headline": DKI, "new_headline": "X"}]),
                            fake, "HEADLINE_PINNED_ELSEWHERE")

    def test_a_duplicate_headline_is_refused(self):
        fake = FakeAds()
        self.assert_refused(
            self.pin(fake, swaps=[{"remove_headline": "Headline number 14", "new_headline": "HEADLINE NUMBER 02"}]),
            fake, "DUPLICATE_HEADLINE")

    def test_an_unknown_ad_is_a_typed_refusal(self):
        fake = FakeAds(exists=False)
        self.assert_refused(self.pin(fake), fake, "RSA_NOT_FOUND")

    def test_policy_words_are_judged_against_the_url_of_the_live_ad(self):
        fake = FakeAds(url="https://shop.example.com/page")
        with policy.override({"site": {"allowed_hosts": ["shop.example.com"], "forbidden_terms": ["coupon"]}}):
            result = self.pin(fake, swaps=[{"remove_headline": "Headline number 14", "new_headline": "Coupon inside"}])
        self.assert_refused(result, fake, "FORBIDDEN_TEXT")

    def test_a_change_google_did_not_apply_is_a_failure(self):
        result = self.pin(FakeAds(apply=False))
        self.assertEqual(result.error.code, "NOT_APPLIED")


class UnpinHeadline2Tests(_Isolated):
    BACK = [{"remove_headline": s["new_headline"], "new_headline": s["remove_headline"]} for s in SWAPS]

    def pinned(self):
        fake = FakeAds()
        self.call(pin_rsa_headline2, fake, PinRsaHeadline2Request(ad_group_id="5", ad_id="77", swaps=SWAPS, dry_run=False))
        fake.ad_service.mutate_ads.reset_mock()
        return fake

    def unpin(self, fake, swaps=None, dry_run=False):
        req = UnpinRsaHeadline2Request(ad_group_id="5", ad_id="77", swaps=swaps or self.BACK, dry_run=dry_run)
        return self.call(unpin_rsa_headline2, fake, req)

    def test_pin_then_unpin_restores_the_ad_exactly_slot_for_slot(self):
        fake = self.pinned()
        result = self.unpin(fake)
        self.assertTrue(result.success, result.error)
        self.assertEqual(fake.headlines, HEADLINES)
        self.assertEqual(result.data["headline_2_rotation"], [])
        operation = fake.ad_service.mutate_ads.call_args.kwargs["operations"][0]
        self.assertEqual(list(operation.update_mask.paths), ["responsive_search_ad.headlines"])
        self.assertEqual(len(operation.update.responsive_search_ad.descriptions), 0)

    def test_dry_run_is_the_default_and_writes_nothing(self):
        fake = self.pinned()
        result = self.call(unpin_rsa_headline2, fake, UnpinRsaHeadline2Request(ad_group_id="5", ad_id="77", swaps=self.BACK))
        self.assertTrue(result.data["dry_run"])
        self.assertEqual(result.data["replaced"][0]["restored_unpinned"], "Headline number 14")
        fake.ad_service.mutate_ads.assert_not_called()

    def test_equal_texts_only_take_the_pin_off(self):
        fake = self.pinned()
        result = self.unpin(fake, swaps=[{"remove_headline": "Sample from 10 EUR", "new_headline": "Sample from 10 EUR"}])
        self.assertTrue(result.success, result.error)
        self.assertEqual(fake.headlines[13], ("Sample from 10 EUR", None))
        self.assertEqual(result.data["headline_2_rotation"], ["Wall sample from 10 EUR"])

    def test_a_headline_that_is_not_pinned_to_position_2_is_refused(self):
        for text in ("Headline number 02", DKI):
            with self.subTest(text=text):
                fake = self.pinned()
                result = self.unpin(fake, swaps=[{"remove_headline": text, "new_headline": "Something else"}])
                self.assertEqual(result.error.code, "HEADLINE_NOT_PINNED_TO_2")
                fake.ad_service.mutate_ads.assert_not_called()

    def test_after_a_full_rollback_the_ad_can_be_rewritten_again(self):
        fake = self.pinned()
        self.unpin(fake)
        req = DeployGoldenRSARequest(ad_group_id="5", final_url=URL, headlines=[t for t, _ in HEADLINES],
                                     descriptions=[t for t, _ in DESCRIPTIONS], pinned_h1_dki=DKI)
        self.assertTrue(self.call(deploy_golden_rsa, fake, req).success)

    def test_the_tool_is_registered_as_an_ads_mutation(self):
        self.assertIn("unpin_rsa_headline2", MUTATION_FUNCTIONS)
        self.assertIn("unpin_rsa_headline2", LEVER_GROUPS["ads"])
        source = (PKG / "server.py").read_text(encoding="utf-8")
        self.assertIn("def unpin_rsa_headline2(ad_group_id: str, ad_id: str, swaps: List[dict], dry_run: bool = True)", source)


class DeployGuardTests(_Isolated):
    def rewrite(self, fake):
        req = DeployGoldenRSARequest(ad_group_id="5", final_url=URL, headlines=[t for t, _ in HEADLINES],
                                     descriptions=[t for t, _ in DESCRIPTIONS], pinned_h1_dki=DKI)
        return self.call(deploy_golden_rsa, fake, req)

    def test_an_ad_with_a_headline_2_pin_is_not_rewritten(self):
        fake = FakeAds(headlines=HEADLINES[:14] + [("Sample from 10 EUR", "HEADLINE_2")])
        result = self.rewrite(fake)
        self.assertFalse(result.success)
        self.assertEqual(result.error.code, "EXTRA_PINS_WOULD_BE_LOST")
        fake.ad_service.mutate_ads.assert_not_called()
        fake.aga_service.mutate_ad_group_ads.assert_not_called()

    def test_a_pinned_description_is_protected_too(self):
        fake = FakeAds(descriptions=[("Description text 1", "DESCRIPTION_1")] + DESCRIPTIONS[1:])
        self.assertEqual(self.rewrite(fake).error.code, "EXTRA_PINS_WOULD_BE_LOST")

    def test_an_ad_with_only_the_dki_pin_is_rewritten_as_before(self):
        fake = FakeAds()
        result = self.rewrite(fake)
        self.assertTrue(result.success, result.error)
        fake.ad_service.mutate_ads.assert_called_once()


class ContractTests(unittest.TestCase):
    def request(self, **changes):
        return PinRsaHeadline2Request(**{"ad_group_id": "5", "ad_id": "77", "swaps": SWAPS, **changes})

    def test_bad_input_is_rejected_before_google(self):
        swap = SWAPS[0]
        for bad in ({"swaps": []}, {"swaps": SWAPS + [{"remove_headline": "a", "new_headline": "b"}]},
                    {"swaps": [{**swap, "new_headline": "x" * 31}]},
                    {"swaps": [{**swap, "new_headline": "{KeyWord:Produkt}"}]},
                    {"swaps": [{**swap, "new_headline": " padded "}]},
                    {"swaps": [swap, {**SWAPS[1], "new_headline": swap["new_headline"]}]},
                    {"ad_id": "1 OR 1=1"}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                self.request(**bad)

    def test_the_tool_is_registered_as_an_ads_mutation_and_a_dry_run_is_recognised(self):
        self.assertIn("pin_rsa_headline2", MUTATION_FUNCTIONS)
        self.assertIn("pin_rsa_headline2", LEVER_GROUPS["ads"])
        source = (PKG / "server.py").read_text(encoding="utf-8")
        self.assertIn("def pin_rsa_headline2(ad_group_id: str, ad_id: str, swaps: List[dict], dry_run: bool = True)", source)
        self.assertTrue(_is_dry_run({"args": {"args": [self.request().model_dump()], "kwargs": {}}}))


if __name__ == "__main__":
    unittest.main()
