# The data workflow: what to download, where to put it, and when

This is the routine that ran three leagues through a full season. The tool computes your
league's scoring itself from Sleeper's free projection feed, so **none of these files are
required**. A board builds without any of them. What they add is the human layer: expert
tiers, how much the experts disagree, weekly matchup opinions, injury risk, and written
takes.

Nothing in this repo ships any of these files, and nothing should. Several are paid
products. Bring your own, and keep them out of git (`.gitignore` already does).

```
Uploaded-Rankings/          preseason: draft-season ranking exports
Weekly Rankings/
  Week 1/                   in season: one folder per NFL week
    FantasyPros_2026_Week_1_QB_Rankings.csv   ... RB, WR, TE, K, DST, FLX
    Rest of Season/FantasyPros_2026_Ros_ALL_Rankings.csv
    ESPN League Rosters.txt                   (ESPN leagues only)
  Week 2/
  ...
Other-Resources/            filled automatically (last season's usage data)
leagues/rosters/            ESPN only: your roster and pasted league pages
```

---

## Before the draft (late July to draft day)

### 1. FantasyPros draft rankings → `Uploaded-Rankings/`

From FantasyPros' draft rankings page, set the scoring to match your league (PPR, half or
standard) and use the page's export/download option to save the CSV. FantasyPros may ask
you to sign in to a free account first.

**Rename each file with the date first, as MMDDYY and a space:**

```
080426 FantasyPros_2026_Draft_ALL_Rankings.csv
```

The tool reads that date prefix to report how old each export is, and to sort snapshots.
Without it, the file's age comes from when you saved it.

Export these, each as its own file. The tool tells them apart by file name and columns:

| Export | What it adds |
|---|---|
| Draft rankings, all positions | Consensus rank (`ECR`), **tiers**, and one side of `SPRD` |
| The same rankings **with notes** (name must contain `NOTES`) | A paragraph of analyst prose per player. `scoring notes` pulls stats such as target share out of it |
| Dynasty rankings | Feeds the late-round upside model only, never this season's rank |
| Best-ball rankings | Same: upside model only |
| Rookie rankings | Upside/bust stars for rookies, used by the upside model |
| A custom expert pick (e.g. two analysts you trust) | Saved as `…_Draft_<their names>.csv`. Treated as a separate ranker, so it shows up in `SPRD` |

**Re-export every week or so before your draft, and keep the old files.** Only the newest
file per source counts toward the board. Two snapshots six days apart are one opinion, not
two. But `./ff moves` compares old and new and shows **who moved**, which is how camp news,
depth-chart changes and injuries show up before projections catch up.

### 2. Other ranking sources (optional) → `Uploaded-Rankings/`

| Source | How it was saved | Notes |
|---|---|---|
| **Hayden Winks rankings** | CSV download | Recognised by its columns (`Player, Rank, PosRank, ADP, Pos, Team`) |
| **4for4** | CSV of the rankings table | The free table is only ~10 rows. The tool flags it as truncated and won't let it swing consensus |
| **Draft Sharks** (paid subscription) | Copied each web table (rankings, projections, analysis) into Numbers or Excel, then exported to CSV | Numbers exports a folder of `Sheet 1-Table 1.csv` files. Keep the folder whole, named for the table (`Draft Sharks Rankings/`). Duplicates are removed by content |

Draft Sharks adds what nothing else here has: **injury-risk %** (`INJ`), its own tiers,
floor/ceiling forecasts, and a written "Bottom Line" per player. The prose is shown to you
and never blended into any score.

An unrecognised CSV **stops the board with an error** rather than being quietly skipped.
A silently ignored file looks exactly like no file at all, and every board would lose its
tiers without saying so. If you hit that error, the message names the file. Move it out,
or import it through the web app (**Sources → Import ranking**), which lets you map the
columns.

### 3. Last season's usage → `Other-Resources/` (automatic)

`sources/underdog.py` downloads Hayden Winks' usage, last-8-games, points-over-replacement
and target tables from Underdog Network and saves them as CSVs here. Nothing to do by
hand. That's where the `EFF` (production vs what usage deserved) and late-surge/late-fade
flags come from.

### 4. The week before the draft

1. Fresh FantasyPros export (keep the old one, then run `./ff moves`).
2. **ESPN leagues:** re-check every settings screen in the app. ESPN can't be compared
   automatically, so this is the only check you get.
3. **Sleeper leagues:** `./ff sleeper drift` to confirm nothing changed.
4. One or two mock drafts per league: `./ff mock <slug>`.
5. Print a fallback sheet: `./ff sheet <slug> --out ~/<slug>-sheet.txt`.

---

