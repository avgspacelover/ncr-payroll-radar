import argparse
import html
import json
import os
import re
import smtplib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone, timedelta
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path
from startup_watch import company_jobs, discover_startups

ROOT = Path(__file__).resolve().parent
NCR = re.compile(r"\b(gurgaon|gurugram|noida|delhi|faridabad|ghaziabad|ncr)\b", re.I)
PAY = re.compile(r"payroll|pay roll", re.I)
ADJACENT = re.compile(r"people operations|people ops|p&c operations|hr operations|human resources operations|"
                      r"compensation (?:and|&) benefits|total rewards|finance operations|payday", re.I)
LEVEL = re.compile(r"manager|lead|head|director|principal|senior manager|vice president|vp\b", re.I)
REMOTE = re.compile(r"\b(remote|work from home|work from anywhere|distributed)\b", re.I)
INDIA = re.compile(r"\b(india|indian)\b", re.I)
WORLD = re.compile(r"\b(worldwide|anywhere|work from anywhere|global remote|remote global)\b", re.I)
RESTRICTED = re.compile(r"\b(us only|usa only|united states only|uk only|canada only|europe only|"
                        r"remote in (?:the )?(?:us|usa|uk|canada|europe)|us.remote|uk.remote|"
                        r"(?:except|excluding|outside) india|india excluded)\b", re.I)
JOB_URL = re.compile(r"/(jobs?|careers|positions|jobposting)/.+|/job-listings-|/job/|/viewjob", re.I)
SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"
SOURCE_LINKS = {
    "Himalayas": "https://himalayas.app",
    "We Work Remotely": "https://weworkremotely.com",
    "Startup Jobs": "https://startup.jobs",
}
IST = timezone(timedelta(hours=5, minutes=30))


def posting_date(value, today=None):
    """Parse a source's publication date or Workday's relative posting label."""
    today = today or datetime.now(IST).date()
    if not value:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / 1000 if value > 10**11 else value, IST).date()
        except (ValueError, OverflowError, OSError):
            return None
    text = str(value).strip()
    if re.search(r"\btoday\b", text, re.I):
        return today
    if re.search(r"\byesterday\b", text, re.I):
        return today - timedelta(days=1)
    relative = re.search(r"(\d+)\+?\s+(days?|weeks?|months?)\s+ago", text, re.I)
    if relative:
        unit = relative.group(2).lower()
        factor = 7 if unit.startswith("week") else 30 if unit.startswith("month") else 1
        return today - timedelta(days=int(relative.group(1)) * factor)
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(text)
        return parsed.astimezone(IST).date() if parsed.tzinfo else parsed.date()
    except (ValueError, TypeError, OverflowError):
        return None


def in_lookback(job, days=14, today=None):
    today = today or datetime.now(IST).date()
    posted = posting_date(job.get("posted_at"), today)
    return posted is None or today - timedelta(days=days) <= posted <= today


def plain(value):
    return html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))


def canonical_url(url):
    parsed = urllib.parse.urlsplit(url)
    params = [(k, v) for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
              if not k.lower().startswith("utm_") and k.lower() not in {"trk", "trackingid", "refid"}]
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                    urllib.parse.urlencode(params), ""))


