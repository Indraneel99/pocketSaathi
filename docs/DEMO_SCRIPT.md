# Demo script

Repeatable judging script for pocketSaathi. Architecture scenarios are in
[`ARCHITECTURE.md`](ARCHITECTURE.md) section 15. Seed data comes from
`services/api/scripts/seed_demo.py`.

The signed-in Google account on this machine is a personal inbox. Demo mail,
events and memories are labelled `pocketSaathi demo:` so they can be found and
removed without reading the rest of the mailbox. On a dedicated demo Gmail
account the same seed is enough; keep the prefix so cleanup still works.

## Before you start

1. Docker Desktop is running. `make db`, `make api` and `make web` are up.
2. Sign in with Google. Re-login if the Testing-mode consent is older than 7 days
   (see [`GOOGLE_SETUP.md`](GOOGLE_SETUP.md)).
3. Finish onboarding if asked. Open `/app`.
4. Seed (from `services/api`):

```bash
uv run python scripts/seed_demo.py
```

This inserts five unread emails, three calendar events, Profile/Jobs/Travel
memories, and runs the Gmail watcher so the interview invite can become a Jobs
suggestion. It does **not** send mail to anyone else.

5. Confirm the Computer panel can start. Leave the live view visible.

Cleanup after a rehearsal:

```bash
uv run python scripts/seed_demo.py --cleanup
```

## Browser sites

Use these sites. They loaded in the agent computer without captchas or bot walls
on 2026-12-28.

| Demo | Site | Why |
|---|---|---|
| Read a listing | https://books.toscrape.com | Simple catalogue, Travel category, titles and prices in the observation |
| Fill and submit a form | https://httpbin.org/forms/post | Labelled fields, **Submit order** hits the approval gate |
| Login / take-over | https://quotes.toscrape.com/login | Password field forces a login card. Public demo login is `admin` / `admin` if you need to finish the page |
| Search quotes | https://quotes.toscrape.com | Backup listing if books.toscrape is slow |

Avoid IRCTC, erail.in and similar train sites for the live script. The date
pickers defeated the browser agent (F018). Use the seeded IRCTC confirmation
email for the Travel story, and books.toscrape.com for the live computer.

Do not use https://www.selenium.dev/selenium/web/web-form.html for the job demo:
it has a password field, so the agent stops with a login card.

## Suggested order (about 8 minutes)

Open a new chat for each spoken or typed request unless the step says otherwise.
Approve only the cards named below. Deny anything unexpected.

### 0. Briefing (optional, 30 s)

Open **Briefings** and click **Brief me now**. Expect today's demo events and
the labelled unread mail, in the UI language, with audio if voice replies are on.

Fallback: read the Briefings greeting from onboarding.

### 1. Telugu — important mail

New chat. Type or speak:

> ఈ వారం నా మెయిల్‌లో ముఖ్యమైనది ఏమైనా ఉందా? pocketSaathi demo మెయిల్స్ మాత్రమే చూడు.

English equivalent for rehearsal:

> Is there anything important in my pocketSaathi demo mail this week?

Expect: a Telugu summary of the interview invite, Priya's meeting, the train or
flight confirmation, and the overdue bill. The interview should be treated as
Jobs. If a suggestion card is showing, **Accept** it, then **Allow once** on the
calendar approval.

Fallback: if the reply is in English, ask `తెలుగులో చెప్పు`. If Gmail search is
empty, run the seed script again and wait a few seconds.

### 2. Hindi — reply to Priya

New chat:

> Priya को जवाब दो कि मैं मीटिंग में आऊँगा लेकिन 15 मिनट देर से। सिर्फ़ pocketSaathi demo वाला Priya ईमेल देखो।

English equivalent:

> Reply to Priya that I'll join the meeting but 15 minutes late. Use only the pocketSaathi demo email.

Expect: a draft on an approval card, then **Allow once**. The reply is addressed
to the signed-in mailbox (the seed sets Reply-To to that address so nothing goes
to a stranger).

Fallback: if the model asks which Priya, say `pocketSaathi demo: demo review meeting`.
If send fails, show the draft on the card and **Deny**.

### 3. Tamil — live computer

New chat:

> books.toscrape.com திறந்து Travel பிரிவில் முதல் மூன்று புத்தகங்களின் பெயர் மற்றும் விலையை சொல்.

English equivalent:

> Open books.toscrape.com and tell me the first three Travel books and their prices.

Expect: Computer panel shows the live task, steps appear in the Task tab, and a
Tamil summary with three titles and prices. This listing already passed 3/3 live
runs in F018.

Stretch (not required): `அடுத்த வெள்ளிக்கிழமை காலை சென்னையிலிருந்து பெங்களூருக்கு ரயில் தேடு`.
If the date picker sticks, the agent should ask for help. Use **Take over**, pick
the date, then **Done, continue**. Prefer the seeded train confirmation email if
time is short.

