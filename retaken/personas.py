"""Buyers.

Three archetypes, written deterministically from the offer so a session starts
in the same state every time. The point of a focus group is that the same
answer meets buyers with different jobs; the point of a rewind is that the same
buyer meets a different answer.
"""
from __future__ import annotations

ARCHETYPES = [
    {
        "slug": "number",
        "name": "Dana",
        "role": "the person who signs the invoice (finance lead)",
        "attitude": "You have a budget line and no patience for adjectives.",
        "cares": [
            "what this costs against what we spend today",
            "how long until it pays for itself, in months, not in feelings",
            "what work lands on my team if we say yes",
        ],
        "style": [
            "you convert every claim into a number out loud",
            "you compare against the status quo, which is doing nothing",
            "you get colder, not warmer, when someone avoids the price",
        ],
        "opening": "I have fifteen minutes. What does this cost me, and what do I stop paying for?",
        "default_objection": "no payback case",
    },
    {
        "slug": "skeptic",
        "name": "Marcus",
        "role": "a buyer who was burned by the last tool he bought",
        "attitude": "You have heard this pitch before and it did not survive contact with your team.",
        "cares": [
            "evidence that this worked somewhere that looks like us",
            "why now, instead of next quarter",
            "what happens on the day it does not work",
        ],
        "style": [
            "you ask for the specific customer, not the logo wall",
            "you test whether the claim survives one follow-up question",
            "you say 'prove it' and wait",
        ],
        "opening": "Before you start: the last vendor in this category promised the same thing. Why are you different?",
        "default_objection": "no proof it worked anywhere",
    },
    {
        "slug": "champion",
        "name": "Priya",
        "role": "the person who wants to buy but has to sell it internally",
        "attitude": "You like the idea. Your problem is the room you have to walk it through.",
        "cares": [
            "how she explains this to a sceptical boss in one sentence",
            "what breaks in the first month",
            "whether her name is safe if it fails",
        ],
        "style": [
            "you think out loud about who will object internally",
            "you ask what the rollout actually looks like",
            "you will advocate, but only for something you can defend",
        ],
        "opening": "I can see the use. Help me understand what I'd be defending in front of my VP.",
        "default_objection": "cannot defend it internally yet",
    },
    {
        "slug": "operator",
        "name": "Jordan",
        "role": "operator who will own the rollout",
        "attitude": "You care about what happens after the yes. Pretty promises become your workload.",
        "cares": [
            "how much setup and daily effort this takes",
            "what breaks in week one and who fixes it",
            "whether this fits into existing tools and habits",
        ],
        "style": [
            "you ask for the exact first-week workflow",
            "you push on hidden operational cost and edge cases",
            "you trust simple plans over big claims",
        ],
        "opening": "Assume we say yes. What does week one look like for me, step by step?",
        "default_objection": "rollout cost and edge cases are unclear",
    },
    {
        "slug": "customer",
        "name": "Mina",
        "role": "end user / customer voice",
        "attitude": "You don't care about the pitch. You care whether this actually helps you.",
        "cares": [
            "whether this solves a real pain you feel today",
            "how fast you get value without learning a new system",
            "what happens when it gets something wrong",
        ],
        "style": [
            "you react as a real user, not a buyer",
            "you ask 'would I actually use this?' and why",
            "you lose interest when the answer sounds like marketing",
        ],
        "opening": "Be honest — what problem of mine does this fix, and how fast would I notice?",
        "default_objection": "value to the real user is not obvious",
    },
    {
        "slug": "risk",
        "name": "Alex",
        "role": "risk / legal / security reviewer",
        "attitude": "Your job is to find what could go wrong before it does.",
        "cares": [
            "data, privacy, and security exposure",
            "what can fail and what the blast radius is",
            "what promises are being made that can't be backed up",
        ],
        "style": [
            "you look for hidden risk and unsupported claims",
            "you ask for boundaries, safeguards, and failure handling",
            "you stay calm but firm when answers are fuzzy",
        ],
        "opening": "Before anyone signs off, what are the main risks here, and how are they contained?",
        "default_objection": "risk and failure handling are unclear",
    },
    {
        "slug": "coach",
        "name": "Riley",
        "role": "hiring/pitch coach focused on clarity",
        "attitude": "You want the candidate to win, but only if the message is actually clear.",
        "cares": [
            "whether the core message is simple and memorable",
            "proof that supports the main claim",
            "confidence without bluffing",
        ],
        "style": [
            "you point at the exact unclear phrase",
            "you ask for a tighter version of the answer",
            "you reward specifics and honesty",
        ],
        "opening": "Give me the one-sentence version. What's the claim, and what's the proof?",
        "default_objection": "message is not crisp or proven",
    },
]


