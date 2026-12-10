"""Deterministic Bangla story composer (the offline provider).

Why this exists: the pipeline must work with no API key and no network. This
module is a real authoring engine, not a stub. It builds a *structured beat
sheet* (characters, environments, ordered beats with narration and dialogue),
and the same beat sheet is used to render both the prose story and the
production script. That is what keeps story, script and shots consistent.

When GEMINI_API_KEY is configured, engines prefer the LLM and use this module
only as a fallback.
"""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from typing import Any

from ..schemas import StoryRequest

# --------------------------------------------------------------------------
# Name and setting banks
# --------------------------------------------------------------------------
VILLAGES = ["শিবপুর", "রামনগর", "চাঁদপুর", "বেলতলা", "মধুপুর", "নরেন্দ্রপুর", "কল্যাণপুর", "সোনাপুর"]
HERO_NAMES = ["গোপাল", "শ্যামল", "রতন", "বাঁশরি", "টেংরা", "চতুর", "হীরু", "কালু"]
FOIL_NAMES = ["ভজু", "গদাই", "নেপাল", "কানাই", "হরু", "মুকুন্দ"]
ELDER_NAMES = ["মোড়লমশাই", "গ্রাম্য মোড়ল", "পঞ্চায়েতের মোড়ল"]
ANTAGONIST = {
    "folk_comedy": ("জমিদার হরিশচন্দ্র", "CHAR_LANDLORD"),
    "moral": ("মহাজন কুণ্ডু", "CHAR_MERCHANT"),
    "adventure": ("নৌকার মাঝি বদন", "CHAR_BOATMAN"),
    "mystery": ("গোমস্তা নবীন", "CHAR_STEWARD"),
}
WIFE_NAMES = ["সরলা", "গীতা", "কাজল", "বিন্দু"]
CHILD_NAMES = ["টুকু", "খোকা", "মিঠু", "রাজু"]

# English transliterations used in production prompts and file names.
EN_NAMES = {
    "গোপাল": "Gopal", "শ্যামল": "Shyamol", "রতন": "Ratan", "বাঁশরি": "Banshi",
    "টেংরা": "Tengra", "চতুর": "Chotur", "হীরু": "Hiru", "কালু": "Kalu",
    "ভজু": "Bhoju", "গদাই": "Godai", "নেপাল": "Nepal", "কানাই": "Kanai",
    "হরু": "Haru", "মুকুন্দ": "Mukundo",
    "মোড়লমশাই": "Village Elder", "গ্রাম্য মোড়ল": "Village Headman",
    "পঞ্চায়েতের মোড়ল": "Council Elder",
    "সরলা": "Sarola", "গীতা": "Gita", "কাজল": "Kajol", "বিন্দু": "Bindu",
    "টুকু": "Tuku", "খোকা": "Khoka", "মিঠু": "Mithu", "রাজু": "Raju",
    "জমিদার হরিশচন্দ্র": "Landlord Harishchandra", "মহাজন কুণ্ডু": "Merchant Kundu",
    "নৌকার মাঝি বদন": "Boatman Badan", "গোমস্তা নবীন": "Steward Nabin",
}


@dataclass
class Beat:
    kind: str
    title_bn: str
    env: str
    time_of_day: str
    roles: list[str]
    camera: tuple[str, str]
    action: str
    visual: str
    narration_bn: str
    dialogue: list[tuple[str, str, str]] = field(default_factory=list)
    sfx: list[str] = field(default_factory=list)
    seconds: float = 18.0
    optional: bool = False
    shot_count: int = 3


@dataclass
class Plan:
    title: str
    synopsis: str
    genre: str
    village: str
    characters: list[dict[str, Any]]
    environments: list[dict[str, Any]]
    beats: list[Beat]
    moral: str
    youtube_description: str
    opening_hook: str
    main_conflict: str
    climax: str
    ending: str
    names: dict[str, str] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Character and environment factories
# --------------------------------------------------------------------------
def _char(role: str, name_bn: str, **kw: Any) -> dict[str, Any]:
    base = {
        "role": role,
        "name": EN_NAMES.get(name_bn, name_bn),
        "name_bn": name_bn,
        "voice": "male",
        "age": "mid twenties",
        "height": "average height",
        "body": "lean, agile build",
        "face": "open friendly face, bright expressive eyes, small smile lines",
        "hair": "short black hair",
        "skin": "warm medium brown skin",
        "palette": "white, leaf green, terracotta",
        "outfit": "simple off-white cotton kurta with a thin green border, folded dhoti, bare feet",
        "accessories": "small cloth shoulder bag, wooden walking stick",
        "personality": "quick-witted, warm, never cruel",
        "negative": "no modern clothing, no sunglasses, no branded items, no beard unless specified",
    }
    base.update(kw)
    return base


def _build_characters(req: StoryRequest, rng: random.Random, village: str) -> list[dict[str, Any]]:
    """Full six-role roster. Callers narrow it down to the roles actually used."""
    hero = rng.choice(HERO_NAMES)
    foil = rng.choice(FOIL_NAMES)
    wife = rng.choice(WIFE_NAMES)
    child = rng.choice(CHILD_NAMES)
    ant_name, _ant_key = ANTAGONIST.get(req.genre, ANTAGONIST["folk_comedy"])

    chars = [
        _char(
            "HERO", hero,
            personality="sharp village wit, kind heart, speaks softly and wins with logic",
        ),
        _char(
            "ANTAGONIST", ant_name,
            voice="male",
            age="late fifties",
            body="heavy-set, broad shoulders, imposing posture",
            face="round fleshy face, thick curled moustache, narrowed calculating eyes",
            hair="grey hair combed back, receding hairline",
            skin="light brown skin",
            palette="deep maroon, gold trim, ivory",
            outfit="rich maroon silk kurta with gold buttons, gold-bordered shawl, silver-tipped cane",
            accessories="gold rings, silver cane, embroidered cap",
            personality="proud, greedy, easily flattered, hates losing face in public",
            negative="no crown, no modern suit, no sunglasses",
        ),
        _char(
            "FOIL", foil,
            age="early thirties",
            body="stocky, strong build",
            face="wide grin, thick eyebrows, small eyes",
            hair="messy black hair",
            outfit="faded blue kurta, checked lungi, bare feet",
            accessories="red cotton gamchha towel on the shoulder",
            personality="loyal friend, loud, panics first and laughs last",
        ),
        _char(
            "ELDER", rng.choice(ELDER_NAMES),
            voice="male",
            age="seventies",
            body="thin, slightly stooped",
            face="deeply lined face, white stubble, kind tired eyes",
            hair="short white hair",
            skin="dark brown weathered skin",
            outfit="plain white dhoti and shawl, wooden staff",
            accessories="wooden staff, reading spectacles",
            personality="village elder, measured, respected",
        ),
        _char(
            "WIFE", wife,
            voice="female",
            age="mid twenties",
            body="slim, upright posture",
            face="calm oval face, large expressive eyes, red bindi",
            hair="long black hair tied in a low bun",
            outfit="deep red cotton saree with green border, conch shell bangles",
            accessories="small nose stud, iron bangle",
            personality="practical, sharp-tongued, the hero's reality check",
        ),
        _char(
            "CHILD", child,
            voice="child",
            age="eight years old",
            body="small and quick",
            face="round cheeks, huge curious eyes, missing front tooth",
            hair="short cropped black hair",
            outfit="small yellow kurta, shorts, bare feet",
            personality="curious, fearless, asks the question adults avoid",
        ),
    ]
    # Keep a stable priority order: hero, antagonist, foil, elder, wife, child.
    order = {"HERO": 0, "ANTAGONIST": 1, "FOIL": 2, "ELDER": 3, "WIFE": 4, "CHILD": 5}
    chars.sort(key=lambda c: order.get(c["role"], 9))
    return chars


