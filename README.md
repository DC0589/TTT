# student-interview-tracker

Django app where admins manage students and batches, and students track interviews, rounds and outcomes.

## Run locally

1. Create a virtualenv and install dependencies:
   ```bash
   python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Create the PostgreSQL database (`createdb interview_db`), then configure the environment:
   ```bash
   cp .env.example .env     # edit SECRET_KEY and DATABASE_URL
   ```
   `.env` is loaded automatically. If `DATABASE_URL` is unset, SQLite is used as a fallback. Set a real sender and admin address, plus the SMTP username and provider-generated app password in `.env`. For Gmail, `.env.example` includes the SMTP host and port; turn on two-step verification and create a new app password in Google Account security settings. Add the app password locally as `EMAIL_HOST_PASSWORD` (spaces omitted), never in source code or chat. In development, email is printed to the console only when SMTP is not configured.
3. `python manage.py migrate`
4. `python manage.py seed_demo_data`
5. `python manage.py runserver`
6. `python manage.py test`
7. Verify actual SMTP delivery: `python manage.py test_email --to recipient@example.com`. The command reports missing configuration or SMTP failures without printing the password.

Demo logins (password `demo12345`): `admin`, `alice`, `bob`, `carol`.

## Notes

- Roles: `User.is_admin` / `User.is_student`. Login redirects to `/admin/dashboard/` or `/student/dashboard/`. Django's own admin lives at `/django-admin/`.
- Admins only see and manage batches they created. Students only see and edit their own interviews (others return 404).
- Admins can browse student profiles for their own batches. Removing a student from a batch deletes that batch’s interviews and rounds for the student while preserving interviews in other batches.
- Interview records can include an HR contact name, phone number, and email address.
- Admin-created student accounts are available immediately. External registrations receive a one-time 6-digit email verification code (valid for 10 minutes and 5 attempts); after verification, an administrator must approve the request before a student account or dashboard is created. Admins review verified requests from **Sign-up requests**.
- The student directory supports searchable, paginated card, table, and list views.
- Students can submit interview questions from **Upload questions** as a UTF-8 CSV with `topic,question` headers (up to 1 MB and 500 rows). Admins and HR see a pending count in **Question submissions** and review each question, selecting a course before approval. Approved submissions appear under that course on all students' Interview questions page; they do not automatically enter the AI mock question bank. Staff can reject an approved question to remove it from the shared page. Admins can permanently delete a submission and remove it from student pages.
- Inactive student accounts lock after `INACTIVITY_LOCK_DAYS` inactive weekdays (default: 2). Only recognized desktop/laptop login activity resets the clock; mobile, tablet, and unknown devices do not. Detection uses the browser-reported user agent and is not reliable proof of device type; some tablets can appear as desktops. Existing login history is evaluated under this rule, so accounts with no qualifying recent activity may lock immediately. Weekends, approved individual leave, and admin-scheduled break date ranges do not count toward the limit. Admins manage shared break dates under attendance rules.
- Admins and HR can use **Leave calendar** to review all leave application statuses and see late check-ins and past weekday absences for current active-batch members. Absences are inferred from missing check-ins, excluding approved leave, scheduled breaks and days before the student joined; pending, rejected and cancelled leave does not excuse an absence. Past membership and batch activation changes are not tracked, so the calendar and attendance report use current memberships and batch status.
- On the staff attendance page, admins and HR can mark an existing check-in late or on time, or enter a check-in time for a missing late check-in. Manual check-ins do not record a location, cannot be created for future times or approved leave, and identify the staff member who entered them.
- Forgotten check-outs are recorded at the admin's configured auto check-out time (default 6:00 PM Asia/Kolkata), or at check-in time if that was later. The single daily Vercel maintenance cron runs at 9:00 PM IST; it closes due records using the configured cutoff time. Attendance pages and checkout also close due records, so records are closed if the scheduler runs late.
- The daily Vercel maintenance endpoint `/cron/daily-maintenance/` runs at 9:00 PM Asia/Kolkata (15:30 UTC). One invocation closes due attendance, checks inactive accounts, and purges expired mock data. Database storage is measured separately by `/cron/check-storage/` at the same daily time, saved as a database snapshot, and displayed on the admin Storage tab all day. The Storage page reads the saved snapshot and does not run a live check when opened. Both endpoints require `Authorization: Bearer <CRON_SECRET>`.
- Admin analytics summarize interview outcomes and selection rate, with upcoming interview dates; student dashboards highlight their next interview dates and round progress.
- Students can plan their interview round count, choose types or enter custom round names, and update each round's date, time, status and feedback. The journey shows completed, cleared, rejected and pending counts for students and staff. Only empty pending rounds at the end of a plan can be removed. An early “Not selected” result preserves later pending rounds; selection through the final result form requires all rounds cleared. Recording a result does not overwrite round outcomes. Existing rounds are retained; interviews with no rounds can be planned from the detail page.
- Scheduled interview rounds appear on student and staff calendars, including pending and attended rounds; a matching first-round schedule is shown once.
- The responsive interface is served from `static/css/app.css` with lightweight interactions in `static/js/app.js`; no frontend build step is required. Google Fonts are optional, with system font fallbacks when they are unavailable.
- Students can use **AI Mock Interview** for ten role-specific questions. Answers are saved as pending and scored in the background at a throttled rate (`MOCK_SCORING_PER_MINUTE`, default 12), so many students can take the mock at once without exceeding the AI quota; feedback appears within a few minutes under Recent sessions. Ending before ten questions asks for a reason, which admins can see on the student's page. Open mock pages and mock review pages process pending answers; `/cron/score-mock/` is also available for an external scheduler. Each scheduler call queries the database, so avoid frequent overnight polling; choose a cadence that fits how quickly feedback is needed. With the student's consent, recordings and snapshots are held temporarily until they are sent to Google Gemini for scoring and are then deleted (answers that fail scoring are kept for up to 3 days so a Retry button can re-queue them); only the transcript and written feedback are kept. Question sets are stored and reused once `MOCK_BANK_MIN_SETS` (default 3) unseen sets exist for a topic and level; pre-fill them with `python manage.py fill_mock_bank --per 3`. Per-question scores and written feedback are shared with the student's administrator. Google's API data terms apply. Set `GEMINI_API_KEY` in local `.env` and in Vercel project environment variables. The free tier has provider-defined quotas and availability.
- Mock setup offers an **Interview** with a choice of scenario-based or definition questions (no coding), or a separate **Coding test** (ten coding questions). AI-generated content can still be imperfect; sets with the wrong question type are rejected, but the question style cannot be guaranteed. Earlier mixed sets are kept for history but not served to new sessions. Pre-fill interviews with `python manage.py fill_mock_bank --question-style scenario --per 3` (or `--question-style definition`); pre-fill coding sets separately with `python manage.py fill_mock_bank --test-type coding --per 3`.
- The mock setup guides students through session type, preferences, and review. Its readiness banner checks AI availability and estimates connection strength; re-check refreshes both. A good connection does not confirm camera or screen access, which is requested when a full session starts. If the connection looks weak or the speed check fails, students can choose text/coding practice mode or continue with a full session. The AI backup model is still Gemini, and starting remains unavailable if both models are down.
- Student registration requests retain the originally submitted password in plaintext in `raw_password`, including after approval. This exposes passwords to anyone who can read the database and is unsafe for real users. The field only records new self-registrations; existing accounts and password changes are not reflected. Authentication continues to use Django's password hash.
- Coding questions include separately displayed example input and expected output. Sets missing either example are not served for new coding tests; the AI is instructed to make the problem statement, sample data and output consistent, but their correctness is not automatically verified.
- Optional banner and notification-count database failures are logged and shown as unavailable without preventing the rest of a page from rendering. Student profiles do not trigger AI scoring, and a database error loading their mock progress is shown in that section. AI-dependent pages and scoring can still be unavailable when Gemini fails; a shared database, authentication, deployment or hosting failure can still affect the whole app. A periodic scoring scheduler is needed when mock pages are not open.
- `python manage.py createsuperuser` creates a user that is automatically flagged `is_admin`.

## Deploying

Vercel does not run migrations. After every deploy that adds a migration, run it against the production database:

```bash
DATABASE_URL=<production url> SECRET_KEY=<key> python manage.py migrate
```

Import the placed-students spreadsheet from the admin "Placed students" page.

## Architecture notes

- `tracker/models/` – data model split by domain (users, batches, learning, interviews, placements incl. `Company`/`Role`, attendance). `User.data_owner` resolves the admin whose data a user works with (an HR user's creating admin).
- `tracker/views/` – thin HTTP handlers per feature. Role decorators live in `tracker/permissions.py`.
- `tracker/services/` – business rules (attendance, placements, registration OTP, notifications).
- `tracker/tasks.py` – `enqueue()` task runner; synchronous by default, `BACKGROUND_TASKS=thread` offloads to a worker thread.
- `tracker/throttle.py` – cache-based rate limiting for sign-in, registration and OTP endpoints (`THROTTLE_ENABLED`).
- `tracker/context_processors.py` – scrolling banners, cached for 5 minutes and cleared when a placement or selection changes.
- Run `make lint` and `make test` before pushing.