def fetch(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "NCRPayrollRadar/1.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=25) as response:
        return json.load(response)


def board_jobs(board):
    token = urllib.parse.quote(board.get("token", ""), safe="")
    provider = board["provider"]
    if provider == "workday":
        yield from workday_jobs(board)
    elif provider == "greenhouse":
        data = fetch(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true")
        for j in data["jobs"]:
            description = plain(j.get("content"))
            location = j.get("location", {}).get("name", "")
            if re.search(r"\b(?:this (?:role|position) is (?:fully )?remote|remote (?:role|position)|fully remote role)\b", description, re.I):
                location += " · Remote"
            yield dict(title=j["title"], location=location,
                       url=j["absolute_url"], description=description, company=board["company"],
                       posted_at=j.get("first_published") or j.get("created_at"))
    elif provider == "lever":
        data = fetch(f"https://api.lever.co/v0/postings/{token}?mode=json")
        for j in data:
            location = j.get("categories", {}).get("location", "")
            if j.get("workplaceType") == "remote":
                location += " · Remote"
            yield dict(title=j["text"], location=location,
                       url=j["hostedUrl"], description=plain(j.get("descriptionPlain") or j.get("description")),
                       company=board["company"], posted_at=j.get("createdAt"))
    elif provider == "ashby":
        data = fetch(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
        for j in data.get("jobs", []):
            if not j.get("isListed", True):
                continue
            locations = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", [])]
            if j.get("workplaceType") == "Remote":
                locations.append("Remote")
            yield dict(title=j["title"], location=" · ".join(filter(None, locations)),
                       url=j["jobUrl"], description=plain(j.get("descriptionPlain")),
                       company=board["company"], posted_at=j.get("publishedAt"))
    elif provider == "smartrecruiters":
        yield from smartrecruiters_jobs(board)
    elif provider == "oracle":
        yield from oracle_jobs(board)
    else:
        raise ValueError("Unknown board provider")


def smartrecruiters_jobs(board):
    token = urllib.parse.quote(board["token"], safe="")
    base = f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
    for offset in range(0, 500, 100):
        data = fetch(base + "?" + urllib.parse.urlencode({"q": "payroll", "limit": 100, "offset": offset}))
        postings = data.get("content", [])
        if not postings:
            break
        for p in postings:
            loc = p.get("location") or {}
            location = loc.get("fullLocation") or ", ".join(filter(None, [loc.get("city"), loc.get("country")]))
            if loc.get("remote"):
                location += " · Remote"
            job = dict(title=p["name"], location=location, company=board["company"],
                       url=f'https://jobs.smartrecruiters.com/{token}/{p["id"]}',
                       posted_at=p.get("releasedDate"), description="")
            if not eligible_location(job) or not (PAY.search(job["title"]) or ADJACENT.search(job["title"])):
                continue
            try:
                detail = fetch(base + "/" + urllib.parse.quote(str(p["id"]), safe=""))
                sections = (detail.get("jobAd") or {}).get("sections") or {}
                job["description"] = plain(" ".join(str(s.get("text") or "") for s in sections.values()))
                job["url"] = detail.get("postingUrl") or job["url"]
            except Exception:
                pass  # Keep the public listing if detail is temporarily unavailable.
            yield job
        if offset + len(postings) >= data.get("totalFound", 0):
            break


def oracle_jobs(board):
    host, site = board["host"], board["site"]
    base = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    query = urllib.parse.urlencode({"finder": f"findReqs;siteNumber={site},keyword=payroll",
                                    "onlyData": "true", "expand": "all"})
    data = fetch(base + "?" + query)
    for group in data.get("items", []):
        for p in group.get("requisitionList", []):
            yield dict(title=p["Title"], location=(p.get("PrimaryLocation") or "") +
                       (" · Remote" if p.get("WorkplaceType") == "Remote" else ""),
                       url=f'https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{p["Id"]}',
                       description=plain(p.get("ShortDescriptionStr")), company=board["company"],
                       posted_at=p.get("PostedDate"))


def workday_jobs(board):
    # Public candidate career-site search, using the same search terms as a visitor.
    host, tenant, site = board["host"], board["tenant"], board["site"]
    endpoint = f"https://{host}/wday/cxs/{tenant}/{site}"
    detail_count = 0
    for offset in range(0, 200, 20):
        payload = json.dumps({"appliedFacets": {}, "limit": 20, "offset": offset,
                              "searchText": "payroll"}).encode()
        req = urllib.request.Request(endpoint + "/jobs", data=payload,
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "PayrollRadar/1.0"})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as response:
                    data = json.load(response)
                break
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    raise
                time.sleep(min(15, 2 ** (attempt + 1)))
        postings = data.get("jobPostings", [])
        if not postings:
            break
        for posting in postings:
            path = posting.get("externalPath", "")
            if not path.startswith("/job/"):
                continue
            job = dict(title=posting["title"], location=posting.get("locationsText", ""),
                       url=f"https://{host}/en-US/{site}{path}",
                       description="", company=board["company"], posted_at=posting.get("postedOn"))
            if (not PAY.search(job["title"]) and ADJACENT.search(job["title"])
                    and eligible_location(job) and detail_count < 20):
                detail_count += 1
                try:
                    detail = fetch(endpoint + path).get("jobPostingInfo", {})
                    job["description"] = plain(detail.get("jobDescription"))
                except Exception:
                    pass
            yield job
        if offset + len(postings) >= data.get("total", 0):
            break


def remotive_jobs():
    data = fetch("https://remotive.com/api/remote-jobs?search=payroll")
    for j in data.get("jobs", []):
        yield dict(title=j["title"], location="Remote · " + j.get("candidate_required_location", ""),
                   url=j["url"], description=plain(j.get("description")),
                   company=j["company_name"], source="Remotive", posted_at=j.get("publication_date"))


def rss_items(url):
    req = urllib.request.Request(url, headers={"User-Agent": "PayrollRadar/1.0"})
    with urllib.request.urlopen(req, timeout=25) as response:
        root = ET.parse(response).getroot()
    return root.findall(".//item")


def rss_jobs(feed):
    for item in rss_items(feed["url"]):
        def value(tag):
            return item.findtext(tag, default="")

        def field(name):
            return [e.text for e in item.findall("{*}" + name) if e.text]

        title = plain(value("title"))
        description = plain(value("description"))
        url = value("link")
        company = feed["source"]
        if feed["source"] == "Himalayas":
            company = next(iter(field("companyName")), company)
            location = "Remote " + ", ".join(field("locationRestriction"))
            expiry = next(iter(field("expiryDate")), "")
            if expiry and expiry[:10] < datetime.now(timezone.utc).date().isoformat():
                continue
        else:
            # Use a region field where available. Remote alone is insufficient.
            region = next(iter(field("region") or field("location")), "")
            if not region:
                match = re.search(r"(?:Region|Location):\s*([^\n|]+)", description, re.I)
                region = match.group(1)[:100] if match else ""
            if not region and "workplace=remote" in feed["url"]:
                match = re.search(r"\b(India|Worldwide|Anywhere in the World)\b", description, re.I)
                region = match.group(1) if match else ""
            location = "Remote " + region if region else ""
        yield dict(title=title, description=description, url=url, location=location,
                   company=company, source=feed["source"], posted_at=value("pubDate"))


def search(query, offset=0):
    key = os.getenv("BRAVE_SEARCH_API_KEY")
    if not key:
        return []
    params = urllib.parse.urlencode({"q": query, "count": 20, "offset": offset, "country": "IN"})
    data = fetch(SEARCH_URL + "?" + params, {"X-Subscription-Token": key, "Accept": "application/json"})
    return data.get("web", {}).get("results", [])


def eligible_location(job):
    location = job.get("location_evidence", job.get("location", "")) + " " + job.get("title", "")
    if NCR.search(location):
        return True
    if RESTRICTED.search(location):
        return False
    return bool(REMOTE.search(location) and (INDIA.search(location) or WORLD.search(location)))


def score(job):
    title = job["title"]
    if not PAY.search(title) and not (ADJACENT.search(title) and PAY.search(job.get("description", ""))):
        return 0
    if re.search(r"\b(QA engineer|software engineer|software developer|sales executive|sales manager|recruiter)\b", title, re.I):
        return 0
    if not eligible_location(job):
        return 0
    content = (title + " " + job.get("description", "")).lower()
    return 45 + (5 if LEVEL.search(title) else 0) + sum(weight for pattern, weight in [
        (r"australi|australian", 15), (r"ramco", 12), (r"accounting|reconciliation", 10),
        (r"apac|asia.pacific", 6), (r"global", 4), (r"gcc|shared services", 3)
    ] if re.search(pattern, content))


def collect(config):
    jobs, errors = [], []
    board_status = []
    for company in config.get("startup_watchlist", []):
        try:
            jobs.extend(company_jobs(company))
        except Exception as exc:
            errors.append(company["name"] + " YC: " + type(exc).__name__)
    for feed in config.get("rss_feeds", []):
        try:
            jobs.extend(rss_jobs(feed))
        except Exception as exc:
            errors.append(feed["source"] + ": " + type(exc).__name__)
    if config.get("remotive", True):
        try:
            jobs.extend(remotive_jobs())
        except Exception as exc:
            errors.append("Remotive: " + type(exc).__name__)
    for board in config.get("boards", []):
        try:
            jobs.extend(board_jobs(board))
            board_status.append((board["company"], True))
        except Exception as exc:
            errors.append(f'{board["company"]}: {type(exc).__name__}')
            board_status.append((board["company"], False))
    if os.getenv("BRAVE_SEARCH_API_KEY"):
        for query in config.get("search_queries", []):
            try:
                for page in range(min(config.get("search_pages", 2), 10)):
                    for result in search(query, page):
                        url = result.get("url", "")
                        title = plain(result.get("title"))
                        desc = plain(result.get("description"))
                        evidence = title + " " + desc
                        if JOB_URL.search(urllib.parse.urlparse(url).path):
                            # Preserve explicit location phrases for remote eligibility.
                            loc = ", ".join(dict.fromkeys(m.group(0) for pattern in (NCR, REMOTE, INDIA, WORLD)
                                                         for m in pattern.finditer(evidence)))
                            host = urllib.parse.urlparse(url).hostname or ""
                            source = "HiringCafe (indexed search)" if host in {"hiringcafe.com", "www.hiringcafe.com", "hiring.cafe"} else ""
                            if host.endswith("useparallel.com"):
                                source = "Parallel (indexed search)"
                            elif host.endswith("startupjobs.com"):
                                source = "StartupJobs.com (indexed search)"
                            jobs.append(dict(title=title, location=loc, location_evidence=evidence,
                                             url=url, description=desc, company=host, source=source))
            except Exception as exc:
                errors.append("Job search: " + type(exc).__name__)
    unique = {}
    for job in jobs:
        job["score"] = score(job)
        dated = posting_date(job.get("posted_at")) is not None
        if not dated and not config.get("include_undated", True):
            continue
        if (job["score"] and in_lookback(job, config.get("lookback_days", 14))
                and job.get("url", "").startswith("https://")):
            unique.setdefault(canonical_url(job["url"]), job)
    return sorted(unique.values(), key=lambda j: -j["score"]), errors, board_status


def contacts_for(config, jobs):
    companies = " ".join(j["company"].lower() for j in jobs)
    contacts = sorted(config.get("contacts", []),
                      key=lambda c: -int(any(name in companies for name in
                                             ("ameriprise", "yum") if name in c.get("context", "").lower())))
    errors = []
    if os.getenv("BRAVE_SEARCH_API_KEY"):
        companies = list(dict.fromkeys([j["company"] for j in jobs] + config.get("target_employers", [])))[:4]
        for company in companies:
            try:
                for r in search(f'{company} payroll manager talent acquisition India site:linkedin.com/in'):
                    url = r.get("url", "")
                    if re.match(r"https://(www\.)?linkedin\.com/in/[^/?]+", url):
                        contacts.append({"name": plain(r.get("title")).split(" | ")[0],
                                         "url": url, "context": plain(r.get("description"))[:200]})
            except Exception as exc:
                errors.append("Contact search: " + type(exc).__name__)
    unique = {}
    for c in contacts:
        if c.get("name") and c.get("url", "").startswith("https://"):
            unique.setdefault(c["url"].split("?")[0], c)
    return list(unique.values())[:8], errors


def render(jobs, contacts, errors, new_count, lookback_days=14, startups=None, board_status=None):
    esc = lambda s: html.escape(str(s), quote=True)
    date = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y")
    parts = [f"<h1>NCR Payroll Radar · {date}</h1>",
             f"<p>{len(jobs)} openings shown, {new_count} new to this digest. "
             f"Rolling {lookback_days}-day window; undated listings are marked.</p>"
             "<p>Confirm location eligibility and vacancy status on the employer page.</p><h2>Openings</h2>"]
    lines = [f"NCR Payroll Radar · {date}",
             f"{len(jobs)} openings shown, {new_count} new to this digest. "
             f"Rolling {lookback_days}-day window; undated listings are marked.",
             "Confirm location eligibility and vacancy status on the employer page.", "OPENINGS"]
    if not os.getenv("BRAVE_SEARCH_API_KEY"):
        parts.append("<p>Web search is not configured. Coverage is limited to direct feeds and employer boards.</p>")
        lines.append("Web search is not configured. Coverage is limited to direct feeds and employer boards.")
    if not jobs:
        parts.append("<p>No matching openings found in the current window.</p>")
        lines.append("No matching openings found in the current window.")
    for j in jobs:
        source = " · " + j["source"] if j.get("source") else ""
        posted = posting_date(j.get("posted_at"))
        date_label = "Posted date unavailable" if posted is None else "Posted " + posted.strftime("%d %b %Y")
        if posted and re.search(r"today|yesterday|(?:days?|weeks?|months?)\s+ago", str(j.get("posted_at")), re.I):
            date_label = "Posted ~" + posted.strftime("%d %b %Y")
        if j.get("previously_shared"):
            date_label += " · Previously shared"
        source_link = (f' <a href="{esc(SOURCE_LINKS[j["source"]])}">Source</a>'
                       if j.get("source") in SOURCE_LINKS else "")
        parts.append(f'<p><b><a href="{esc(j["url"])}">{esc(j["title"])}</a></b><br>'
                     f'{esc(j["company"])} · {esc(j["location"])}{esc(source)}{source_link} · Match {j["score"]}/100'
                     f'<br>{esc(date_label)}</p>')
        lines.append(f'{j["title"]} | {j["company"]} | {j["location"]}{source} | {j["score"]}/100\n{date_label}\n{j["url"]}')
    parts.append("<h2>People to reach out to</h2><p>Public profiles. Check current relevance before contacting.</p>")
    lines.append("PEOPLE TO REACH OUT TO (verify relevance)")
    for c in contacts:
        parts.append(f'<p><a href="{esc(c["url"])}">{esc(c["name"])}</a><br>{esc(c.get("context", ""))}</p>')
        lines.append(f'{c["name"]} — {c.get("context", "")}\n{c["url"]}')
    if contacts:
        draft = ("Hi, I have experience managing Australian payroll accounting in an in-house GCC "
                 "and supporting payroll clients at Ramco. I’m exploring payroll roles based in NCR "
                 "or open to remote work from India and would welcome a conversation about relevant openings.")
        parts.append("<h2>Outreach draft</h2><p>" + esc(draft) + "</p>")
        lines.append("OUTREACH DRAFT\n" + draft)
    if startups:
        parts.append("<h2>Funded startup outreach targets</h2>"
                     "<p>YC-backed companies with an NCR connection. These are research targets, "
                     "with no claim of an open payroll role unless listed above.</p>")
        lines.append("FUNDED STARTUP OUTREACH TARGETS (payroll hiring unconfirmed)")
        for c in startups:
            jobs_url = "https://www.ycombinator.com/companies/" + c["slug"] + "/jobs"
            founders = c.get("founders") or "See YC company profile"
            parts.append(f'<p><b>{esc(c["name"])}</b> · {esc(c["city"])}<br>'
                         f'{esc(c["focus"])}<br>Founders: {esc(founders)}<br>'
                         f'<a href="{esc(c["proof"])}">YC funding profile</a> · '
                         f'<a href="{esc(jobs_url)}">YC jobs</a></p>')
            lines.append(f'{c["name"]} | {c["city"]} | {c["focus"]}\n'
                         f'Founders: {founders}\nYC profile: {c["proof"]}\nJobs: {jobs_url}')
    if not contacts:
        parts.append("<p>No configured or discovered profiles. Use the searches below.</p>")
    for label, q in [("Payroll leaders in NCR", "payroll head manager Gurgaon Noida LinkedIn"),
                     ("GCC recruiters in NCR", "GCC talent acquisition recruiter Gurgaon Noida LinkedIn")]:
        url = "https://www.google.com/search?" + urllib.parse.urlencode({"q": q})
        parts.append(f'<p><a href="{esc(url)}">{label}</a></p>')
        lines.append(label + ": " + url)
    if errors:
        parts.append("<p>Some sources could not be checked: " + esc(", ".join(errors)) + "</p>")
        lines.append("Source errors: " + ", ".join(errors))
    if board_status:
        checked = [name for name, ok in board_status if ok]
        failed = [name for name, ok in board_status if not ok]
        summary = f"Employer boards checked: {len(checked)}/{len(board_status)}."
        parts.append("<h2>Coverage</h2><p>" + esc(summary) + " " + esc(", ".join(checked)) + "</p>")
        lines.append(summary + " " + ", ".join(checked))
        if failed:
            parts.append("<p>Unavailable: " + esc(", ".join(failed)) + "</p>")
            lines.append("Unavailable: " + ", ".join(failed))
    return "<html><body>" + "".join(parts) + "</body></html>", "\n\n".join(lines)


def send_mail(body, text):
    names = ["SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "MAIL_FROM", "MAIL_TO"]
    if any(not os.getenv(n) for n in names):
        raise SystemExit("Missing SMTP or mail environment variables; see README.")
    msg = EmailMessage()
    msg["Subject"] = "Daily NCR Payroll Radar"
    msg["From"] = os.environ["MAIL_FROM"]
    msg["To"] = os.environ["MAIL_TO"]
    msg.set_content(text)
    msg.add_alternative(body, subtype="html")
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT") or "587"), timeout=30) as smtp:
        smtp.starttls()
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="Send email and record delivered jobs")
    args = parser.parse_args()
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    discovery_errors = []
    curated = config.get("startup_watchlist", [])
    if config.get("yc_discovery", True):
        discovered, discovery_errors = discover_startups(
            pages=config.get("yc_directory_pages", 6), limit=config.get("yc_scan_limit", 15),
            exclude={c["slug"] for c in curated})
        config["startup_watchlist"] = curated + discovered
    state_file = ROOT / "state.json"
    seen = {canonical_url(u) for u in json.loads(state_file.read_text(encoding="utf-8"))} if state_file.exists() else set()
    jobs, errors, board_status = collect(config)
    for job in jobs:
        job["previously_shared"] = canonical_url(job["url"]) in seen
    # Keep the rolling window useful even when no new roles arrive overnight.
    fresh = sorted(jobs, key=lambda j: (j["previously_shared"], posting_date(j.get("posted_at")) is None, -j["score"]))
    selected, overflow, company_counts = [], [], {}
    for job in fresh:
        company = job["company"].lower()
        if company_counts.get(company, 0) >= config.get("max_per_company", 8):
            overflow.append(job)
            continue
        selected.append(job)
        company_counts[company] = company_counts.get(company, 0) + 1
    selected = (selected + overflow)[:config.get("max_jobs", 10)]
    contacts, contact_errors = contacts_for(config, selected)
    body, text = render(selected, contacts, errors + contact_errors + discovery_errors,
                        sum(not j["previously_shared"] for j in selected), config.get("lookback_days", 14),
                        config.get("startup_watchlist", [])[:config.get("startup_targets_in_email", 10)], board_status)
    (ROOT / "digest.html").write_text(body, encoding="utf-8")
    (ROOT / "digest.txt").write_text(text, encoding="utf-8")
    if args.send:
        send_mail(body, text)
        seen.update(canonical_url(j["url"]) for j in selected)
        state_file.write_text(json.dumps(sorted(seen)), encoding="utf-8")
    print(f"Selected {len(selected)} jobs; {len(contacts)} contacts; "
          f"{len(errors + contact_errors + discovery_errors)} source errors.")
    if errors and not jobs and len(errors) >= len(config.get("boards", [])):
        print("No matching jobs returned; inspect source availability.", file=sys.stderr)


if __name__ == "__main__":
    main()