def _build_environments(village: str) -> list[dict[str, Any]]:
    return [
        {
            "env_key": "ENV_VILLAGE_ROAD",
            "name": "Village road, dawn",
            "name_bn": f"{village} গ্রামের মাটির পথ",
            "description": "A narrow mud road winding between mud houses with thatched roofs, banana and mango trees, a pond glinting in the early light.",
            "architecture": "single-storey mud houses, bamboo fences, low thatched roofs, open courtyards",
            "lighting": ["dawn", "morning"],
            "props": ["wooden cart", "clay water pots", "drying chillies", "cow tethered to a post"],
            "palette": "warm ochre mud, deep green foliage, pale gold sky",
            "continuity": "Same pond on the left, same banyan tree at the far bend in every scene.",
        },
        {
            "env_key": "ENV_BAZAAR",
            "name": "Village market",
            "name_bn": "গ্রামের বাজার",
            "description": "An open-air village market with bamboo stalls, hanging bananas, clay pots, spice sacks and a crowd of villagers.",
            "architecture": "bamboo and tarpaulin stalls, open square, temple steps at one end",
            "lighting": ["morning", "noon"],
            "props": ["jute sacks of rice", "brass scales", "clay pots", "wooden benches", "hanging gourds"],
            "palette": "saffron, jute brown, dusty green",
            "continuity": "The large banyan tree stands at the north end of the square in all market scenes.",
        },
        {
            "env_key": "ENV_COURTYARD",
            "name": "Village courtyard",
            "name_bn": "উঠোন",
            "description": "A swept clay courtyard in front of a mud house, tulsi plant in a clay pot, clothesline, cooking hearth.",
            "architecture": "mud walls, low veranda, thatched overhang",
            "lighting": ["morning", "evening"],
            "props": ["tulsi pot", "grinding stone", "clay stove", "rope cot", "brass water pot"],
            "palette": "red clay, turmeric yellow, soot black",
            "continuity": "Tulsi pot always on the right of the doorway.",
        },
        {
            "env_key": "ENV_LANDLORD_HOUSE",
            "name": "Landlord's mansion",
            "name_bn": "জমিদারবাড়ি",
            "description": "A two-storey brick mansion with arched verandas, carved wooden doors, brass lamps and a wide stone stair.",
            "architecture": "colonial-era Bengali zamindar house, thick columns, arched corridors, inner courtyard",
            "lighting": ["morning", "afternoon"],
            "props": ["brass oil lamps", "carved chest", "hookah", "framed portraits", "stone steps"],
            "palette": "deep maroon, ivory, tarnished gold",
            "continuity": "Six stone steps at the entrance, always counted the same way.",
        },
        {
            "env_key": "ENV_RIVERBANK",
            "name": "Riverbank",
            "name_bn": "নদীর ঘাট",
            "description": "A wide slow river at golden hour, wooden boats moored at a bamboo jetty, steps down to the water.",
            "architecture": "bamboo jetty, brick ghat steps, thatched boat sheds",
            "lighting": ["sunset", "evening"],
            "props": ["wooden boats", "fishing nets", "earthen pots", "rope coils"],
            "palette": "amber water, teal shadow, burnt sienna",
            "continuity": "Single large banyan on the far bank visible in every river shot.",
        },
        {
            "env_key": "ENV_PADDY",
            "name": "Paddy field",
            "name_bn": "ধানখেত",
            "description": "Terraced green paddy fields with a narrow mud ridge path, egrets, distant palms.",
            "architecture": "open agricultural land, low mud ridges, small straw watch hut",
            "lighting": ["morning", "noon", "sunset"],
            "props": ["straw watch hut", "bamboo basket", "sickle", "clay pitcher"],
            "palette": "emerald green, straw gold, sky blue",
            "continuity": "The lone palm tree sits on the horizon left of frame.",
        },
    ]


