"""Read public YC company job pages for a curated funded-startup watchlist."""
import json
import re
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser
from urllib.request import Request, urlopen


def find_postings(value):
    if isinstance(value, dict):
        if isinstance(value.get("jobPostings"), list):
            return value["jobPostings"]
        for child in value.values():
            found = find_postings(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_postings(child)
            if found is not None:
                return found
    return None


class CompanyPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.postings = None

    def handle_starttag(self, tag, attrs):
        for _, value in attrs:
            if value and "jobPostings" in value and self.postings is None:
                try:
                    self.postings = find_postings(json.loads(value))
                except (ValueError, RecursionError):
                    pass


def parse_company_page(html):
    parser = CompanyPage()
    parser.feed(html)
    if parser.postings is None:
        raise ValueError("YC company job data unavailable")
    return parser.postings


def find_directory(value):
    if isinstance(value, dict):
        companies = value.get("companies")
        if isinstance(companies, list) and (not companies or
                isinstance(companies[0], dict) and "slug" in companies[0]):
            return companies
        for child in value.values():
            found = find_directory(child)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = find_directory(child)
            if found is not None:
                return found
    return None


class DirectoryPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.companies = None

    def handle_starttag(self, tag, attrs):
        for _, value in attrs:
            if value and "companies" in value and self.companies is None:
                try:
                    self.companies = find_directory(json.loads(value))
                except (ValueError, RecursionError):
                    pass


def directory_page(url):
    req = Request(url, headers={"User-Agent": "PayrollRadar/1.0"})
    with urlopen(req, timeout=25) as response:
        page = response.read().decode("utf-8")
    parser = DirectoryPage()
    parser.feed(page)
    if parser.companies is None:
        raise ValueError("YC directory data unavailable")
    return parser.companies


def discover_startups(pages=6, limit=20, exclude=()):
    """Find active YC companies based in NCR, rotating equally ranked targets."""
    found, errors = {}, []
    for page in range(1, min(pages, 20) + 1):
        url = f"https://www.ycombinator.com/companies/location/india?page={page}"
        try:
            companies = directory_page(url)
        except Exception as exc:
            errors.append(f"YC directory page {page}: {type(exc).__name__}")
            continue
        if not companies:
            break
        for c in companies:
            slug = c.get("slug", "")
            location = c.get("location") or ""
            if (not slug or slug in exclude or not c.get("batch_name")
                    or c.get("ycdc_status") != "Active"
                    or not re.search(r"\b(gurugram|gurgaon|noida|delhi)\b", location, re.I)):
                continue
            found[slug] = {
                "name": c["name"], "slug": slug, "city": location,
                "focus": c.get("one_liner") or "YC-backed startup",
                "proof": f"https://www.ycombinator.com/companies/{slug}",
            }
    day = datetime.now(timezone(timedelta(hours=5, minutes=30))).date().toordinal()
    ranked = sorted(found.values(), key=lambda c: (
        not bool(re.search(r"payroll|human resources|benefits|workforce|finance|accounting|fintech",
                           c["focus"], re.I)), c["slug"]))
    priority = [c for c in ranked if re.search(r"payroll|human resources|benefits|workforce|finance|accounting|fintech",
                                               c["focus"], re.I)]
    others = [c for c in ranked if c not in priority]
    def rotate(items):
        if not items:
            return []
        start = (day * max(limit, 1)) % len(items)
        return items[start:] + items[:start]
    # Reserve some places for other industries that may have in-house payroll needs.
    chosen = rotate(priority)[:max(1, limit * 3 // 4)]
    chosen += rotate(others)[:max(0, limit - len(chosen))]
    chosen += [c for c in rotate(priority) if c not in chosen][:max(0, limit - len(chosen))]
    return chosen, errors


def company_jobs(company):
    slug = company["slug"]
    url = f"https://www.ycombinator.com/companies/{slug}/jobs"
    req = Request(url, headers={"User-Agent": "PayrollRadar/1.0"})
    with urlopen(req, timeout=25) as response:
        page = response.read().decode("utf-8")
    for posting in parse_company_page(page):
        path = posting.get("url", "")
        if not path.startswith(f"/companies/{slug}/jobs/"):
            continue
        yield {
            "title": posting.get("title", ""),
            "location": posting.get("location", ""),
            "url": "https://www.ycombinator.com" + path,
            "description": posting.get("description") or "",
            "company": company["name"],
            "source": "Y Combinator",
            "posted_at": posting.get("publishedAt") or posting.get("createdAt"),
        }
