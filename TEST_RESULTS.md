# Test results

Run on 2026-12-29 19:04 (Pakistan time) against the live app, with real Gemini calls.

**Request:** 2 adults, 1 older adult, 2 children, Rs 8,000, Wednesday, 10:00 to 18:00.

**Scenario:** plan, approve, then at 12:00 rain starts and the next venue closes early. Replan the rest of the day and approve again.

| Test | Result |
|---|---|
| Rain replan, run 1 | PASS |
| Rain replan, run 2 | PASS |
| Rain replan, run 3 | PASS |
| Impossible budget of Rs 1,000 | PARTLY FAILED: refused, but with an unclear message |
| Automated tests (`python -m pytest`) | 36 passed |

## Rain replan, run 1

- **What changed:** 12:00 rain, Deans Trade Centre Playland closes at 13:17
- **Old plan:** Peshawar Museum 10:16, Khyber Karahi & Tikka Hall 11:39, Deans Trade Centre Playland 12:47, University Town Book & Craft Arcade 14:17. Rs 4,352, home by 15:41
- **New plan:** Peshawar Museum 10:16 (locked), Khyber Karahi & Tikka Hall 11:39 (locked), Hayatabad Fun Planet 13:04, University Town Book & Craft Arcade 14:33. Rs 4,932, Rs 3,068 left, home by 15:57
- **Removed:** Deans Trade Centre Playland
- **Added:** Hayatabad Fun Planet
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 10.7 s to plan, 12.0 s to replan

## Rain replan, run 2

- **What changed:** 12:00 rain, Deans Trade Centre Playland closes at 13:17
- **Old plan:** Peshawar Museum 10:16, Khyber Karahi & Tikka Hall 11:39, Deans Trade Centre Playland 12:47, Qissa Khwani Tea & Kehwa House 14:17. Rs 4,952, home by 15:14
- **New plan:** Peshawar Museum 10:16 (locked), Khyber Karahi & Tikka Hall 11:39 (locked), Hayatabad Fun Planet 13:04, Qissa Khwani Tea & Kehwa House 14:51. Rs 5,902, Rs 2,098 left, home by 15:48
- **Removed:** Deans Trade Centre Playland
- **Added:** Hayatabad Fun Planet
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 12.7 s to plan, 18.4 s to replan

## Rain replan, run 3

- **What changed:** 12:00 rain, Deans Trade Centre Playland closes at 13:17
- **Old plan:** Peshawar Museum 10:16, Khyber Karahi & Tikka Hall 11:39, Deans Trade Centre Playland 12:47, Garrison Park & Zoo Corner 14:10. Rs 4,342, home by 15:41
- **New plan:** Peshawar Museum 10:16 (locked), Khyber Karahi & Tikka Hall 11:39 (locked), University Town Book & Craft Arcade 12:54, Hayatabad Fun Planet 14:08. Rs 4,842, Rs 3,158 left, home by 15:53
- **Removed:** Deans Trade Centre Playland, Garrison Park & Zoo Corner
- **Added:** University Town Book & Craft Arcade, Hayatabad Fun Planet
- **New outdoor stops:** 0
- **Approved again:** yes
- **Time taken:** 11.4 s to plan, 10.5 s to replan

## Impossible budget: Rs 1,000

The app correctly returned no plan, after 50.2 s (HTTP 502). The message did not explain that the budget was too low:

> Agent did not finish within 12 rounds. Last problem: Agent reached the 12-round limit without completing two valid plans.

## Problems found and fixed during the build

- After rain, outdoor stops that were already finished were rejected, so some days could not be replanned.
- Gemini could change the budget or number of people. The server now locks them.
- A faked plan with zero costs could be approved. The server now rebuilds and checks every plan.
- A new budget typed as a change was ignored.