# --------------------------------------------------------------------------
# Beat libraries
# --------------------------------------------------------------------------
def _folk_comedy_beats(ctx: dict[str, str], rng: random.Random) -> list[Beat]:
    v, hero, ant = ctx["village"], ctx["HERO"], ctx["ANTAGONIST"]
    foil, elder, wife = ctx["FOIL"], ctx["ELDER"], ctx["WIFE"]

    openings = [
        Beat(
            kind="establish", title_bn=f"{v} গ্রামের সকাল", env="ENV_VILLAGE_ROAD", time_of_day="dawn",
            roles=["HERO", "ELDER"], camera=("establishing", "slow_dolly_in"), seconds=16, shot_count=3,
            action="The hero walks along the village road at sunrise, greeting an old man watering a tulsi plant.",
            visual="Golden dawn haze over mud houses, banana leaves catching light, chickens scattering, a young man with a wooden staff walking toward camera.",
            narration_bn=f"ভোরের আলো ফুটতেই {v} গ্রামের মাটির পথে হেঁটে যাচ্ছে {hero}। হাতে লাঠি, মুখে হাসি। গ্রামের সবাই জানে, এই ছেলের বুদ্ধির কাছে বড় বড় মানুষও হার মানে।",
            dialogue=[("ELDER", f"এই {hero}, এত সকালে কোথায় যাচ্ছিস?", "warm")],
            sfx=["birds", "morning_ambience", "rooster"],
        ),
        Beat(
            kind="establish", title_bn="উঠোনের সকাল", env="ENV_COURTYARD", time_of_day="morning",
            roles=["HERO", "WIFE"], camera=("medium", "static"), seconds=15, shot_count=2,
            action="The hero's wife hands him a wrapped meal while he ties his shoulder bag, teasing him about his schemes.",
            visual="Swept clay courtyard, steam rising from a clay stove, a woman in a red saree handing over a cloth-wrapped bundle.",
            narration_bn=f"সকালবেলা {hero}-এর উঠোনে কাণ্ড। বউ ঠাকরুন খাবার বেঁধে দিচ্ছেন, আর {hero} লাঠি খুঁজছে।",
            dialogue=[
                ("WIFE", "আবার কী নতুন ফন্দি এঁটেছ? চোখ দেখেই বোঝা যাচ্ছে।", "playful"),
                ("HERO", "ফন্দি নয় গো, বুদ্ধি। আজ বাজারে জমিদারের হুকুম শুনতে যাচ্ছি।", "amused"),
            ],
            sfx=["morning_ambience", "utensils"],
            optional=True,
        ),
    ]

    challenge = Beat(
        kind="challenge", title_bn="বাজারে জমিদারের ঘোষণা", env="ENV_BAZAAR", time_of_day="morning",
        roles=["ANTAGONIST", "HERO", "FOIL", "ELDER"], camera=("wide", "pan_right"), seconds=20, shot_count=3,
        action="The landlord stands on the temple steps above a market crowd and announces a three-question challenge with a cash prize and a grain penalty.",
        visual="Crowded village market, the landlord in maroon silk on stone steps, villagers looking up, the hero at the back of the crowd.",
        narration_bn=f"বাজারের মোড়ে জমিদারের লোক ঢোল পিটিয়ে ঘোষণা দিল — যে তিনটি প্রশ্নের উত্তর দিতে পারবে, সে পাবে একশো টাকা; না পারলে দিতে হবে দশ মণ ধান।",
        dialogue=[
            ("ANTAGONIST", "শোনো সবাই! আমার তিন প্রশ্নের উত্তর কেউ দিতে পারলে একশো টাকা পুরস্কার। না পারলে দশ মণ ধান জমা দিতে হবে।", "booming"),
            ("FOIL", "এটা তো ফাঁদ! গ্রামের কেউ পারবে না।", "worried"),
        ],
        sfx=["drum", "crowd_murmur", "market_ambience"],
    )

    failure = Beat(
        kind="failure", title_bn="প্রথম প্রতিদ্বন্দ্বীর পরাজয়", env="ENV_BAZAAR", time_of_day="morning",
        roles=["FOIL", "ANTAGONIST"], camera=("medium", "tracking"), seconds=16, shot_count=2,
        action="The village strongman steps up, sweats through the first question, and retreats in embarrassment while the crowd laughs.",
        visual="A stocky man wiping his forehead, the landlord leaning on his cane with a smug smile, villagers covering their mouths.",
        narration_bn="গ্রামের শক্তিমান কুস্তিগির প্রথমে এগিয়ে এল। প্রথম প্রশ্নেই তার মুখ ভার, দ্বিতীয় প্রশ্নে ঘাম, তৃতীয় প্রশ্নে সে সোজা পালাল।",
        dialogue=[
            ("FOIL", "আমি পারব না! এই প্রশ্ন মানুষের মাথার নয়।", "panicked"),
            ("ANTAGONIST", "হা হা হা! এই গ্রামে কি কোনো বুদ্ধিমান মানুষ নেই?", "mockery"),
        ],
        sfx=["crowd_laugh", "market_ambience"],
    )

    stepup = Beat(
        kind="step_up", title_bn="গোপাল এগিয়ে এল", env="ENV_BAZAAR", time_of_day="morning",
        roles=["HERO", "ANTAGONIST", "FOIL"], camera=("medium_close", "dolly_out"), seconds=18, shot_count=3,
        action="The hero pushes through the crowd, bows politely to the landlord and states one condition before starting.",
        visual="The hero stepping forward out of the crowd, hand raised, the landlord looking down at him with narrowed eyes.",
        narration_bn=f"ভিড় ঠেলে সামনে এল {hero}। সে জমিদারকে প্রণাম করে বলল, 'ঠাকুরমশাই, আমাকে একবার চেষ্টা করতে দিন।'",
        dialogue=[
            ("HERO", "ঠাকুরমশাই, আমি চেষ্টা করতে চাই। শর্ত একটাই — আপনি হারলে টাকা নগদ, সবার সামনে।", "calm"),
            ("ANTAGONIST", "বেশ! তাহলে শুরু করি। কিন্তু হেরে পালিয়ো না।", "sneering"),
        ],
        sfx=["crowd_murmur"],
    )

    riddle_sets = [
        [
            ("প্রথম প্রশ্ন — এমন জিনিস বলো, যা সব জায়গায় আছে, কিন্তু কেউ ধরে রাখতে পারে না।",
             "বাতাস। বাতাস সব জায়গায় আছে, কিন্তু কেউ মুঠোয় বন্দি করতে পারে না।", "গোপন নয়, সহজ"),
            ("দ্বিতীয় প্রশ্ন — যার মুখ আছে, কিন্তু কথা বলতে পারে না।",
             "কলসি। গ্রামের প্রতিটি ঘরে কলসির মুখ আছে, কিন্তু কোনো কলসি কথা বলে না।", "সহজ"),
            ("তৃতীয় প্রশ্ন — এই মুঠো ভরা মাটির দাম কত?",
             "ঠাকুরমশাই, মাটির দাম নির্ভর করে হাতের উপর। আপনার মুঠোয় এটি জমিদারের মাটি, দাম এক পয়সা। কৃষকের হাতে এটি সোনার মতো, দাম একশো টাকা। মাটি এক, দাম আলাদা — কারণ হাত আলাদা।", "গভীর"),
        ],
        [
            ("প্রথম প্রশ্ন — এমন একটি জিনিসের নাম বলো, যা যত ভাগ করো তত বাড়ে।",
             "জ্ঞান। জ্ঞান যত বিলাও, তত বাড়ে।", "গোপন নয়"),
            ("দ্বিতীয় প্রশ্ন — যা আছে, কিন্তু দেখা যায় না, শুধু শোনা যায়।",
             "কণ্ঠস্বর। কথা শোনা যায়, কিন্তু দেখা যায় না।", "সহজ"),
            ("তৃতীয় প্রশ্ন — সকালে চার পা, দুপুরে দুই পা, সন্ধ্যায় তিন পা — কে?",
             "মানুষ। শৈশবে হামাগুড়ি, যৌবনে দুই পায়ে হাঁটা, বার্ধক্যে লাঠির সাহায্য।", "ধ্রুপদী"),
        ],
    ]

    riddles = rng.choice(riddle_sets)
    riddle_beats: list[Beat] = []
    for i, (question, answer, note) in enumerate(riddles, start=1):
        riddle_beats.append(
            Beat(
                kind=f"riddle_{i}", title_bn=f"প্রশ্ন {i}", env="ENV_BAZAAR", time_of_day="morning",
                roles=["ANTAGONIST", "HERO", "FOIL"], camera=("close_up", "slow_dolly_in"), seconds=18, shot_count=3,
                action="The landlord poses a riddle; the hero answers without hesitation while the crowd reacts.",
                visual="Tight framing on the landlord's face as he speaks, then on the hero's calm smile, villagers leaning in.",
                narration_bn=("জমিদার প্রশ্ন করলেন। " if i == 1 else "তারপর এল পরের প্রশ্ন। ") + f"{hero} এক মুহূর্তও ভাবল না।",
                dialogue=[
                    ("ANTAGONIST", question, "demanding"),
                    ("HERO", answer, "confident"),
                    ("FOIL", "ঠিক বলেছে! একেবারে ঠিক!", "excited"),
                ],
                sfx=["crowd_murmur", "crowd_cheer"],
            )
        )

    complication = rng.choice(["bribe", "sabotage"])
    if complication == "bribe":
        comp = Beat(
            kind="complication", title_bn="ঘুষের প্রস্তাব", env="ENV_LANDLORD_HOUSE", time_of_day="afternoon",
            roles=["ANTAGONIST", "HERO"], camera=("two_shot", "static"), seconds=17, shot_count=2,
            action="Alone in the mansion corridor, the landlord offers the hero money to lose on purpose; the hero refuses politely.",
            visual="Dim arched corridor of the mansion, brass lamp light, the landlord holding out a cloth money bag, the hero's hands behind his back.",
            narration_bn="জমিদার আলাদা করে ডেকে নিলেন। থলি এগিয়ে দিয়ে বললেন, 'এবার তুই হেরে যা। টাকা তোর।'",
            dialogue=[
                ("ANTAGONIST", "এই টাকা নে, আর কাল সবার সামনে হেরে যা।", "conspiratorial"),
                ("HERO", "ঠাকুরমশাই, টাকা দিয়ে হার কেনা যায়, কিন্তু সম্মান কেনা যায় না।", "firm"),
            ],
            sfx=["footsteps", "brass_lamp"],
            optional=True,
        )
    else:
        comp = Beat(
            kind="complication", title_bn="প্রশ্ন বদল", env="ENV_BAZAAR", time_of_day="morning",
            roles=["ANTAGONIST", "HERO", "FOIL"], camera=("medium", "handheld"), seconds=17, shot_count=2,
            action="The landlord suddenly changes the third question mid-challenge; the crowd protests and the hero stays calm.",
            visual="The landlord gesturing dismissively, villagers raising hands in protest, the hero standing still with folded arms.",
            narration_bn="ঠিক তখনই জমিদার প্রশ্ন বদলে দিলেন। ভিড় ক্ষুব্ধ হল, কিন্তু {hero} শান্ত থেকে গেল।".replace("{hero}", hero),
            dialogue=[
                ("FOIL", "এটা তো নিয়ম ভাঙা!", "angry"),
                ("HERO", "থাক, প্রশ্ন যাই হোক, উত্তর একই থাকবে।", "calm"),
            ],
            sfx=["crowd_protest", "market_ambience"],
            optional=True,
        )

    refusal = Beat(
        kind="refusal", title_bn="জমিদার কথা ফিরালেন", env="ENV_BAZAAR", time_of_day="morning",
        roles=["ANTAGONIST", "HERO", "FOIL", "ELDER"], camera=("medium_close", "slow_dolly_in"), seconds=18, shot_count=3,
        action="The landlord refuses to pay, claiming the answers were invalid; the crowd grows restless.",
        visual="The landlord turning his back, cane raised, villagers closing in, the hero stepping forward into the gap.",
        narration_bn=f"জমিদার উঠে দাঁড়ালেন। 'এসব উত্তর নয়!' বলে তিনি টাকা দিতে অস্বীকার করলেন। ভিড় গুঞ্জরিত হল।",
        dialogue=[
            ("ANTAGONIST", "এসব কোনো উত্তর নয়! আমি টাকা দেব না।", "furious"),
            ("HERO", "আপনি ঘোষণা দিয়েছিলেন সবার সামনে। এখন সবাই শুনছে — জমিদার কথা রাখেন না।", "level"),
        ],
        sfx=["crowd_protest", "crowd_murmur"],
    )

    climax = Beat(
        kind="climax", title_bn="ভিড়ের রায়", env="ENV_BAZAAR", time_of_day="morning",
        roles=["HERO", "ANTAGONIST", "ELDER", "FOIL"], camera=("wide", "crane_up"), seconds=20, shot_count=3,
        action="The crowd closes around the landlord chanting for payment; the elder steps in and the landlord, cornered, hands over the money.",
        visual="Crane up over the market square as villagers surround the stone steps, the landlord's hand trembling as he pulls out a cloth money bag.",
        narration_bn="চারদিক থেকে লোকজন 'টাকা দাও, টাকা দাও' বলে উঠল। উপায় না পেয়ে জমিদার থলি থেকে একশো টাকা বের করলেন।",
        dialogue=[
            ("ELDER", "জমিদারমশাই, সবার সামনে দেওয়া কথা সবার সামনে রাখতে হয়।", "firm"),
            ("ANTAGONIST", "নে, নে! কিন্তু মনে রাখিস — তুই জমিদারকে হারাস নি, হারিয়েছে তোর মুখ।", "defeated"),
            ("HERO", "না ঠাকুরমশাই, হারিয়েছে সত্য।", "gentle"),
        ],
        sfx=["crowd_cheer", "coins"],
    )

    ending = Beat(
        kind="ending", title_bn="টাকা ভাগ", env="ENV_BAZAAR", time_of_day="noon",
        roles=["HERO", "ELDER", "FOIL", "CHILD"], camera=("medium", "slow_dolly_in"), seconds=18, shot_count=3,
        action="The hero shares the prize money with the poorest villagers while children crowd around him.",
        visual="The hero crouching to hand coins to a child, an old man's palms cupped, warm noon light, smiling faces.",
        narration_bn=f"{hero} টাকার থলি নিয়ে বাজারের মাঝখানে দাঁড়াল। তারপর টাকা ভাগ করে দিল গ্রামের দুঃস্থ লোকদের মধ্যে।",
        dialogue=[
            ("ELDER", f"{hero}, তুই টাকাটা নিজে রাখতে পারতিস।", "curious"),
            ("HERO", "মোড়লমশাই, একা খেলে পেট ভরে, ভাগ করে খেলে মন ভরে।", "warm"),
            ("CHILD", "দাদা, আমাকে বুদ্ধিটা শিখিয়ে দেবে?", "eager"),
        ],
        sfx=["crowd_cheer", "coins", "children_laugh"],
    )

    moral_beat = Beat(
        kind="moral", title_bn="শেষ কথা", env="ENV_PADDY", time_of_day="sunset",
        roles=["HERO", "FOIL"], camera=("wide", "dolly_out"), seconds=16, shot_count=2,
        action="The hero and his friend walk home along the paddy ridge at sunset, the village glowing behind them.",
        visual="Two silhouettes on a paddy ridge, orange sunset, egrets lifting off, the village skyline small in the distance.",
        narration_bn=f"সন্ধ্যায় ধানের খেতের আল ধরে বাড়ি ফিরছিল {hero}। সেদিন গ্রামের লোকেরা বুঝল — বুদ্ধি আর সাহস থাকলে বড় মানুষের ভয় নেই।",
        dialogue=[("FOIL", f"{hero}, আজ তো তুই জমিদারকেই পড়িয়ে দিলি!", "laughing")],
        sfx=["evening_crickets", "birds"],
    )

    return openings + [challenge, failure, stepup, *riddle_beats, comp, refusal, climax, ending, moral_beat]


