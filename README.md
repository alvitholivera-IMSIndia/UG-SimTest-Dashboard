# UG SimTest results site (IMS)

A Flask app for Vercel + Neon Postgres, built like the SimCLAT results site. **Staff only**: the first page is the staff login. It only displays what is in the Google Sheet (ranks and marks are not calculated here, except when the sheet has no AIR / centre rank at all for a test: then they are worked out from the overall marks and the admin is told).

## What it does
- **Two tabs, one per exam: IPM BBA and IPM Indore.** Each exam is read from its own sheet tab (default: IPM BBA = "Other SimTest", IPM Indore = "IPMAT Indore"; change with `EXAM_SHEETS`). Every page (student list, toppers, student page) works inside the chosen tab.
- **Centre heads** log in and see only their centres: filter by test, variant, centre, search by name or IMS PIN, Copy, Export CSV, click a name for the student page.
- **Student page**: cards (SimTests conducted / attempted, overall average, last 5 average), a dropdown (All SimTests, Last 5 SimTests, or one test) and one table row per test: AIR, Overall and every section that has data (VA, DILR, QA, GK, LA), with Questions Attempted when the sheet has them. Buttons: Download as CSV, Copy as table, Reset.
- **Toppers** (per tab): Top 10 and the top 5 of each centre for a chosen test (default: newest). Centre heads see only their own centres.
- **Admin**: Users (create centre heads and set their centres), Data (sync from the Google Sheet or upload the .xlsx).

## The sheet
Header row with (order does not matter, matched by text): IMS PIN, AIR Rank, testId (may be blank), Name, Branch, Variant, Total Score, Overall Marks, VA Score, DILR Score, QA Score, GK Score, LA Score, SimTest Name, Service Center Name (if missing, Branch is used as the centre), Center Rank (optional).
- Optional per section: `<SECTION> Questions Attempted`, `<SECTION> Total` (maximum marks). Optional `Overall Questions Attempted`.
- A section column that is empty for a whole exam is hidden for that exam.
- Variant `#N/A` is shown as blank. A row without a Name shows the IMS PIN.
- Tests are ordered by year (if any) then their last number.
- After every import the admin sees notes about anything that was guessed.

## Environment variables (Vercel > Settings > Environment Variables, Production)
| Key | Value |
|---|---|
| SECRET_KEY | long random text |
| ADMIN_EMAIL / ADMIN_PASSWORD | first admin, created automatically if missing |
| DATABASE_URL | added by the Neon integration |
| RESULTS_GSHEET_ID | the id between /d/ and /edit in the sheet link |
| GOOGLE_SERVICE_ACCOUNT_JSON | the whole JSON key of the service account |
| EXAM_SHEETS | optional, `IPM BBA=Other SimTest;IPM Indore=IPMAT Indore` |
| CRON_SECRET | optional, protects /api/cron-sync |

## Google service account (read access to the sheet)
1. https://console.cloud.google.com > create a project (or pick one).
2. APIs & Services > Library > **Google Sheets API** > Enable.
3. IAM & Admin > Service Accounts > **Create service account** (name: `simtest-reader`). No roles needed > Done.
4. Open it > **Keys** > Add key > Create new key > **JSON**. A file downloads. Keep it private, never commit it.
5. Copy the service account email (ends with `.iam.gserviceaccount.com`).
6. Open the Google Sheet > **Share** > paste that email > **Viewer** > Send.
7. Vercel: `GOOGLE_SERVICE_ACCOUNT_JSON` = the whole JSON file text, `RESULTS_GSHEET_ID` = the sheet id. Redeploy.
8. Log in as admin > Data > **Sync now**.

## Deploy
1. Private GitHub repo with every file of this folder at the top level (no sub-folders).
2. Vercel: Add New > Project > import the repo. Add the variables above. Storage > add a Neon database. Redeploy.
3. Log in at the site as the admin > Data > Sync now. Then Users > add centre heads (centres must match the sheet exactly).

## Run locally
    pip install -r requirements.txt
    python make_demo_data.py
    ADMIN_EMAIL=you@ims.com ADMIN_PASSWORD=secret1 python app.py
Log in, then Data > upload `demo_results.xlsx`.

## Files
- app.py: routes, staff login, tabs, toppers, student page. models.py: tables. ingest.py: sheet reader.
- base.html, staff_login.html, centre.html, result.html, toppers.html, admin_users.html, admin_data.html: pages.
- make_demo_data.py, demo_results.xlsx: made-up students for testing. logo.jpg / logo_data.py: the IMS logo shown in the header and on the login page (make_logo_data.py rebuilds logo_data.py from another image).

## Safety
- Never commit real student data or the service-account key. `.gitignore` blocks .xlsx, .csv and .json except the demo file.
- Staff login is limited to 10 wrong tries per 15 minutes; pages are not cached or indexed.
