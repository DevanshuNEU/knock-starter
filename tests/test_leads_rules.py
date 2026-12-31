"""Verdicts for founder posts (#341, #9 founder posts ruling 2026-11-30)."""
import unittest

from outreach.leads.rules import clip_warning, dmtf_verdict, load_leads_config

ENG = ("engineering",)


class DmtfVerdictTest(unittest.TestCase):
    def test_ml_infra_is_other(self):
        self.assertEqual(dmtf_verdict("Post-training / ML Infra Engineer at Latent", ENG, "ml", "Bay Area"),
                         ("other", "Not one of your roles (ml)."))

    def test_founding_in_new_york_fits(self):
        self.assertEqual(dmtf_verdict("Founding Engineer at Stealth Startup (ex-Ramp founders)", ENG, "founding",
                                      "New York"), ("fit", "Software role."))

    def test_category_carries_a_plain_title(self):
        self.assertEqual(dmtf_verdict("Engineers at Weave", ENG, "engineering", "San Francisco, CA"),
                         ("fit", "Engineering role."))

    def test_designer_and_marketer_titles_are_other(self):
        self.assertEqual(dmtf_verdict("Founding Product Designer at Stealth", ("engineering", "design"), "founding",
                                      "San Francisco, CA"), ("other", "Not one of your roles (designer)."))
        self.assertEqual(dmtf_verdict("Engineer / Marketer at Kedon", ("engineering", "growth"), "ml", "Austin, TX"),
                         ("other", "Not one of your roles (marketer)."))

    def test_not_engineering_is_other(self):
        self.assertEqual(dmtf_verdict("Marketing Lead at Metriqual", ("growth",), None, "India · Remote"),
                         ("other", "Not an engineering role."))

    def test_outside_the_us_is_other(self):
        self.assertEqual(dmtf_verdict("Founding Engineer at Kedon", ENG, "founding", "Kolkata, India"),
                         ("other", "Outside the US: Kolkata, India."))

    def test_extra_places_and_currency_are_outside_the_us(self):
        self.assertEqual(dmtf_verdict("Frontend Engineer at Circo", ENG, "frontend", "Admiralty Road, Lekki · Remote"),
                         ("other", "Outside the US: Admiralty Road, Lekki · Remote."))
        self.assertEqual(dmtf_verdict("Frontend Engineer at Circo", ENG, "frontend", "Remote",
                                      salary="₦800,000–₦1,000,000 per month"),
                         ("other", "Pay is not in dollars: ₦800,000–₦1,000,000 per month."))

    def test_unknown_place_is_kept(self):
        self.assertEqual(dmtf_verdict("Founding Engineer at Acme", ENG, "founding", None)[0], "fit")
        self.assertEqual(dmtf_verdict("Founding Engineer at Acme", ENG, "founding", "Remote")[0], "fit")


class ClipWarningTest(unittest.TestCase):
    def test_a_software_role_needs_no_warning(self):
        self.assertEqual(clip_warning("We're hiring! Remote frontend role for someone who ships fast with AI."), "")

    def test_no_role_named(self):
        self.assertEqual(clip_warning("We're hiring at Novra, who should we be working with? Drop your portfolio."),
                         "No software role named in the post.")


class ConfigTest(unittest.TestCase):
    def test_searches_are_x_search_links(self):
        cfg = load_leads_config()
        self.assertEqual(len(cfg.searches), 6)
        for label, url in cfg.searches:
            self.assertTrue(label)
            self.assertTrue(url.startswith("https://x.com/search?q="), url)
            self.assertTrue(url.endswith("&f=live"), url)


if __name__ == "__main__":
    unittest.main()
