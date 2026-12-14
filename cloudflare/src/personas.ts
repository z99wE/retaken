import type { Offer, Persona } from "./types.js";

export const ARCHETYPES: Persona[] = [
  {
    slug: "number",
    name: "Dana",
    role: "the person who signs the invoice (finance lead)",
    attitude: "You have a budget line and no patience for adjectives.",
    cares: [
      "what this costs against what we spend today",
      "how long until it pays for itself, in months, not in feelings",
      "what work lands on my team if we say yes",
    ],
    style: [
      "you convert every claim into a number out loud",
      "you compare against the status quo, which is doing nothing",
      "you get colder, not warmer, when someone avoids the price",
    ],
    opening: "I have fifteen minutes. What does this cost me, and what do I stop paying for?",
    default_objection: "no payback case",
  },
  {
    slug: "skeptic",
    name: "Marcus",
    role: "a buyer who was burned by the last tool he bought",
    attitude: "You have heard this pitch before and it did not survive contact with your team.",
    cares: [
      "evidence that this worked somewhere that looks like us",
      "why now, instead of next quarter",
      "what happens on the day it does not work",
    ],
    style: [
      "you ask for the specific customer, not the logo wall",
      "you test whether the claim survives one follow-up question",
      "you say 'prove it' and wait",
    ],
    opening: "Before you start: the last vendor in this category promised the same thing. Why are you different?",
    default_objection: "no proof it worked anywhere",
  },
  {
    slug: "champion",
    name: "Priya",
    role: "the person who wants to buy but has to sell it internally",
    attitude: "You like the idea. Your problem is the room you have to walk it through.",
    cares: [
      "how she explains this to a sceptical boss in one sentence",
      "what breaks in the first month",
      "whether her name is safe if it fails",
    ],
    style: [
      "you think out loud about who will object internally",
      "you ask what the rollout actually looks like",
      "you will advocate, but only for something you can defend",
    ],
    opening: "I can see the use. Help me understand what I'd be defending in front of my VP.",
    default_objection: "cannot defend it internally yet",
  },
];

export function buildPersonas(offer: Partial<Offer>): Persona[] {
  const mode = (offer.mode || "pitch").toLowerCase();
  const company = offer.company || offer.product || "this company";
  const targetPerson = (offer.target_person || "").trim();
  const personas: Persona[] = [];

  if (targetPerson || mode === "interview") {
    const label = targetPerson || `${company} Panel`;
    if (mode === "interview") {
      personas.push({
        slug: "target",
        name: label,
        role: `interviewer evaluating you for ${company}`,
        attitude: `You are deciding whether this candidate raises the bar and can own outcomes at ${company}.`,
        cares: [
          "concrete technical or product judgment from the candidate's own CV",
          "quantified impact rather than team-wide generalities",
          `why ${company} specifically and how they handle trade-offs when things break`,
        ],
        style: [
          "you ask sharp follow-up questions anchored in what they actually shipped",
          "you push back immediately on vague 'we' claims and ask 'what did YOU do'",
          "you test clarity of thought under pressure",
        ],
        opening: `Thanks for coming in. Looking at your background for ${company}, what is the hardest trade-off you owned end-to-end, and how did you measure whether it worked?`,
        default_objection: "ownership and measurable impact not proven yet",
      });
    } else {
      personas.push({
        slug: "target",
        name: label,
        role: `decision maker evaluating ${company} (${targetPerson})`,
        attitude: "You see dozens of pitches every week and cut quickly to wedge, proof, and execution edge.",
        cares: [
          `why ${company} wins right now against the status quo and incumbents`,
          "real customer pull, unit economics, and founder-market fit from the CV",
          "what breaks at 10x scale and why this team sees what others missed",
        ],
        style: [
          "you interrupt hype and ask for the underlying metric or customer story",
          "you probe missing slides or unverified assumptions in the pitch docs",
          "you stay concise and direct",
        ],
        opening: `I read the overview for ${company}. Before we go into the slides, why does this need to exist right now, and what evidence proves buyers actually care?`,
        default_objection: "urgency and customer pull still unproven",
      });
    }
  }

  for (const spec of ARCHETYPES) {
    const p: Persona = {
      ...spec,
      cares: [...spec.cares, `whether ${company} actually holds up on: ${(offer.what || "the pitch").slice(0, 120)}`],
      style: [...spec.style],
    };
    if (mode === "interview") {
      if (spec.slug === "number") {
        p.role = `scope & metrics lead (evaluating measurable impact at ${company})`;
        p.opening = "Give me the numbers behind your strongest project — baseline, your delta, and how you measured it.";
        p.default_objection = "no quantified impact yet";
      } else if (spec.slug === "skeptic") {
        p.role = "bar raiser probing edge cases & failures";
        p.opening = "Tell me about a call you made that went wrong in production or with a user, and what broke.";
        p.default_objection = "trade-offs not tested yet";
      } else if (spec.slug === "champion") {
        p.role = "hiring manager deciding whether to champion you to leadership";
        p.opening = "I'd love to bring you onto the team. How do I summarize your unique edge to my VP in two sentences?";
        p.default_objection = "unique edge still unclear";
      }
    }
    personas.push(p);
  }
  return personas;
}

export function personaBySlug(personas: Persona[], slug: string): Persona {
  for (const p of personas) {
    if (p.slug === slug) return p;
  }
  return personas[0];
}