## Every week of the season

### When

| Day | What |
|---|---|
| **Tue / Wed** | Waivers process (Sleeper: Wednesday ~3am by default; ESPN: check your league). Export the week's rankings once waivers clear |
| **Thu** | Thursday game. Set lineups for anyone playing Thursday **before** kickoff |
| **Fri** | Final injury reports land (two days before kickoff). An "Out" before this is provisional. **Re-export if any of your players' status changed** |
| **Sat** | Saturday games late in the season. Check kickoff times |
| **Sun morning** | Inactives come out ~90 minutes before kickoff. Last check |

### 1. Make the week's folder

```
Weekly Rankings/Week 9/
```

Exactly `Week` + space + number. The tool looks for that name.

### 2. FantasyPros weekly rankings: seven files into it

From FantasyPros' weekly rankings pages (scoring set to your league's PPR setting), export
each position: **QB, RB, WR, TE, K, DST and FLX**.

**Don't rename these.** The tool reads the week and position from FantasyPros' own file
names:

```
FantasyPros_2026_Week_9_QB_Rankings.csv
FantasyPros_2026_Week_9_RB_Rankings.csv
...
FantasyPros_2026_Week_9_FLX_Rankings.csv
```

If your browser adds ` (1)` because you downloaded a position twice, delete the older
copy, so there's one file per position.

What the weekly export is used for, and what it isn't:

- The `PROJ. FPTS` column is shown beside each starter as **FP** (a second opinion, in
  generic scoring).
- **Lineups do not follow it.** Through week 5 its matchup adjustment never beat the
  plain projection: 5.96 vs 5.91 average error over 713 player-weeks in one league, and
  6.54 vs 6.49 over 693 in another. So it's switched off (`weekly.APPLY_MATCHUP`). Run
  `./ff calibrate <slug> --through N` to re-test it on your own leagues.
- The `START/SIT` and `MATCHUP` star columns carry no information beyond rank, and are
  ignored on purpose.
- If the export is older than a player's latest news (say it priced an injury he has
  since been cleared from), the board tags that player's FP number as stale.

### 3. Rest-of-season rankings (for trades) → `Week N/Rest of Season/`

Export FantasyPros' **rest-of-season** rankings, all positions
(`FantasyPros_2026_Ros_ALL_Rankings.csv`), into a `Rest of Season` folder inside the week.
It answers the question trades ask, "who's worth more from today on", which neither the
weekly rank nor the August board does. Its playoff strength-of-schedule column matters for
trades and playoff pushes.

### 4. ESPN leagues only: three pastes

ESPN gives the tool nothing automatically, so you copy pages as **text**. Text beats a
screenshot: an AI reading a cropped image can misread a name, but text can't be misread
that way.

| What | How | Where |
|---|---|---|
| **League Rosters** (every team) | ESPN → League → **League Rosters**. Select all (⌘A / Ctrl-A), copy, paste into a text file | `Weekly Rankings/Week N/ESPN League Rosters.txt`, then run `./ff espn-rosters <slug> "<that file>"` |
| **Free agents** | ESPN → Players → Add Players. Select all, copy, paste | `leagues/rosters/<slug>-freeagents.txt` |
| **Recent activity** (optional) | ESPN → League → Recent Activity. Select all, copy, paste | `leagues/rosters/<slug>-activity.txt` |

`espn-rosters` refuses a paste that doesn't contain every team. A player missing from the
file counts as a free agent, so a partial copy would "free" whole rosters. It prints the
league's adds and drops since last time and checks your team against your roster file.

Then **update `leagues/rosters/<slug>.txt` yourself** after each move, and only after it
**processes**. A submitted waiver claim isn't a move yet: it can fail or be outbid. Every
board prints how old that file is, because a stale roster produces a confident lineup for
a team you no longer have.

Free agents and waiver players are different: ESPN marks free agents `FA` (add now) and
waiver players `WA` (a claim that processes later). The tool keeps them apart.

### 5. Run the week

```bash
./ff week <slug> --week 9 --all
```

Or tell your AI assistant "rankings are in, set my lineups". It knows to run this for each
league, separately. See `docs/weekly-cycle.md` for how to read the output.

If you started a player in a game that already kicked off on ESPN, say so:
`--started "Surname"`. ESPN doesn't report lineup slots, so locked players are assumed
benched unless you correct it.

---

## Keeping it tidy

- One `Week N` folder per week, never reused. Old weeks are what `calibrate` scores
  against, and they're the record of what you knew when.
- Never edit an export by hand. If one is wrong, re-export it.
- Keep personal files out of these folders. They're gitignored, but an AI assistant
  will read whatever it finds there.
