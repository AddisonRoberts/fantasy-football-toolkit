# <League name> — "<name on the platform>"

> **Source:** where every value below came from, and when. For Sleeper: "Sleeper API,
> pulled YYYY-MM-DD" (`python -m sleeper summary <slug>` prints it). For ESPN: "ESPN app
> settings screens, transcribed YYYY-MM-DD". Never fill a gap with a value from another
> league. Write **UNKNOWN** and ask the commissioner.

## Identity

| Field | Value |
|---|---|
| Platform | Sleeper / ESPN / Yahoo / … |
| League ID | (Sleeper: the long number in the league URL) |
| Season | |
| Draft date | |
| Draft type | snake / auction, rounds, pick timer |
| Your draft slot | |

## Format

| Field | Value |
|---|---|
| Teams | |
| Format | redraft / keeper / dynasty (if keepers are *set* but never used, say so) |
| Stakes / payout | e.g. "winner take all" vs "top 3 paid". This changes strategy, see docs/league-strategy.md |
| Playoff teams | |
| Playoff weeks | |
| Playoff matchup length | 1 week / 2 weeks |
| Median game | yes / no (Sleeper: `league_average_match`) |

## Starting lineup

| Slot | Count |
|---|---|
| QB | |
| RB | |
| WR | |
| TE | |
| FLEX (RB/WR/TE) | |
| SUPERFLEX | |
| K | |
| D/ST | |
| Bench | |
| IR | (Sleeper keeps these in `settings.reserve_slots`, not `roster_positions`) |

Position caps on the roster: yes / no, and what they are.

## Scoring

Write every rule, including the ones that "everybody has". The rules that differ are the
whole point, and you won't know which ones differ until they are all written down.

### Passing
| Stat | Points |
|---|---|
| Passing yards | e.g. 0.04 (1 per 25) |
| Passing TD | 4 or 6 |
| Interception | −1, −2 or −3 |
| Pick-six thrown | |
| 300/400-yard bonus | |
| Passing first down | |

### Rushing
| Stat | Points |
|---|---|
| Rushing yards | |
| Rushing TD | |
| Rushing first down | (rare, and it moves running backs 50-75 ranking spots) |
| 100/200-yard bonus | |

### Receiving
| Stat | Points |
|---|---|
| Reception | 1 / 0.5 / 0 |
| TE premium (extra per TE reception) | |
| Receiving yards | |
| Receiving TD | |
| Receiving first down | |

### Misc offense
| Stat | Points |
|---|---|
| Fumble lost | |
| 2-point conversion | |

### Kicker
| Stat | Points |
|---|---|
| FG 0-39 | |
| FG 40-49 | |
| FG 50-59 | |
| FG 60+ | |
| Missed FG (by distance) | |
| PAT made / missed | |

### D/ST
| Stat | Points |
|---|---|
| Sack / INT / fumble recovery / safety / TD | |
| Points allowed ladder (0, 1-6, 7-13, 14-17, 18-21, 22-27, 28-34, 35+) | |
| Yards allowed ladder, if any | |

## League mechanics

| Field | Value |
|---|---|
| Waivers | rolling priority / FAAB / reverse standings, and whether it resets weekly |
| Waiver run day and time | |
| Free agents locked after kickoff? | |
| Trade deadline | |
| IR eligibility | which designations may sit in IR (Out? Doubtful? Questionable?) |

## What makes this league different

Three to five bullets. Compare with your other leagues and write down what would go wrong
if someone used a generic PPR ranking here.

## Settings history

Every confirmed change, with the date and who confirmed it.

## Still open

Anything you could not confirm.
