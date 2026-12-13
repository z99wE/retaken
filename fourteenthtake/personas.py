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
]


def build(offer: dict) -> list:
    personas = []
    for spec in ARCHETYPES:
        persona = dict(spec)
        persona["cares"] = list(spec["cares"]) + [
            "whether %s actually solves the problem described as: %s"
            % (offer.get("product", "this"), offer.get("what", "the pitch")[:120])
        ]
        personas.append(persona)
    return personas


def by_slug(personas: list, slug: str) -> dict:
    for persona in personas:
        if persona.get("slug") == slug:
            return persona
    return personas[0]
