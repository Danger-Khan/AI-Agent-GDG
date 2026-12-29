# Peshawar Day Agent

An AI agent that plans a timed, budget-checked day out in Peshawar, then rebuilds it when something goes wrong.

**Live app:** https://my-agent-637233043634.asia-south1.run.app

Built for GDG Peshawar BuildSprint 2026, Category 4.

> All venues' prices, opening hours, travel times and offers are **mock data**. Do not use them to plan a real visit.

## The problem

Planning a day for a mixed group is hard. Someone cannot walk far, children need something to do, offers have conditions, and money is limited. Then it rains, or a place closes early, and the plan falls apart.

## Who it helps

Groups in Peshawar, especially those with children or older adults, who want a day that fits their time and budget.

## What it does

1. You choose the number of people, start and finish times, and budget, and describe the day you want.
2. The agent finds places, checks travel and offers, and builds two complete plans with at least four stops each.
3. It compares the plans, recommends one and shows its steps.
4. Nothing is used until you approve a plan.
5. If it rains or a place closes early, it keeps what is done, rebuilds the rest, shows what changed and asks for approval again.

Each plan has an illustrated road map and a Google Maps link.

## How the agent works

Gemini (`gemini-3.8-flash` on Google Cloud) decides which places to try and which tools to call. Normal Python code does all the sums and checks, so Gemini cannot invent a price or break the budget.

| Tool | What it does |
|---|---|
| `set_constraints` | Locks the people, budget, date and times |
| `search_venues` | Finds suitable places |
| `check_offers` | Checks an offer's date, time and minimum spend |
| `get_travel` | Gives travel time and taxi cost between areas |
| `validate_plan` | Checks hours, travel, walking, rain, budget and finish time |
| `replan_context` | Locks finished stops and money spent, and finds broken stops |

Before planning, the server works out the lowest budget that can work and stops early if yours is too low. If a plan fails a check, the agent sees why and tries again. The server checks the plan once more when you approve it.

## Test results

| Test | Result |
|---|---|
| Rain at 12:00 and the next venue closes early | Passed 3 of 3 live runs |
| Impossible budget of Rs 1,000 | Passed: refused in 4 seconds with the lowest budget that works. The first test failed: it took 50 seconds and gave no clear reason |
| Tight budget of Rs 4,000 | Passed: two valid plans |
| Automated tests | 40 passed |

Full details, including problems found during the build, are in [TEST_RESULTS.md](TEST_RESULTS.md).

## Run it

You need Python 3.12 and a Google Cloud project with billing and the `aiplatform.googleapis.com` API turned on. The app uses your Google Cloud sign-in, so there is no API key.

```bash
gcloud auth application-default login
pip install -r requirements.txt

export GOOGLE_GENAI_USE_ENTERPRISE=1
export GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
export GOOGLE_CLOUD_LOCATION=global
python main.py
```

Open http://localhost:8080. On Windows PowerShell, set variables like this: `$env:GOOGLE_CLOUD_PROJECT = "YOUR_PROJECT_ID"`.

Run the tests with `python -m pytest`.

## Deploy it

```bash
gcloud run deploy my-agent --source . --region asia-south1 --allow-unauthenticated --set-env-vars "GOOGLE_GENAI_USE_ENTERPRISE=1,GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID,GOOGLE_CLOUD_LOCATION=global"
```

## Known limits

- It covers 14 mock venues in Peshawar.
- Every plan needs at least four stops and a food stop, so very short days or small budgets have no answer. The app says why and suggests what to change.
- Rain and early closures are entered by hand. There is no live weather or venue data.
- Google Maps links use area names, not exact addresses.
- Planning usually takes 10 to 30 seconds.

## Built with

- **Google Antigravity**, which built the agent, tools, server and first version of the page
- **Claude**, which helped with testing and review, wrote the current page, and added the people, budget and finish-time controls
- Open-source libraries: [FastAPI](https://github.com/fastapi/fastapi), [Uvicorn](https://github.com/encode/uvicorn), [Pydantic](https://github.com/pydantic/pydantic), [Google Gen AI SDK](https://github.com/googleapis/python-genai), [HTTPX](https://github.com/encode/httpx) and [pytest](https://github.com/pytest-dev/pytest)