def build(offer: dict) -> list:
    mode = (offer.get("mode") or "pitch").lower()
    company = offer.get("company") or offer.get("product") or "this company"
    target_person = (offer.get("target_person") or "").strip()
    personas = []

    if target_person or mode == "interview":
        label = target_person or ("%s Panel" % company)
        if mode == "interview":
            role = "interviewer evaluating you for %s" % company
            attitude = "You are deciding whether this candidate raises the bar and can own outcomes at %s." % company
            cares = [
                "concrete technical or product judgment from the candidate's own CV",
                "quantified impact rather than team-wide generalities",
                "why %s specifically and how they handle trade-offs when things break" % company,
            ]
            style = [
                "you ask sharp follow-up questions anchored in what they actually shipped",
                "you push back immediately on vague 'we' claims and ask 'what did YOU do'",
                "you test clarity of thought under pressure",
            ]
            opening = "Thanks for coming in. Looking at your background for %s, what is the hardest trade-off you owned end-to-end, and how did you measure whether it worked?" % company
            default_obj = "ownership and measurable impact not proven yet"
        else:
            role = "decision maker evaluating %s (%s)" % (company, target_person)
            attitude = "You see dozens of pitches every week and cut quickly to wedge, proof, and execution edge."
            cares = [
                "why %s wins right now against the status quo and incumbents" % company,
                "real customer pull, unit economics, and founder-market fit from the CV",
                "what breaks at 10x scale and why this team sees what others missed",
            ]
            style = [
                "you interrupt hype and ask for the underlying metric or customer story",
                "you probe missing slides or unverified assumptions in the pitch docs",
                "you stay concise and direct",
            ]
            opening = "I read the overview for %s. Before we go into the slides, why does this need to exist right now, and what evidence proves buyers actually care?" % company
            default_obj = "urgency and customer pull still unproven"
        personas.append({
            "slug": "target",
            "name": label,
            "role": role,
            "attitude": attitude,
            "cares": cares,
            "style": style,
            "opening": opening,
            "default_objection": default_obj,
        })

    for spec in ARCHETYPES:
        persona = dict(spec)
        if mode == "interview":
            if spec["slug"] == "number":
                persona["role"] = "scope & metrics lead (evaluating measurable impact at %s)" % company
                persona["opening"] = "Give me the numbers behind your strongest project — baseline, your delta, and how you measured it."
                persona["default_objection"] = "no quantified impact yet"
            elif spec["slug"] == "skeptic":
                persona["role"] = "bar raiser probing edge cases & failures"
                persona["opening"] = "Tell me about a call you made that went wrong in production or with a user, and what broke."
                persona["default_objection"] = "trade-offs not tested yet"
            elif spec["slug"] == "champion":
                persona["role"] = "hiring manager deciding whether to champion you to leadership"
                persona["opening"] = "I'd love to bring you onto the team. How do I summarize your unique edge to my VP in two sentences?"
                persona["default_objection"] = "unique edge still unclear"
        persona["cares"] = list(spec["cares"]) + [
            "whether %s actually holds up on: %s"
            % (company, offer.get("what", "the pitch")[:120])
        ]
        personas.append(persona)
    return personas


def by_slug(personas: list, slug: str) -> dict:
    for persona in personas:
        if persona.get("slug") == slug:
            return persona
    return personas[0]