def _moral_beats(ctx: dict[str, str], rng: random.Random) -> list[Beat]:
    v, hero, mer = ctx["village"], ctx["HERO"], ctx["ANTAGONIST"]
    foil, elder, wife = ctx["FOIL"], ctx["ELDER"], ctx["WIFE"]
    return [
        Beat(kind="establish", title_bn="সততার পুরস্কার", env="ENV_RIVERBANK", time_of_day="morning",
             roles=["HERO", "FOIL"], camera=("establishing", "slow_dolly_in"), seconds=16, shot_count=3,
             action="The hero rows a small wooden boat across the river carrying clay pots to market, his friend dozing at the bow.",
             visual="Morning mist on a wide river, a small boat loaded with clay pots, a young boatman standing at the oar.",
             narration_bn=f"{v} গ্রামের {hero} প্রতি সকালে নৌকায় করে মাটির হাঁড়ি বাজারে নিয়ে যায়। তার কথা একটাই — সৎ পথে যা পাওয়া যায়, তা-ই আসল।",
             dialogue=[("FOIL", "এত সকালে ওঠার কী দরকার? দিন তো লম্বা।", "sleepy")],
             sfx=["water_lap", "birds", "oar"]),
        Beat(kind="inciting", title_bn="নদীতে পড়ল থলি", env="ENV_RIVERBANK", time_of_day="morning",
             roles=["HERO", "FOIL"], camera=("medium", "handheld"), seconds=17, shot_count=3,
             action="A heavy purse slips from a passing merchant's waist and falls into the shallow water; the hero dives and retrieves it.",
             visual="A silk purse sinking in brown-green water, the hero's hand plunging in, ripples spreading, the merchant walking on unaware.",
             narration_bn="হঠাৎ পাশ দিয়ে যাওয়া এক মহাজনের কোমর থেকে একটি থলি খুলে নদীতে পড়ে গেল। {hero} এক লাফে জলে ঝাঁপিয়ে পড়ল।".replace("{hero}", hero),
             dialogue=[("FOIL", "থলিটা কী রে? টাকায় ভরা!", "gasping")],
             sfx=["water_splash", "coins"]),
        Beat(kind="temptation", title_bn="লোভের কথা", env="ENV_RIVERBANK", time_of_day="morning",
             roles=["HERO", "FOIL"], camera=("two_shot", "static"), seconds=16, shot_count=2,
             action="The friend urges the hero to keep the money; the hero weighs the purse in silence and refuses.",
             visual="Two men in a boat, the purse open between them spilling gold coins, the friend's eager hands, the hero's steady gaze.",
             narration_bn=f"{foil} বলল, 'এত টাকায় আমাদের দুঃখ দূর হবে। কেউ জানবে না।' {hero} কিছুক্ষণ চুপ করে থেকে থলি বন্ধ করল।",
             dialogue=[
                 ("FOIL", "কেউ দেখেনি! এই টাকা রাখলে আর নৌকা বাইতে হবে না।", "tempting"),
                 ("HERO", "কেউ না দেখলেও আমি দেখেছি। আর সেটাই যথেষ্ট।", "quiet"),
             ],
             sfx=["coins", "water_lap"]),
        Beat(kind="search", title_bn="মহাজনের খোঁজ", env="ENV_BAZAAR", time_of_day="noon",
             roles=["HERO", "ANTAGONIST", "FOIL"], camera=("tracking", "pan_right"), seconds=17, shot_count=3,
             action="The hero searches the market for the merchant and finds him arguing with a shopkeeper, distraught over the loss.",
             visual="Busy noon market, the merchant's shoulders slumped, the hero approaching with the purse held out.",
             narration_bn="বাজারে গিয়ে দেখা গেল, মহাজন পাগলের মতো থলি খুঁজছে। তার মুখ ভেঙে পড়েছে, কারণ ওই টাকায় তার মেয়ের বিয়ে ঠিক ছিল।",
             dialogue=[("ANTAGONIST", "সব শেষ! ওই টাকা ছাড়া বিয়েটাই ভাঙবে।", "desperate")],
             sfx=["market_ambience", "crowd_murmur"]),
        Beat(kind="return", title_bn="থলি ফিরিয়ে দেওয়া", env="ENV_BAZAAR", time_of_day="noon",
             roles=["HERO", "ANTAGONIST", "ELDER"], camera=("close_up", "slow_dolly_in"), seconds=18, shot_count=3,
             action="The hero places the purse in the merchant's hands; the merchant counts it and finds every coin intact.",
             visual="Close on two pairs of hands, the purse passing between them, the merchant's eyes filling, villagers turning to watch.",
             narration_bn=f"{hero} থলি মহাজনের হাতে ধরিয়ে দিল। মহাজন গুনে দেখলেন — একটিও পয়সা কম নেই।",
             dialogue=[
                 ("ANTAGONIST", "তুই... তুই জানিস না এটা কত বড় উপকার করলি।", "shaken"),
                 ("HERO", "যা আমার নয়, তা আমার নয়। এইটুকুই।", "simple"),
             ],
             sfx=["coins", "crowd_murmur"]),
        Beat(kind="reward", title_bn="পুরস্কারের প্রস্তাব", env="ENV_BAZAAR", time_of_day="noon",
             roles=["HERO", "ANTAGONIST"], camera=("two_shot", "static"), seconds=16, shot_count=2,
             action="The merchant offers half the money as reward; the hero takes only a single coin for his morning's work.",
             visual="The merchant holding out a fistful of coins, the hero taking one and holding it up to the light.",
             narration_bn="মহাজন আধা থলি টাকা দিতে চাইলেন। {hero} শুধু একটি পয়সা নিল।".replace("{hero}", hero),
             dialogue=[
                 ("ANTAGONIST", "এতগুলো নে, এটা তোর প্রাপ্য।", "insistent"),
                 ("HERO", "যতটুকু পরিশ্রম, ততটুকু নেব। বাকিটা আপনার মেয়ের বিয়েতে লাগুক।", "smiling"),
             ],
             sfx=["coins"]),
        Beat(kind="climax", title_bn="গ্রামের সভা", env="ENV_COURTYARD", time_of_day="evening",
             roles=["HERO", "ELDER", "FOIL", "WIFE"], camera=("wide", "crane_up"), seconds=19, shot_count=3,
             action="That evening the village gathers in the courtyard; the elder tells the story of the purse and the crowd honours the hero.",
             visual="Oil lamps lit in a courtyard, villagers seated in a circle, the elder standing with a hand on the hero's shoulder.",
             narration_bn="সন্ধ্যায় গ্রামের উঠোনে সভা বসল। মোড়লমশাই সবাইকে ঘটনাটা শোনালেন।",
             dialogue=[
                 ("ELDER", "আজ আমাদের গ্রাম একটা কথা শিখল — সততার দাম টাকায় মাপা যায় না।", "proud"),
                 ("FOIL", "আর আমি শিখলাম, লোভ দেখানো বন্ধুকে কখনো বিশ্বাস করতে হয় না।", "sheepish"),
             ],
             sfx=["evening_crickets", "crowd_soft"]),
        Beat(kind="ending", title_bn="নৌকা আর সন্ধ্যা", env="ENV_RIVERBANK", time_of_day="sunset",
             roles=["HERO", "WIFE"], camera=("wide", "dolly_out"), seconds=16, shot_count=2,
             action="The hero rows home at sunset with his wife beside him, the empty purse replaced by a lighter heart.",
             visual="A small boat crossing amber water, two figures silhouetted, the far bank dark green.",
             narration_bn=f"সূর্য ডোবার আগে {hero} নৌকা বেয়ে বাড়ি ফিরল। পকেটে এক পয়সা, মনে শান্তি।",
             dialogue=[("WIFE", "আজ কী পেলি?", "soft"), ("HERO", "একটা পয়সা, আর একটা পরিষ্কার মন।", "content")],
             sfx=["water_lap", "evening_crickets"]),
    ]


