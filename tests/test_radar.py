import unittest
from datetime import date
import xml.etree.ElementTree as ET
from unittest.mock import patch
from radar import score, render, canonical_url, rss_jobs, posting_date, in_lookback
from startup_watch import parse_company_page, discover_startups


class RadarTests(unittest.TestCase):
    def test_yc_company_page(self):
        page = '<div data-page="{&quot;props&quot;:{&quot;jobPostings&quot;:[{&quot;title&quot;:&quot;Payroll Analyst&quot;}]}}"></div>'
        self.assertEqual(parse_company_page(page)[0]["title"], "Payroll Analyst")

    def test_yc_discovery_filters_location_and_status(self):
        companies = [
            {"slug": "one", "name": "One", "location": "Noida, India", "batch_name": "w2024",
             "ycdc_status": "Active", "one_liner": "Payroll software"},
            {"slug": "two", "name": "Two", "location": "Mumbai, India", "batch_name": "w2024",
             "ycdc_status": "Active"},
            {"slug": "three", "name": "Three", "location": "Delhi, India", "batch_name": "w2024",
             "ycdc_status": "Acquired"},
        ]
        with patch("startup_watch.directory_page", return_value=companies):
            found, errors = discover_startups(pages=1, limit=10)
        self.assertEqual([c["slug"] for c in found], ["one"])
        self.assertEqual(errors, [])

    def test_lookback(self):
        today = date(2026, 12, 25)
        self.assertTrue(in_lookback({"posted_at": "Posted 12 Days Ago"}, 14, today))
        self.assertFalse(in_lookback({"posted_at": "Posted 30+ Days Ago"}, 14, today))
        self.assertFalse(in_lookback({"posted_at": "2026-12-10"}, 14, today))
        self.assertTrue(in_lookback({"posted_at": "2026-12-11"}, 14, today))
        self.assertIsNone(posting_date("unknown", today))
        self.assertTrue(in_lookback({}, 14, today))

    def test_requires_ncr_and_payroll(self):
        self.assertEqual(score({"title": "Payroll Manager", "location": "Mumbai"}), 0)
        self.assertEqual(score({"title": "QA Engineer - Payroll", "location": "Noida"}), 0)
        self.assertGreater(score({"title": "Payroll Analyst", "location": "Noida"}), 0)
        self.assertEqual(score({"title": "Finance Analyst", "location": "Noida"}), 0)

    def test_specialization_increases_score(self):
        base = {"title": "Payroll Lead", "location": "Gurugram"}
        self.assertGreater(score({**base, "description": "Australian payroll accounting Ramco"}), score(base))

    def test_remote_eligibility(self):
        for location in ("Remote India", "Worldwide Remote", "Work from anywhere", "Noida onsite"):
            self.assertGreater(score({"title": "Payroll Specialist", "location": location}), 0, location)
        for location in ("Remote US only", "Remote in Canada", "Remote", "Mumbai onsite",
                         "Worldwide remote excluding India"):
            self.assertEqual(score({"title": "Payroll Specialist", "location": location}), 0, location)

    def test_each_ncr_city(self):
        for city in ("Noida", "Gurgaon", "Gurugram", "Delhi", "New Delhi"):
            self.assertGreater(score({"title": "Payroll Analyst", "location": city}), 0, city)

    def test_url_preserves_job_id(self):
        self.assertEqual(canonical_url("https://example.com/viewjob?jk=123&utm_source=x"),
                         "https://example.com/viewjob?jk=123")

    def test_himalayas_location_restrictions(self):
        item = ET.fromstring("""<item xmlns:h="urn:himalayas">
          <title>Payroll Analyst</title><link>https://himalayas.app/jobs/example</link>
          <description>Payroll work</description><h:companyName>Example</h:companyName>
          <h:locationRestriction>India</h:locationRestriction>
        </item>""")
        with patch("radar.rss_items", return_value=[item]):
            job = next(rss_jobs({"source": "Himalayas", "url": "https://example.com/rss"}))
        self.assertEqual(job["company"], "Example")
        self.assertGreater(score(job), 0)

    def test_render_escapes_content(self):
        job = {"title": "<Payroll Manager>", "company": "A&B", "location": "Noida",
               "score": 50, "url": "https://example.com/jobs/1"}
        body, _ = render([job], [], [], 1)
        self.assertIn("&lt;Payroll Manager&gt;", body)
        self.assertIn("A&amp;B", body)


if __name__ == "__main__":
    unittest.main()
