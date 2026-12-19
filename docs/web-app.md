# The web app — first run

**Easiest way:** double-click **Start Draft Board.command**. It checks everything, starts
the app and opens it in your browser. Double-click **Stop Draft Board.command** when done.

macOS may say the file is from an unidentified developer the first time. Right-click it →
**Open** → **Open**. You only do that once.

You need **Docker Desktop** installed first (free): https://www.docker.com/products/docker-desktop/
Install it, open it, and wait for the whale icon in your menu bar to stop animating.

If you'd rather use a terminal:

```bash
docker compose up -d      # http://localhost:8080
```

No API keys. Nothing to sign up for.

## 1. Add your league

**Sleeper** — Setup → *+ Add league* → paste your league URL and your username. Scoring,
roster slots, team count, draft id and your draft slot are all read live. Nothing to type.

**ESPN / Yahoo / anything else** — Setup → *+ Add league* → *Enter scoring by hand*. Pick
a reception preset, then set the rules that actually decide a draft: passing TD 4 or 6,
interception -1/-2/-3, TE premium, per-first-down bonuses. Boards built this way carry a
banner saying the scoring was typed, not read — check it against your league settings.

## 2. Draft

- **Sleeper**: paste the draft URL. Picks are polled automatically.
- **ESPN**: pick *Copy mode*, then run `./clipwatch` in a terminal. Copy the picks feed
  from the draft room and the board updates itself. You can also just paste into the page.

## 3. Optional: your own rankings

Sources → *Import ranking*. Adds tiers and the expert-disagreement spread. The board works
without them.

## During the draft, read in this order

1. **Am I on the clock?** The banner turns green and says YOUR PICK.
2. **What do I still need?** The chips next to it are unfilled starting slots.
3. **Take** — the top suggestion, with the reason it was chosen. Quote the reason to
   yourself; it is not just the highest number.
4. **Cost of waiting** — per position, what you lose by not taking it now. A steep number
   is the argument for taking that position this pick.
5. **Scarcity** — positions with a nearly-empty tier, and runs happening right now.

## What the columns mean

`VOR` is the number that matters — projected points under **your** league's scoring, minus
what a replacement starter at that position gives you. It is why a 300-point QB and a
300-point RB are not the same asset. `UP` is a ceiling/youth score used for bench picks
only. `SPRD` is how much your ranking sources disagree, which is a better reason to look
hard at a player than any consensus number.