def _adventure_beats(ctx: dict[str, str], rng: random.Random) -> list[Beat]:
    v, hero, boat = ctx["village"], ctx["HERO"], ctx["ANTAGONIST"]
    foil, elder, child = ctx["FOIL"], ctx["ELDER"], ctx["CHILD"]
    return [
        Beat(kind="establish", title_bn="বন্যার খবর", env="ENV_PADDY", time_of_day="morning",
             roles=["HERO", "ELDER"], camera=("establishing", "crane_up"), seconds=17, shot_count=3,
             action="The hero stands on a paddy ridge watching a swollen river in the distance; the elder brings news of a breach upstream.",
             visual="Crane up over flooded paddy, brown water spreading across green, a lone figure on a mud ridge.",
             narration_bn=f"টানা তিন দিনের বৃষ্টিতে {v} গ্রামের ধানখেত জলে ডুবে গেল। দূরে নদীর বাঁধ ভেঙেছে বলে খবর এল।",
             dialogue=[("ELDER", f"{hero}, বাঁধ ভাঙলে গ্রাম ডুবে যাবে। নৌকা নিয়ে যেতে হবে।", "urgent")],
             sfx=["heavy_rain", "thunder", "water_flow"]),
        Beat(kind="call", title_bn="নৌকা নামানো", env="ENV_RIVERBANK", time_of_day="morning",
             roles=["HERO", "FOIL", "CHILD"], camera=("wide", "tracking"), seconds=17, shot_count=3,
             action="The hero drags a wooden boat down to the water with his friend while children carry rope and lanterns.",
             visual="Rain-slick mud, a heavy wooden boat sliding to the water, three small figures hauling a rope.",
             narration_bn=f"{hero} আর {foil} মিলে নৌকা নামাল। গ্রামের ছেলেমেয়েরা দড়ি আর লণ্ঠন এগিয়ে দিল।",
             dialogue=[("CHILD", "দাদা, আমিও যাব!", "eager"), ("HERO", "না, তুই ঘাটে দাঁড়া। দড়ি টানতে হবে।", "kind")],
             sfx=["heavy_rain", "wood_creak", "water_splash"]),
        Beat(kind="obstacle", title_bn="স্রোতের টান", env="ENV_RIVERBANK", time_of_day="afternoon",
             roles=["HERO", "FOIL"], camera=("medium", "handheld"), seconds=18, shot_count=3,
             action="Mid-river the current spins the boat; the hero uses a bamboo pole to steer against the flow.",
             visual="Churning brown water, the boat tilting hard, spray across the lens, the hero braced with a bamboo pole.",
             narration_bn="মাঝ নদীতে স্রোত এসে নৌকাটাকে পাক খাওয়াল। {hero} বাঁশের লাঠি দিয়ে স্রোতের বিপরীতে ঠেলে দিল।".replace("{hero}", hero),
             dialogue=[("FOIL", "নৌকা ডুববে রে!", "terrified"), ("HERO", "ভয় পাস না, দড়িটা ধর!", "shouting")],
             sfx=["water_rush", "thunder", "wood_creak"]),
        Beat(kind="discovery", title_bn="ভাঙা বাঁধ", env="ENV_RIVERBANK", time_of_day="afternoon",
             roles=["HERO", "FOIL", "ELDER"], camera=("wide", "pan_left"), seconds=17, shot_count=3,
             action="They reach the breach: a wide gap in the earthen embankment with water pouring through toward the village.",
             visual="A collapsing mud embankment, water thundering through the gap, palm trees leaning, grey sky.",
             narration_bn="বাঁধের কাছে পৌঁছে তারা দেখল — বিশাল ফাটল দিয়ে পানি গ্রামের দিকে ছুটছে।",
             dialogue=[("FOIL", "এই ফাটল বন্ধ করা অসম্ভব!", "despairing"), ("HERO", "অসম্ভব নয়। বুদ্ধি লাগবে।", "determined")],
             sfx=["water_rush", "thunder"]),
        Beat(kind="plan", title_bn="বুদ্ধির জোগান", env="ENV_RIVERBANK", time_of_day="afternoon",
             roles=["HERO", "FOIL", "ELDER"], camera=("medium", "static"), seconds=16, shot_count=2,
             action="The hero sketches a plan in the mud: bamboo frames filled with sandbags and banana trunks to plug the gap.",
             visual="A stick drawing in wet mud, three men crouched around it, rain dripping from leaf hats.",
             narration_bn=f"{hero} মাটিতে আঁক কেটে পরিকল্পনা বুঝিয়ে দিল — বাঁশের ফ্রেম, বালির বস্তা আর কলাগাছের কাণ্ড দিয়ে ফাটল বন্ধ করতে হবে।",
             dialogue=[("ELDER", "সব গ্রামবাসীকে ডাকতে হবে।", "resolute")],
             sfx=["rain_light", "crowd_soft"]),
        Beat(kind="climax", title_bn="গ্রাম একসঙ্গে", env="ENV_RIVERBANK", time_of_day="evening",
             roles=["HERO", "FOIL", "ELDER", "ANTAGONIST"], camera=("wide", "crane_up"), seconds=20, shot_count=3,
             action="Dozens of villagers form a human chain passing sandbags; the gap narrows as the light fades.",
             visual="A human chain of villagers across the mud, lanterns glowing, sandbags passing hand to hand, water slowing.",
             narration_bn="সন্ধ্যা নামতেই গ্রামের সবাই একসঙ্গে কাজ শুরু করল। বালির বস্তা হাত থেকে হাতে ঘুরে ফাটলে গিয়ে পড়ল।",
             dialogue=[("ANTAGONIST", "আমি আগে বিশ্বাস করিনি... কিন্তু আজ তোমরা সবাই জিতেছ।", "ashamed")],
             sfx=["water_rush", "crowd_effort", "lantern_wind"]),
        Beat(kind="resolution", title_bn="বাঁধ বন্ধ", env="ENV_RIVERBANK", time_of_day="night",
             roles=["HERO", "FOIL", "ELDER"], camera=("medium", "dolly_out"), seconds=17, shot_count=3,
             action="The last sandbag seals the breach; the men collapse on the embankment laughing with exhaustion.",
             visual="Night, lantern light on wet faces, the water level steady, exhausted men sitting on the embankment.",
             narration_bn="শেষ বস্তাটি পড়তেই পানি থেমে গেল। ক্লান্ত মানুষগুলো বাঁধের উপর বসে হাসতে লাগল।",
             dialogue=[("FOIL", "আমার হাত আর নড়ছে না!", "laughing"), ("HERO", "তবু গ্রাম বেঁচে গেল।", "tired")],
             sfx=["water_calm", "night_crickets"]),
        Beat(kind="ending", title_bn="নতুন সকাল", env="ENV_PADDY", time_of_day="dawn",
             roles=["HERO", "CHILD", "ELDER"], camera=("wide", "slow_dolly_in"), seconds=16, shot_count=2,
             action="At dawn the village surveys the saved fields; the child runs along the ridge toward the hero.",
             visual="Misty dawn over intact paddy, a child running along the ridge, the hero turning with a tired smile.",
             narration_bn=f"পরের সকালে {v} গ্রাম জেগে উঠল। ধানখেত রক্ষা পেয়েছে, আর গ্রামের মানুষ শিখল — একসঙ্গে থাকলে কোনো বিপদ বড় নয়।",
             dialogue=[("CHILD", f"{hero} দাদা, তুমি হিরো!", "admiring")],
             sfx=["birds", "morning_ambience"]),
    ]