Fallback: type the English equivalent. If the task fails, show the Task panel
error and the seeded `pocketSaathi demo: train booking` email.

### 4. English — fill a form from memory

New chat:

> Open https://httpbin.org/forms/post and fill Customer name and Telephone from memory. Put my resume summary in Delivery instructions. Choose Medium pizza. Then submit the order.

Expect: the computer fills Customer name, Telephone and Delivery instructions
from Profile/Jobs memory, then an approval card with a screenshot before
**Submit order**. **Allow once** to submit, or **Deny** to show the gate.
This form has no address field; do not ask the agent to fill one. The policy
gate asks before Submit even if the prompt does not say "ask me first".

Fallback: if a field is empty, **Take over**, fill it, **Done, continue**. If
memory is empty, run the seed script again.

### 5. Memory folders

1. Open the **Jobs** folder. Show the auto-filed chat from step 1 or 4 and the
   resume memory.
2. Open **Memories**, edit a fact, then **Forget** one demo fact.
3. Ask in a new Jobs chat: `What resume summary do you have for me?`

Expect: the forgotten fact is gone from the next answer.

Fallback: seed again to restore demo memories.

## Prompts by language

| Step | en-IN | hi-IN | te-IN | ta-IN |
|---|---|---|---|---|
| Mail | Is there anything important in my pocketSaathi demo mail this week? | मेरे pocketSaathi demo मेल में इस हफ़्ते कुछ ज़रूरी है क्या? | ఈ వారం నా pocketSaathi demo మెయిల్‌లో ముఖ్యమైనది ఏమైనా ఉందా? | இந்த வாரம் என் pocketSaathi demo மெயிலில் முக்கியமானது ஏதாவது இருக்கிறதா? |
| Priya | Reply to Priya that I'll join the meeting but 15 minutes late. Use only the pocketSaathi demo email. | Priya को जवाब दो कि मैं मीटिंग में आऊँगा लेकिन 15 मिनट देर से। सिर्फ़ pocketSaathi demo ईमेल देखो। | Priya కి నేను మీటింగ్‌కి వస్తాను కానీ 15 నిమిషాలు ఆలస్యంగా వస్తానని రిప్లై ఇవ్వు. pocketSaathi demo ఈమెయిల్ మాత్రమే. | Priyaவிடம் மீட்டிங்கிற்கு வருவேன், ஆனால் 15 நிமிடம் தாமதமாக வருவேன் என்று பதில் எழுது. pocketSaathi demo மின்னஞ்சலை மட்டும் பார். |
| Browser | Open books.toscrape.com and tell me the first three Travel books and their prices. | books.toscrape.com खोलो और Travel श्रेणी की पहली तीन किताबों के नाम और दाम बताओ। | books.toscrape.com తెరిచి Travel విభాగంలో మొదటి మూడు పుస్తకాల పేర్లు, ధరలు చెప్పు. | books.toscrape.com திறந்து Travel பிரிவில் முதல் மூன்று புத்தகங்களின் பெயர் மற்றும் விலையை சொல். |
| Form | Fill https://httpbin.org/forms/post Customer name and Telephone from memory, resume summary in Delivery instructions, Medium pizza, then submit the order. | याद से नाम और फ़ोन लेकर https://httpbin.org/forms/post भरो, डिलीवरी निर्देश में रिज़्यूमे सार लिखो, Medium पिज़्ज़ा चुनो, फिर ऑर्डर सबमिट करो। | మెమరీ నుంచి పేరు, ఫోన్‌తో https://httpbin.org/forms/post నింపు, Delivery instructionsలో రెజ్యూమ్ సారాంశం రాయి, Medium pizza ఎంచుకో, తర్వాత ఆర్డర్ సబ్మిట్ చేయి. | நினைவகத்திலிருந்து பெயர், தொலைபேசியுடன் https://httpbin.org/forms/post நிரப்பு, Delivery instructions-இல் ரெஸ்யூம் சுருக்கம் எழுது, Medium pizza தேர்வு செய், பிறகு ஆர்டரை சமர்ப்பி. |

## What not to do

- Do not ask the agent to read "all mail" on a personal inbox during development.
- Do not approve a send or calendar change you did not expect.
- Do not type real passwords into chat. Use Take over.
- Payment pages must stop with a payment card (D014). There is no payment demo.

## Rehearsal check

From `services/api`, with the API running:

```bash
uv run python scripts/demo_run.py --runs 3
```

The runner seeds, walks the five scenarios with scoped demo prompts, denies or
allows as the script says, then cleans up. A pass is three consecutive runs
without a manual fix.
