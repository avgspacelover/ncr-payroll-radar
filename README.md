# NCR Payroll Radar

Daily email digest for a payroll accounting professional with Australian payroll, Ramco and in-house GCC experience. The default schedule is 9:00 AM India time.

## What it does

- Checks configured Workday and Oracle candidate sites, Greenhouse, Lever, [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api), and [SmartRecruiters](https://developers.smartrecruiters.com/docs/endpoints) public postings, plus the [Remotive public feed](https://github.com/remoteintech/remote-jobs-api). Career-site interfaces can change or rate-limit requests.
- Reads public feeds from [Himalayas](https://himalayas.app/docs/remote-jobs-rss), [We Work Remotely](https://weworkremotely.com/remote-job-rss-feed), and [Startup Jobs](https://startup.jobs/api). These feeds cover recent listings and do not require a key.
- Searches indexed pages from [Parallel](https://www.useparallel.com/), [StartupJobs.com](https://www.startupjobs.com/), and [Wellfound](https://wellfound.com/) through Brave. These results can be incomplete. Startup Jobs at startup.jobs and StartupJobs.com are separate services. No direct public job-search feed was verified for Parallel or StartupJobs.com.
- Optionally searches the web using the Brave Search API for additional vacancies and public LinkedIn profiles.
- Includes indexed HiringCafe job pages through Brave Search. This is partial coverage and requires the Brave key. HiringCafe's [official connector documentation](https://hiringcafe.com/documentation/hiringcafe-chatgpt-app) describes conversational use and does not support heavy automated use. The workflow does not automate that connector.
- Includes payroll individual contributors and leaders based in NCR, including onsite and hybrid, or remote roles explicitly open to India or worldwide. Noida, Gurgaon/Gurugram and Delhi/New Delhi each have dedicated search queries, including HiringCafe searches. Generic remote listings and clearly restricted regions are excluded. Worldwide eligibility should still be confirmed with the employer.
- Scores Australian payroll, Ramco, accounting, APAC and GCC experience, with a small bonus for leadership titles.
- Discovers active YC-backed companies in the India directory with locations in Noida, Gurgaon/Gurugram or Delhi. It rotates a shortlist, checks their public YC job pages and includes matching payroll roles in the normal window. A separate outreach section lists funded companies and links to their YC profiles and job pages. Funding and location do not establish that a company is hiring for payroll.
- Tune `yc_directory_pages`, `yc_scan_limit` and `startup_targets_in_email` in `config.json`. Add manually verified companies to `startup_watchlist`. The YC directory covers only part of the venture-funded market, and public page formats may change.
- Emails up to 75 openings from a rolling 14-day posting window. Roles not yet shared are prioritized, and previously shared roles can appear again with a label. Listings without a usable posting date are marked and included by default. Set `include_undated` to `false` for a strict date filter or adjust `lookback_days` to change the window.
- The coverage section lists checked and unavailable employer boards. Coverage is limited to configured boards, the rotating YC directory sample, public feeds and any enabled web searches. No source guarantees every enterprise or funded startup vacancy.
- Search results and contact roles can be stale. Without a search API key, coverage comes from the configured employer boards and public feeds. The starter contact list is manually curated and should be checked periodically.
- Keeps delivered URLs in an Actions cache to label previously shared roles. Cache eviction can reset this history.

## GitHub setup

1. Create a repository and push these files to its default branch, including `.github/workflows/daily.yml`.
2. Under Settings → Secrets and variables → Actions, add repository secrets:
   - `SMTP_HOST` = `smtp.gmail.com`
   - `SMTP_PORT` = `587`
   - `SMTP_USER` = your sending Gmail address
   - `SMTP_PASSWORD` = a Google app password
   - `MAIL_FROM` = the sending Gmail address
   - `MAIL_TO` = your friend's email address
   - `BRAVE_SEARCH_API_KEY` = optional Brave Search API key, strongly recommended for broad job and contact discovery. The default queries request up to 54 result pages per run plus contact searches. Search requests may incur charges under your plan.
3. Enable Actions, then open Actions → Daily NCR payroll digest → Run workflow for a real email test. The scheduled run uses the default branch and may start later than the nominal time.
4. Gmail app passwords require 2-Step Verification and may be unavailable for some managed accounts. See [Google's app password guide](https://support.google.com/accounts/answer/185833). Never commit passwords or API keys.

## Personalize

Edit `config.json` to add or remove employer boards. Tokens are the board identifier from a public Greenhouse or Lever careers URL. The included boards are starter examples and may change. Add known public professional contacts to `contacts` using this shape:

```json
{"name": "Public professional name", "url": "https://www.linkedin.com/in/profile", "context": "Payroll leader at target employer"}
```

Change `target_employers` to focus contact searches. Search results are automatically discovered only when the Brave key is configured. Adjust role and location expressions in `radar.py` for a different profile. No private contact details are inferred.

For wider coverage, edit `search_queries`, `search_pages` and `max_jobs` in `config.json`. Queries cover NCR, India remote, worldwide remote, payroll accounting, Ramco, and indexed job boards. Add employer career boards as you identify them. Search engines can miss vacancies behind logins or unindexed pages. Set up separate saved alerts on LinkedIn, Naukri and employer career sites for those gaps. Review remote eligibility and vacancy status on the employer page before applying.

## Local preview

Python 3.11+ is sufficient, with no third-party packages.

```powershell
python radar.py
python -m unittest discover -s tests
```

Open `digest.html` or `digest.txt`. A preview never sends email or marks jobs delivered. For a local send, set the same environment variables as the GitHub secrets, then run `python radar.py --send`. History is written only after a successful send. The workflow restores and saves history through Actions cache.

## References

[Greenhouse Job Board API](https://docs.greenhouse.io/job-board) · [Lever Postings API](https://github.com/lever/postings-api) · [Brave Search API](https://api-dashboard.search.brave.com/api-reference/web/search/get) · [GitHub workflow schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)