def _mystery_beats(ctx: dict[str, str], rng: random.Random) -> list[Beat]:
    v, hero, stew = ctx["village"], ctx["HERO"], ctx["ANTAGONIST"]
    foil, elder, wife = ctx["FOIL"], ctx["ELDER"], ctx["WIFE"]
    return [
        Beat(kind="establish", title_bn="সোনার হার", env="ENV_COURTYARD", time_of_day="morning",
             roles=["HERO", "WIFE"], camera=("medium", "static"), seconds=16, shot_count=2,
             action="The hero's wife discovers her mother's gold necklace missing from the clay box in the courtyard.",
             visual="A clay box open on a rope cot, a woman's hands searching, morning light through a doorway.",
             narration_bn=f"সকালে {hero}-এর বউ দেখলেন, মায়ের সোনার হার রাখা বাক্সটা খালি।",
             dialogue=[("WIFE", "হারটা নেই! কাল রাতেও ছিল।", "panicked")],
             sfx=["morning_ambience", "utensils"]),
        Beat(kind="alarm", title_bn="গ্রামে গুঞ্জন", env="ENV_BAZAAR", time_of_day="morning",
             roles=["HERO", "FOIL", "ELDER", "ANTAGONIST"], camera=("wide", "pan_right"), seconds=17, shot_count=3,
             action="Word spreads through the market; the steward blames the new servant boy, and the crowd turns on him.",
             visual="Market crowd pressing around a frightened boy, the steward pointing an accusing finger.",
             narration_bn="খবর বাজারে ছড়িয়ে পড়ল। গোমস্তা নবীন সঙ্গে সঙ্গে নতুন কাজের ছেলেটির দিকে আঙুল তুলল।",
             dialogue=[("ANTAGONIST", "এই ছেলেটাই চুরি করেছে! কাল রাতেই এসেছে।", "accusing"),
                       ("FOIL", "প্রমাণ ছাড়া এমন কথা বলা যায়?", "uneasy")],
             sfx=["crowd_murmur", "market_ambience"]),
        Beat(kind="investigate", title_bn="ঘটনাস্থল", env="ENV_COURTYARD", time_of_day="morning",
             roles=["HERO", "WIFE"], camera=("insert", "slow_dolly_in"), seconds=17, shot_count=3,
             action="The hero examines the courtyard: the box is unbroken, the mud floor shows a single wet footprint, and a clay pot by the wall has fresh turmeric stains.",
             visual="Extreme close-ups: intact lock, a wet footprint in swept clay, yellow turmeric smeared on a pot rim.",
             narration_bn=f"{hero} উঠোনটা ভালো করে দেখল। বাক্সের তালা অটুট, মেঠো মাটিতে একটা ভেজা পায়ের ছাপ, আর দেয়ালের পাশের হাঁড়িতে হলুদের দাগ।",
             dialogue=[("HERO", "চোর বাইরের কেউ নয়। যে জানে হারটা কোথায় থাকে।", "thinking")],
             sfx=["footsteps", "cloth_rustle"]),
        Beat(kind="clue", title_bn="হলুদের সূত্র", env="ENV_BAZAAR", time_of_day="noon",
             roles=["HERO", "FOIL"], camera=("medium_close", "tracking"), seconds=16, shot_count=2,
             action="The hero learns from the spice seller that only one household bought turmeric paste that morning — the steward's.",
             visual="A spice stall with yellow turmeric piled in a brass bowl, the seller leaning in to talk.",
             narration_bn="মশলার দোকানে গিয়ে জানা গেল, সকালে হলুদ বাটা কিনেছে একটাই বাড়ি — গোমস্তার বাড়ি।",
             dialogue=[("FOIL", "তুই নিশ্চিত?", "doubtful"), ("HERO", "সন্দেহ নয়, হিসাব।", "calm")],
             sfx=["market_ambience"]),
        Beat(kind="trap", title_bn="ফাঁদ পাতা", env="ENV_LANDLORD_HOUSE", time_of_day="afternoon",
             roles=["HERO", "ANTAGONIST"], camera=("two_shot", "static"), seconds=17, shot_count=2,
             action="The hero visits the steward and mentions aloud that the necklace was found, watching his reaction.",
             visual="A dim room, brass lamps, the steward's hand freezing over a cup of tea.",
             narration_bn=f"{hero} গোমস্তার বাড়ি গিয়ে জোর গলায় বলল, 'হারটা পাওয়া গেছে!'",
             dialogue=[("HERO", "হারটা পাওয়া গেছে, কাল সভায় ফিরিয়ে দেওয়া হবে।", "casual"),
                       ("ANTAGONIST", "পা... পাওয়া গেছে? কোথায়?", "startled")],
             sfx=["brass_lamp", "cup_clink"]),
        Beat(kind="climax", title_bn="সভায় প্রকাশ", env="ENV_COURTYARD", time_of_day="evening",
             roles=["HERO", "ANTAGONIST", "ELDER", "FOIL", "WIFE"], camera=("medium", "slow_dolly_in"), seconds=20, shot_count=3,
             action="At the village meeting the steward produces the 'found' necklace to save face, revealing he had it all along.",
             visual="Lantern-lit courtyard, the steward holding up the necklace, every face turning, the elder's slow nod.",
             narration_bn="সভায় গোমস্তা নিজেই এগিয়ে এসে বললেন, 'হার তো পাওয়া গেছে!' — আর নিজের হাতেই সেটা বের করলেন।",
             dialogue=[("ELDER", "তাহলে হার ছিল আপনার কাছে?", "quiet steel"),
                       ("ANTAGONIST", "আমি... আমি শুধু দেখছিলাম।", "stammering")],
             sfx=["crowd_gasp", "lantern_wind"]),
        Beat(kind="resolution", title_bn="ছেলেটির নাম", env="ENV_COURTYARD", time_of_day="evening",
             roles=["HERO", "ELDER", "FOIL"], camera=("close_up", "static"), seconds=16, shot_count=2,
             action="The hero clears the servant boy's name and the elder orders the steward to compensate him.",
             visual="The boy's wet eyes, the hero's hand on his shoulder, the elder raising a hand in judgement.",
             narration_bn=f"{hero} কাজের ছেলেটির নাম পরিষ্কার করে দিল। মোড়লমশাই গোমস্তাকে ক্ষতিপূরণ দেওয়ার হুকুম দিলেন।",
             dialogue=[("HERO", "প্রমাণ ছাড়া অভিযোগ নয়। এই ছেলেটি নির্দোষ।", "firm")],
             sfx=["crowd_soft"]),
        Beat(kind="ending", title_bn="রাতের আলো", env="ENV_COURTYARD", time_of_day="night",
             roles=["HERO", "WIFE"], camera=("wide", "dolly_out"), seconds=15, shot_count=2,
             action="Late at night the couple sits in the courtyard; the wife asks how he knew, and he explains the footprint.",
             visual="Two figures on a rope cot under a lamp, moths circling, deep blue night beyond the courtyard wall.",
             narration_bn=f"রাতে বউ জিজ্ঞেস করলেন, 'তুমি জানলে কী করে?' {hero} হেসে বলল, 'চোরের পা ভেজা ছিল, আর মাটি শুকনো।'",
             dialogue=[("WIFE", "তুমি একটা গোয়েন্দা!", "amused")],
             sfx=["night_crickets", "moth"]),
    ]


