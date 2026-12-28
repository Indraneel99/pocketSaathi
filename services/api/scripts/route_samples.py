"""Live check of the folder router on 10 first messages across 4 languages (F022).

Run: cd services/api && uv run python scripts/route_samples.py
"""

import asyncio
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.memory.folders import DEFAULT_FOLDERS  # noqa: E402
from app.memory.router import classify_first_message  # noqa: E402
from app.models import Folder  # noqa: E402

SAMPLES: list[tuple[str, str, str]] = [
    ("en-IN", "Find a train from Chennai to Bengaluru next Friday morning", "Travel"),
    ("hi-IN", "मेरा बिजली का बिल कितना आया है?", "Finance"),
    ("te-IN", "రేపు ఇంటర్వ్యూ కోసం నా రెజ్యూమ్ అప్‌డేట్ చేయాలి", "Jobs"),
    ("ta-IN", "நாளை காலை 10 மணிக்கு டாக்டர் அப்பாயிண்ட்மெண்ட் இருக்கிறது", "Health"),
    ("en-IN", "What's on my calendar with the team this week?", "Work"),
    ("hi-IN", "याद रखो, मेरा पिन कोड 500081 है", "Profile"),
    ("te-IN", "అమెజాన్ నుండి నా ఆర్డర్ ఎప్పుడు డెలివరీ అవుతుంది?", "Shopping"),
    ("ta-IN", "அடுத்த வாரம் அம்மாவின் பிறந்தநாள்", "Personal"),
    ("en-IN", "kal office meeting 3 baje hai, calendar mein daal do", "Work"),
    ("hi-IN", "गोवा के लिए फ्लाइट बुक करनी है", "Travel"),
]


async def main() -> int:
    user_id = uuid.uuid4()
    folders = [
        Folder(user_id=user_id, name=name, icon=icon, is_default=True) for name, icon in DEFAULT_FOLDERS
    ]
    correct = 0
    print(f"{'lang':6} {'expected':10} {'got':10} title / message")
    for lang, text, expected in SAMPLES:
        decision = await classify_first_message(folders, text)
        got = decision.new_folder_name if decision.is_new_folder else decision.folder
        ok = (got or "").lower() == expected.lower()
        correct += int(ok)
        mark = "ok" if ok else "MISS"
        print(f"{lang:6} {expected:10} {got or '-':10} [{mark}] {decision.chat_title!r} | {text}")
    print(f"\n{correct}/{len(SAMPLES)} matched the expected folder")
    return 0 if correct >= 8 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
