# Hackathon submission notes

Sarvam Year-End Hackathon, 25–30 December 2026.
Final submission details are shared on Discord before the hackathon ends.
The update form on sarvam.ai is only for leaderboard points.

## Project

| Field | Value |
|---|---|
| Name | pocketSaathi |
| One-liner | A personal AI assistant that does the work, in English, Hindi, Telugu or Tamil. |
| Track | Open Initiative (personal agent). Switch if a closer New Year resolution track is listed on the form. |
| Live URL | https://35-187-241-106.sslip.io |
| Repo | https://github.com/Indraneel99/pocketSaathi |
| Backup video | [`docs/demo/pocketsaathi-demo.mp4`](demo/pocketsaathi-demo.mp4) |
| Demo script | [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md) |

## Problem

Personal agents such as Instinct and Meta Muse can read mail, use a computer and ask before acting, but they are closed products and weak on Indian languages. pocketSaathi is a small open version of that flow, built only on Sarvam models.

## What to show

1. Sign in with Google on the live URL.
2. Ask, in any of the four languages, what is important in `pocketSaathi demo:` mail.
3. Reply to Priya and approve the draft on the card.
4. Ask in Tamil for the first three Travel books on books.toscrape.com and watch the computer.
5. Open Jobs memories, then `/demo` to show every Sarvam model in one request.

Google OAuth is in Testing mode. Add each judge as a test user before they sign in. Consent currently names `sslip.io` because that is the public host.

## Sarvam products

- `sarvam-105b`: dispatcher, browser agent, folder router, memory extractor, email triage, briefings, approval summaries
- `saaras:v4`: voice notes
- `bulbul:v4-flash`: spoken replies and briefings
- `embeddinggemma-2`: memory and email-index vectors
- Text LID: language detection for typed messages

## Known limitations

- Text-only browser observation; IRCTC-style date pickers need take-over.
- Testing-mode Google consent expires after 7 days.
- No payments, credential vault or messaging channels.
- One VM, a few concurrent users.

## Form checklist

Fill this when Discord posts the final form. Use the same Luma email as registration.

- [ ] Team name and members
- [ ] Track
- [ ] Problem statement (above)
- [ ] Live URL
- [ ] Public GitHub repo
- [ ] Demo video link
- [ ] Sarvam products used

Leaderboard update form (progress points, not the final submission):
https://www.sarvam.ai/year-end-hackathon