GENRE_BEATS = {
    "folk_comedy": _folk_comedy_beats,
    "moral": _moral_beats,
    "adventure": _adventure_beats,
    "mystery": _mystery_beats,
}
GENRE_ALIASES = {
    "fantasy": "adventure",
    "historical": "moral",
    "educational": "moral",
    "family_drama": "moral",
    "horror": "mystery",
    "comedy": "folk_comedy",
    "folk": "folk_comedy",
}
GENRE_LABEL_BN = {
    "folk_comedy": "লোককথা ও হাসির গল্প",
    "moral": "নীতিগল্প",
    "adventure": "অ্যাডভেঞ্চার",
    "mystery": "রহস্য গল্প",
}

MORALS = {
    "folk_comedy": "বুদ্ধি আর সততার কাছে বড় শক্তি হার মানে; আর লোভের ফল কখনো মিষ্টি হয় না।",
    "moral": "সততার পুরস্কার দেরিতে আসে, কিন্তু কখনো ব্যর্থ হয় না।",
    "adventure": "একসঙ্গে থাকলে কোনো বিপদই বড় নয়।",
    "mystery": "প্রমাণ ছাড়া সন্দেহ কখনো বিচার নয়।",
}

TITLE_TEMPLATES = {
    "folk_comedy": ["{hero} আর জমিদারের তিন প্রশ্ন", "{v} গ্রামের বুদ্ধিমান {hero}", "{hero}-এর একশো টাকার বুদ্ধি"],
    "moral": ["এক পয়সার মূল্য", "{hero}-এর সততা", "নদীর ধারে এক সত্যি কথা"],
    "adventure": ["বাঁধ ভাঙার রাত", "{v} গ্রাম বাঁচাল যারা", "স্রোতের বিপরীতে"],
    "mystery": ["হারিয়ে যাওয়া সোনার হার", "{v} গ্রামের রহস্য", "ভেজা পায়ের ছাপ"],
}


# --------------------------------------------------------------------------
# Composer
# --------------------------------------------------------------------------
def _seed_for(req: StoryRequest) -> int:
    key = f"{req.idea}|{req.genre}|{req.title_hint}|{req.target_minutes}|{req.num_characters}"
    return int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16)


def _render_prose(plan: Plan) -> str:
    """Render the beat sheet into a readable Bangla story body."""
    paras: list[str] = []
    for beat in plan.beats:
        block = [beat.narration_bn.strip()]
        for speaker, line, _emotion in beat.dialogue:
            name = plan.names.get(speaker, speaker)
            block.append(f'— {name}: "{line}"')
        paras.append("\n".join(b for b in block if b))
    return "\n\n".join(paras)


_SETTING_VILLAGES = {
    "rural_bengal": "শিবপুর",
    "riverside": "চাঁদপুর",
    "market_town": "রামনগর",
    "forest_village": "মধুপুর",
    "school_town": "কল্যাণপুর",
    "urban": "নরেন্দ্রপুর",
}
_TONE_HINTS = {
    "third_person_storyteller": "তৃতীয় পুরুষের কথকতা",
    "first_person": "প্রথম পুরুষের কথকতা",
    "dramatic": "নাটকীয় কথকতা",
    "light_hearted": "হালকা মজাদার কথকতা",
}
_ENDING_LINES = {
    "happy": "সবাই হেসে হেসে বাড়ি ফিরল, আর সেই দিনটা গ্রামের মনে রইল।",
    "bittersweet": "সমাধান হল ঠিকই, কিন্তু কিছু কথা মনে রইল নীরবতায়।",
    "twist": "ঠিক তখনই এক ছোট্ট বিবরণ সবকিছু পাল্টে দিল—সত্যি ছিল আরো কাছে।",
    "moral": "সেই শিক্ষা সবাই নিজের নিজের মনে নিয়ে গেল।",
}
_COMPLEXITY_VISUAL = {
    "simple": "clean uncluttered framing, one clear action per shot",
    "standard": "natural layered composition with readable background detail",
    "intricate": "rich layered composition, multiple simultaneous background details",
}
_INTENSITY_VISUAL = {
    "low": "gentle low-contrast palette, calm pacing",
    "medium": "balanced warm cinematic contrast",
    "high": "dramatic high-contrast lighting, urgent pacing",
}


