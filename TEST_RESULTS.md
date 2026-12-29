# Test results

Run on 2026-12-29 19:17 (Pakistan time) against the live app, with real Gemini calls.

**Request:** 2 adults, 1 older adult, 2 children, Rs 8,000, Wednesday, 10:00 to 18:00.

**Scenario:** plan, approve, then at 12:00 rain starts and the next venue closes early. Replan the rest of the day and approve again.

| Test | Result |
|---|---|
| Rain replan, run 1 | PASS |
| Rain replan, run 2 | PASS |
| Rain replan, run 3 | PASS |
| Impossible budget of Rs 1,000 | PASS: refused with a clear reason (failed in the first test, now fixed) |
| Tight budget of Rs 4,000 | PASS: two valid plans |
| Automated tests (`python -m pytest`) | 40 passed |

## Rain replan, run 1

- **What changed:** 12:00 rain, Deans Trade Centre Playland closes at 13:17
- **Old plan:** Peshawar Museum 10:16, Khyber Karahi & Tikka Hall 11:39, Deans Trade Centre Playland 12:47, Garrison Park & Zoo Corner 14:10. Rs 4,342, home by 15:41
- **New plan:** Peshawar Museum 10:16 (locked), Khyber Karahi & Tikka Hall 11:39 (locked), Hayatabad Fun Planet 13:04, Tehkal Chai & Sweets Lounge 14:35. Rs 5,662, Rs 2,338 left, home by 15:42
- **Removed:** Deans Trade Centre Playland, Garrison Park & Zoo Corner
- **Added:** Hayatabad Fun Planet, Tehkal Chai & Sweets Lounge
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 10.6 s to plan, 17.8 s to replan

## Rain replan, run 2

- **What changed:** 12:00 rain, Deans Trade Centre Playland closes at 13:17
- **Old plan:** Peshawar Museum 10:16, Khyber Karahi & Tikka Hall 11:39, Deans Trade Centre Playland 12:47, Garrison Park & Zoo Corner 14:10. Rs 4,342, home by 15:41
- **New plan:** Peshawar Museum 10:16 (locked), Khyber Karahi & Tikka Hall 11:39 (locked), University Town Book & Craft Arcade 12:54, Hayatabad Fun Planet 14:08. Rs 4,842, Rs 3,158 left, home by 15:53
- **Removed:** Deans Trade Centre Playland, Garrison Park & Zoo Corner
- **Added:** University Town Book & Craft Arcade, Hayatabad Fun Planet
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 13.9 s to plan, 11.0 s to replan

## Rain replan, run 3

- **What changed:** 12:00 rain, Khyber Karahi & Tikka Hall closes at 13:32
- **Old plan:** Peshawar Museum 10:16, Deans Trade Centre Playland 11:39, Khyber Karahi & Tikka Hall 13:02, Garrison Park & Zoo Corner 14:10. Rs 4,342, home by 15:41
- **New plan:** Peshawar Museum 10:16 (locked), Deans Trade Centre Playland 11:39 (locked), Charsi & Chapli Family Kitchen 13:06, University Town Book & Craft Arcade 14:14. Rs 4,110, Rs 3,890 left, home by 15:38
- **Removed:** Khyber Karahi & Tikka Hall, Garrison Park & Zoo Corner
- **Added:** Charsi & Chapli Family Kitchen, University Town Book & Craft Arcade
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 15.2 s to plan, 8.8 s to replan

## Impossible budget: Rs 1,000

Refused after 3.9 s with this message:

> Rs 1,000 is too low for 5 people. Two plans with at least 4 stops and a meal need at least Rs 3,730, including taxis. Try Rs 4,000 or more, or fewer people.

**Earlier failure:** in the first live test at 19:04, the app took 50.2 s to refuse and did not say why:

> Agent did not finish within 12 rounds. Last problem: Agent reached the 12-round limit without completing two valid plans.

**Fix:** Python now works out the lowest possible budget before Gemini starts planning.

## Tight budget: Rs 4,000

Two valid plans in 9.1 s, costing Rs 3,730 and Rs 3,570.

**Earlier failure:** while fixing the message above, Gemini failed 2 of 2 local tries at this budget. When money is tight, the server now gives Gemini the two cheapest sets of stops as a starting point.

## Problems found and fixed during the build

- After rain, outdoor stops that were already finished were rejected, so some days could not be replanned.
- Gemini could change the budget or number of people. The server now locks them.
- A faked plan with zero costs could be approved. The server now rebuilds and checks every plan.
- A new budget typed as a change was ignored.
- A budget that was too low took 50 seconds to refuse and gave an unclear message.
