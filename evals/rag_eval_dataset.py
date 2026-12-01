"""Synthetic retrieval-eval dataset for Dante's memory store.

Built to data-designer's dataset contract (one row per case, columns kept:
query / expected / topic / turn) as plain data, so tests_rag_eval.py can
score recall@k today. The NeMo data-designer CLI that would *generate and
scale* this file needs Python >= 3.11 and `data-designer` installed — until
then this is the hand-seeded version of the same dataset.

Each case is one memory turn Dante stored in the past, plus the later query
that should retrieve it. `expected` is the fragment that must come back.
"""

CASES = [
    # --- work / projects ---
    {"query": "when is my dubai pitch event",
     "expected": "Dubai for one of the bigger pitch events",
     "topic": "projects",
     "turn": "user: I'm planning to head for Dubai for one of the bigger "
             "pitch events so I can get real investors."},
    {"query": "what startup am I building",
     "expected": "got an award for pitching the idea",
     "topic": "projects",
     "turn": "user: I already started making my own startup and got an "
             "award for pitching the idea."},
    {"query": "hackathon plans this month",
     "expected": "making hackathons and do impossible dreams",
     "topic": "projects",
     "turn": "user: right now I'm working on building and making hackathons "
             "and do impossible dreams I never thought before."},
    {"query": "am I preparing for college",
     "expected": "student who is preparing for college",
     "topic": "projects",
     "turn": "user: I'm also a student who is preparing for college."},
    # --- standing rules / preferences ---
    {"query": "order of my morning briefing",
     "expected": "cricket scores before stock updates",
     "topic": "rules",
     "turn": "user: remember always give me cricket scores before stock "
             "updates in the morning"},
    {"query": "do you email me at night",
     "expected": "never email me after 10pm",
     "topic": "rules",
     "turn": "user: never email me after 10pm, I'm asleep"},
    {"query": "what name do you call me",
     "expected": "call me Rishi",
     "topic": "rules",
     "turn": "user: call me Rishi, not master in front of people"},
    # --- people / facts ---
    {"query": "my sister's name",
     "expected": "sister Ananya is at IIT",
     "topic": "people",
     "turn": "user: my sister Ananya is at IIT doing mechanical"},
    {"query": "where does my dad work",
     "expected": "dad works at Siemens in Bangalore",
     "topic": "people",
     "turn": "user: my dad works at Siemens in Bangalore"},
    {"query": "when is my birthday",
     "expected": "birthday is on 14th March",
     "topic": "people",
     "turn": "user: my birthday is on 14th March, remind me two weeks before"},
    # --- events already handled ---
    {"query": "who won in las vegas f1",
     "expected": "Perez grabbed the win at the Heineken",
     "topic": "events",
     "turn": "assistant: Sergio Perez grabbed the win at the Heineken Las "
             "Vegas Grand Prix."},
    {"query": "what happened in the stock market update",
     "expected": "S&P 500 is down a massive",
     "topic": "events",
     "turn": "assistant: stock market update — the S&P 500 is down a "
             "massive -8.61% today, Nikkei 225 down -5.41%."},
    {"query": "did you open example.com for me",
     "expected": "domain is for use in documentation examples",
     "topic": "events",
     "turn": "assistant: example.com says the domain is for use in "
             "documentation examples without needing permission."},
    # --- tooling / config facts ---
    {"query": "how do you control my mac",
     "expected": "Gunslinger fires Playwright browser automation",
     "topic": "capabilities",
     "turn": "assistant: Gunslinger fires Playwright browser automation and "
             "controls your Mac."},
    {"query": "which model runs devil trigger",
     "expected": "Devil Trigger swaps to the heavy model",
     "topic": "capabilities",
     "turn": "assistant: Devil Trigger swaps to the heavy model, banter runs "
             "on the fast nitro model."},
    {"query": "what calendar events did you list",
     "expected": "Google Calendar sync authorized",
     "topic": "capabilities",
     "turn": "assistant: Google Calendar sync is authorized and I listed "
             "next week's events."},
]

# Same-topic noise seeded next to every case so retrieval has to discriminate.
DISTRACTORS = [
    "user: open example.com and tell me what the page says",
    "assistant: weather looks clear, around 22 degrees all week",
    "user: play some music from my playlist",
    "assistant: (chuckle) sure, next?",
    "user: what's the capital of france",
    "assistant: Paris, obviously. Next challenge?",
    "user: check my youtube analytics",
    "assistant: views are up 12% week over week",
    "user: remind me to water the plants",
    "assistant: plants watered, sir. Once a week on Sundays",
    "user: how long will the delivery take",
    "assistant: delivery shows two days, arriving Thursday",
]