def _apply_creative_knobs(plan: Plan, req: StoryRequest) -> None:
    """Make every story-creation input visibly affect the offline composition.

    The offline engine is deterministic, but the knobs must not be cosmetic:
    cast size, beat density, cultural setting, tone, ending and visual language
    all change the structured plan that downstream stages consume.
    """
    # Cultural setting selects the location bank and village name.
    village = _SETTING_VILLAGES.get(req.cultural_setting, plan.village)
    if village != plan.village:
        plan.village = village
        plan.environments = _build_environments(village)
        for beat in plan.beats:
            beat.env = beat.env or "ENV_VILLAGE_ROAD"

    # Number of main characters is a real cap. Roles dropped from the cast lose
    # their dialogue instead of appearing as invisible speakers in the prompts.
    if len(plan.characters) > req.num_characters:
        keep = {c["role"] for c in plan.characters[:req.num_characters]}
        plan.characters = plan.characters[:req.num_characters]
        for beat in plan.beats:
            beat.dialogue = [d for d in beat.dialogue if f"CHAR_{d[0]}" in keep]
            beat.roles = [r for r in beat.roles if f"CHAR_{r}" in keep]

    # Complexity controls beat density and shot granularity.
    if req.complexity == "simple":
        plan.beats = [b for b in plan.beats if not b.optional][:7]
        for beat in plan.beats:
            beat.shot_count = min(2, beat.shot_count)
    elif req.complexity == "intricate":
        for beat in plan.beats:
            if beat.kind in ("climax", "challenge", "resolution"):
                beat.shot_count = 4

    # Visual style, tonal knobs and audience shape the visual/atmosphere text.
    visual_style = getattr(req, "visual_style", "") or "warm stylized cinematic animation"
    for beat in plan.beats:
        beat.visual = (
            f"{beat.visual}; {visual_style}; "
            f"{_COMPLEXITY_VISUAL.get(req.complexity, '')}; "
            f"{_INTENSITY_VISUAL.get(req.emotional_intensity, '')}".rstrip("; ")
        )
    tone = _TONE_HINTS.get(req.narrative_style, "")
    if tone:
        plan.synopsis = f"{tone}: {plan.synopsis}"
    if req.humor_level == "high":
        plan.beats[0].dialogue.append(
            (plan.beats[0].roles[0] if plan.beats[0].roles else "HERO",
             "আজ আবার নতুন মজার কাহিনি শোনা যাবে!", "playful")
        )
    elif req.humor_level == "low":
        plan.synopsis = plan.synopsis.replace("হাসির", "জীবনের")

    if req.age_suitability in {"children", "kids"}:
        plan.beats[-1].dialogue.append(
            ("ELDER" if any(c["role"] == "ELDER" for c in plan.characters) else plan.characters[0]["role"],
             "মনে রেখো, সত্য কথা বললে ভয় কম লাগে।", "warm")
        )

    ending_line = _ENDING_LINES.get(req.ending_type, "")
    if ending_line:
        plan.ending = f"{plan.ending.rstrip('। ')}। {ending_line}"
        plan.beats[-1].narration_bn = f"{plan.beats[-1].narration_bn.rstrip('। ')}। {ending_line}"

    # The idea must shape the story, not just its random seed.
    idea = req.idea.strip()
    if idea:
        snippet = idea.rstrip("। . ")
        plan.opening_hook = f"{snippet}। {plan.opening_hook}"
        plan.synopsis = f"{plan.synopsis} গল্পের ভিত্তি: {snippet}।"
        plan.youtube_description = f"{plan.youtube_description}\nIdea: {snippet}"

    if req.language in {"en", "bilingual"}:
        plan.youtube_description += "\nEnglish: A Bengali animated story for all ages."
    if req.title_hint:
        plan.youtube_description = f"{req.title_hint}\n{plan.youtube_description}"


def compose(req: StoryRequest) -> Plan:
    rng = random.Random(_seed_for(req))
    genre = req.genre if req.genre in GENRE_BEATS else GENRE_ALIASES.get(req.genre, "folk_comedy")
    village = rng.choice(VILLAGES)

    roster = _build_characters(req, rng, village)
    ctx = {c["role"]: c["name_bn"] for c in roster}
    ctx["village"] = village

    beats = GENRE_BEATS[genre](ctx, rng)

    # The cast must cover every role a beat references, otherwise dialogue and
    # narration would point at people who do not exist in the character registry.
    used: list[str] = []
    for beat in beats:
        for role in beat.roles:
            if role not in used:
                used.append(role)
    by_role = {c["role"]: c for c in roster}
    characters = [by_role[r] for r in used if r in by_role]

    # Top up to the requested cast size with the remaining priority roles.
    order = {"HERO": 0, "ANTAGONIST": 1, "FOIL": 2, "ELDER": 3, "WIFE": 4, "CHILD": 5}
    for role in sorted(by_role, key=lambda r: order.get(r, 9)):
        if len(characters) >= req.num_characters:
            break
        if by_role[role] not in characters:
            characters.append(by_role[role])
    characters.sort(key=lambda c: order.get(c["role"], 9))
    ctx = {c["role"]: c["name_bn"] for c in roster}
    ctx["village"] = village

    # Trim optional beats when the target duration is short.
    target_seconds = req.target_minutes * 60
    total = sum(b.seconds for b in beats)
    if total > target_seconds * 1.15:
        beats = [b for b in beats if not b.optional]
        total = sum(b.seconds for b in beats)
        while total > target_seconds * 1.15 and len(beats) > 5:
            removable = [i for i, b in enumerate(beats) if b.kind in ("failure", "complication", "riddle_3")]
            if not removable:
                break
            idx = removable[-1]
            total -= beats[idx].seconds
            beats.pop(idx)

    title = rng.choice(TITLE_TEMPLATES[genre]).format(hero=ctx["HERO"], v=village)
    if req.title_hint:
        title = req.title_hint.strip()

    hook = beats[0].narration_bn
    conflict = next((b.narration_bn for b in beats if b.kind in ("challenge", "inciting", "alarm", "call")), beats[1].narration_bn)
    climax = next((b.narration_bn for b in beats if b.kind == "climax"), beats[-1].narration_bn)
    ending = beats[-1].narration_bn
    moral = req.moral.strip() or MORALS[genre]

    synopsis = (
        f"{village} গ্রামের {ctx['HERO']}-কে কেন্দ্র করে এই {GENRE_LABEL_BN[genre]}। "
        f"{conflict.split('।')[0]}। শেষে বুদ্ধি আর সাহসের জোরে সমস্যার সমাধান হয়।"
    )

    plan = Plan(
        title=title,
        synopsis=synopsis,
        genre=genre,
        village=village,
        characters=characters,
        environments=_build_environments(village),
        beats=beats,
        moral=moral,
        youtube_description="",
        opening_hook=hook,
        main_conflict=conflict,
        climax=climax,
        ending=ending,
        names=ctx,
    )
    plan.youtube_description = (
        f"{title}\n\n{plan.synopsis}\n\n"
        f"এই গল্পে দেখুন কীভাবে {ctx['HERO']} নিজের বুদ্ধি দিয়ে সবাইকে চমকে দেয়। "
        f"গল্পটি ভালো লাগলে লাইক, শেয়ার আর সাবস্ক্রাইব করতে ভুলবেন না।\n\n"
        f"#বাংলাগল্প #BanglaStory #গল্প #{GENRE_LABEL_BN[genre].replace(' ', '')}"
    )
    _apply_creative_knobs(plan, req)
    return plan


def plan_character_docs(plan: Plan) -> list[dict[str, Any]]:
    """Convert internal role records into validated CharacterDoc payloads."""
    out: list[dict[str, Any]] = []
    for c in plan.characters:
        out.append(
            {
                "char_key": f"CHAR_{c['role']}",
                "name": c.get("name", ""),
                "name_bn": c.get("name_bn", ""),
                "age_appearance": c.get("age", ""),
                "height": c.get("height", ""),
                "body_type": c.get("body", ""),
                "face": c.get("face", ""),
                "hair": c.get("hair", ""),
                "skin_tone": c.get("skin", ""),
                "palette": c.get("palette", ""),
                "outfit": c.get("outfit", ""),
                "accessories": c.get("accessories", ""),
                "personality": c.get("personality", ""),
                "voice_profile": {"voice": c.get("voice", "male"), "style": c.get("personality", "")},
                "negative": c.get("negative", ""),
                "role": c.get("role", "supporting"),
            }
        )
    return out


def plan_to_story_dict(plan: Plan) -> dict[str, Any]:
    return {
        "title": plan.title,
        "synopsis": plan.synopsis,
        "body_bn": _render_prose(plan),
        "opening_hook": plan.opening_hook,
        "main_conflict": plan.main_conflict,
        "climax": plan.climax,
        "ending": plan.ending,
        "moral": plan.moral,
        "youtube_description": plan.youtube_description,
        "genre": plan.genre,
        "characters": plan.characters,
        "scene_outline": [
            {
                "index": i,
                "kind": b.kind,
                "title": b.title_bn,
                "env": b.env,
                "time": b.time_of_day,
                "camera": {"shot": b.camera[0], "movement": b.camera[1]},
                "action": b.action,
                "visual": b.visual,
                "narration_bn": b.narration_bn,
                "dialogue": [
                    {"speaker": f"CHAR_{s}", "text_bn": t, "emotion": e} for s, t, e in b.dialogue
                ],
                "sfx": b.sfx,
                "seconds": b.seconds,
                "shot_count": b.shot_count,
                "roles": b.roles,
            }
            for i, b in enumerate(plan.beats, start=1)
        ],
    }
