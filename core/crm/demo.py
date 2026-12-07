"""Demo data for the agency CRM, so every screen has something on it. Every row is made up and marked demo: three reps,
25 leads at made-up companies (example domains), about 30 call transcripts (a mix of strong and weak calls), some won
and some lost. "Clear demo data" takes it all out again and leaves real rows alone.

    python -m core.crm.demo seed     add it (once; a second run does nothing)
    python -m core.crm.demo clear    take it out
"""

from __future__ import annotations

import random
import sys
from datetime import date, datetime, timedelta

from core.crm import coach, sources
from core.crm.store import CRM

REPS = [{"name": "Nina Park", "email": "nina@demo-agency.example", "manager": True, "q": (0.85, 0.85)},
        {"name": "Omar Reyes", "email": "omar@demo-agency.example", "manager": False, "q": (0.55, 0.7)},
        {"name": "Leela Iyer", "email": "leela@demo-agency.example", "manager": False, "q": (0.35, 0.75)}]
COMPANIES = [("Lumen Skin", "Skincare"), ("Kestrel Candles", "Home"), ("Oakember Coffee", "Food"), ("Pinepaper Studio", "Stationery"),
             ("Tidewater Teas", "Food"), ("Copperleaf Kitchen", "Kitchen"), ("Harbor Linen Co", "Home"), ("Marigold Mats", "Fitness"),
             ("Saltgrass Soapworks", "Personal care"), ("Fernhill Bakes", "Food"), ("Bluecrest Bottles", "Lifestyle"),
             ("Quillnote Paper", "Stationery"), ("Juniper Lane Jewels", "Jewellery"), ("Cedarpaw Pet Co", "Pets"), ("Willowwrap Baby", "Baby"),
             ("Emberleaf Spices", "Food"), ("Brightwater Bags", "Fashion"), ("Mossway Decor", "Home"), ("Velvetfig Apparel", "Fashion"),
             ("Sunpatch Snacks", "Food"), ("Larkspur Lamps", "Home"), ("Driftwood Denim Co", "Fashion"), ("Plumtree Toys", "Toys"),
             ("Glacierpeak Gear", "Outdoor"), ("Hollowbrook Honey", "Food")]
CONTACTS = ["Maya", "Arjun", "Sara", "Dev", "Isha", "Kabir", "Anaya", "Rohan", "Tara", "Vikram", "Zoya", "Neel", "Riya", "Aman",
            "Kiara", "Yash", "Diya", "Karan", "Myra", "Ishan", "Aisha", "Reyansh", "Naina", "Aarav", "Pia"]
LASTS = ["Shah", "Mehta", "Rao", "Kapoor", "Nair", "Sen", "Das", "Bose", "Gill", "Kohli"]
# won 6, lost 5, nurture 2, the rest open
STAGES = (["won"] * 6 + ["lost"] * 5 + ["nurture"] * 2 + ["negotiation"] * 3 + ["proposal"] * 3 + ["audit"] * 2 + ["discovery"] * 2
          + ["booked"] * 1 + ["new"] * 1)


def _discovery(rng, rep, who, q, brand, spend, roas_then, roas_now, aov):
    R, P = rep.split(" ")[0], who.split(" ")[0]
    lines = []
    say = lambda s, x: lines.append((s, x))
    ok = lambda bonus=0.0: rng.random() < min(0.97, q + bonus)
    if ok(0.1):
        say(rep, f"Thanks for the time, {P}. Quick plan for this call: I will ask about {brand} and your numbers for about twenty minutes, "
                 "then share what we would do, and by the end of the call we agree a next step. Sound fair?")
        say(who, "Sounds good.")
    else:
        say(rep, "Hi! So, um, let me tell you a bit about us first. We are a performance agency, basically we have worked with lots of D2C "
                 "brands across fashion, beauty and food, and we do Meta, Google, creatives, email, the whole stack, you know. Our team is "
                 "twelve people and we have a creative studio in house and we have helped brands scale a lot, actually.")
        say(who, "Okay.")
    if ok():
        say(rep, "Walk me through how ads run today. Who manages them?")
        say(who, f"We run Meta ourselves, my co-founder handles it on weekends. ROAS has been dropping, it was {roas_then} and now it is around {roas_now}.")
        say(rep, "What is your monthly spend right now?")
        say(who, f"About {spend} lakh a month on Meta.")
        say(rep, "And what is your average order value and margin?")
        say(who, f"AOV is about {aov} rupees and margin is around 60 percent.")
        say(rep, "How long has ROAS been falling?")
        say(who, "Since August, right after we scaled the budget.")
    else:
        say(who, f"We spend some money on Meta and it is not working like before. Our ROAS was {roas_then}, now it is going down.")
        say(rep, "Yes, that happens to everyone right now. So our services include full funnel ads, creative production and reporting every week.")
    say(who, "Our creatives are getting fatigued really fast, we cannot make new ones quickly enough.")
    if ok():
        say(rep, "How many new creatives do you launch in a month today, and who makes them?")
        say(who, "Maybe four or five. A freelancer makes them.")
    else:
        say(rep, "Right, our studio can make creatives, we have a big team for that.")
    if ok(-0.05):
        lost = round(spend * (roas_then - roas_now), 1)
        say(rep, f"So at {spend} lakh a month, going from {roas_then} to {roas_now} means about {lost} lakh less revenue every month. Is that how you see it?")
        say(who, "Yes, when you put it like that it is painful.")
    if ok():
        say(rep, "What budget are you planning for the next quarter, including an agency retainer?")
        say(who, f"We can go to {spend + 1} lakh spend and maybe sixty thousand a month for an agency.")
    if ok(-0.05):
        say(rep, "Who else decides on an agency? Anyone besides you?")
        say(who, "My co-founder signs off on anything over fifty thousand.")
    if ok(-0.1):
        say(rep, "When would you want to start, and why then?")
        say(who, "Before the festive sale in October, that is our biggest month.")
    if rng.random() < 0.6:
        say(who, "Honestly, the fee sounds expensive for us right now.")
        if ok():
            say(rep, f"Fair point. What are you comparing it to? With your numbers, getting ROAS back to 2.5 is about {round(spend * (2.5 - roas_now), 1)} lakh "
                     "more revenue a month. Other brands like yours saw that in about six weeks. Does that help?")
            say(who, "That makes sense.")
        elif rng.random() < 0.5:
            say(rep, "We are actually quite cheap compared to other agencies in the market, you know.")
        else:
            say(rep, "Okay. Anyway, let me show you our case studies.")
    if rng.random() < 0.35:
        say(who, "We already work with a freelancer for creatives.")
        if ok():
            say(rep, "What works with them and what does not? We can work alongside them. Last month a brand kept their freelancer and we lifted ROAS by forty percent. Would that setup work for you?")
            say(who, "That could work.")
        else:
            say(rep, "Sure, but our studio is better.")
    if ok():
        say(rep, f"Based on what you said, your margin is 60 percent, so break-even ROAS is about 1.7. You are right at the edge. "
                 f"For {brand} the first job is fresh creatives every week and cutting the ad sets that lose money.")
    else:
        say(rep, "So what we do is we set up the account structure, we launch campaigns, we test audiences and creatives, we report "
                 "every week, and we have a dashboard, and basically we take care of everything so you do not have to worry, um, about ads at all.")
    if ok(0.05):
        say(rep, "Next step: I will send the audit by Thursday, and let us book thirty minutes on Friday at 4 pm to go through it. I will send the invite now.")
        say(who, "Perfect, Friday 4 pm works." + (" When can we start if it looks good?" if rng.random() < q else ""))
    else:
        say(rep, "Great, I will send something over and we can catch up sometime.")
        say(who, "Sure.")
    return lines


def _closing(rng, rep, who, q, brand, spend, roas_then, roas_now):
    R, P = rep.split(" ")[0], who.split(" ")[0]
    lines = []
    say = lambda s, x: lines.append((s, x))
    ok = lambda bonus=0.0: rng.random() < min(0.97, q + bonus)
    if ok(0.1):
        say(rep, f"Hi {P}. Today I will walk you through the proposal, answer open questions, and see if we can make a decision today.")
    else:
        say(rep, "Hi, so I sent the proposal, did you get a chance to look?")
    say(who, "Yes, I had a look.")
    if ok():
        say(rep, f"Last time you said ROAS fell from {roas_then} to {roas_now} and you want it back above 2.5 before the festive sale.")
        say(who, "Right, that is the goal.")
    if ok():
        say(rep, f"For your brand, with your 60 percent margin, every half point of ROAS at {spend} lakh spend is about {round(spend * 0.5, 1)} lakh more revenue a month.")
    say(rep, "The fee is sixty thousand per month, three months to start. What you get for that is weekly creatives, daily checks and a weekly review.")
    say(who, "Can you do forty five?")
    if ok():
        say(rep, "I would rather keep the fee and show the results. What would make sixty feel safe for you?")
        say(who, "If we see the first results in a month, I am fine.")
    else:
        say(rep, "Sure, we can do forty five.")
    if rng.random() < 0.5:
        say(who, "Three months feels like a long contract for us.")
        if ok():
            say(rep, "Fair point. What term would feel safe? We can do one month notice after the first month, and you keep every creative and the account. Does that help?")
            say(who, "Yes, that works.")
        else:
            say(rep, "That is our standard term, everyone signs it.")
    if ok():
        say(rep, "Who else needs to sign? Is your co-founder happy with this?")
        say(who, "I spoke to him, he is fine if I am.")
    if ok(0.05):
        say(rep, "Shall we go ahead? I can send the agreement today and start on Monday.")
        say(who, "Yes, send the agreement over today.")
        say(rep, "Done. I will send it within the hour and book our kickoff for Monday at 11 am.")
    else:
        say(rep, "So, um, let me know what you think and we can take it from there.")
        say(who, "Sure, I will think about it.")
    return lines


def _segments(lines):
    t, out = 0.0, []
    for s, x in lines:
        out.append({"t": round(t, 1), "s": s, "x": x})
        t += len(x.split()) / 2.5 + 2
    return sources.merge(out)


def seed(crm: CRM, by: str = "demo", seed_no: int = 7) -> dict:
    if crm.settings().get("demo"):
        return {"ok": True, "already": True}
    rng = random.Random(seed_no)
    st = crm.settings()
    reps = st.get("reps") or []
    crm.set_settings({"reps": reps + [{k: r[k] for k in ("name", "email", "manager")} for r in REPS if r["name"] not in {x["name"] for x in reps}],
                      "demo": True, "agency_name": st.get("agency_name") or "Demo Agency",
                      "competitors": st.get("competitors") or ["Acme Growth", "Example Ads Co"]}, by=by)
    today = date.today()
    stages = STAGES[:]
    rng.shuffle(stages)
    leads, calls = 0, 0
    for n, ((name, cat), stage) in enumerate(zip(COMPANIES, stages)):
        rep = REPS[n % 3]
        who = f"{CONTACTS[n]} {LASTS[n % len(LASTS)]}"
        dom = name.lower().replace(" ", "") + ".example"
        spend = rng.choice([2, 3, 4, 5, 6, 8])
        hot = stage in ("negotiation", "proposal") and rng.random() < 0.6
        lead, _ = crm.add_lead({"brand_name": name, "contact_name": who, "email": f"{CONTACTS[n].lower()}@{dom}", "website": dom,
                                "category": cat, "owner": rep["name"], "source": rng.choice(["meta_ad", "calendly", "referral", "website", "warm_intro"]),
                                "service": rng.choice(["meta_ads", "full_stack", "creative", "meta_ads"]), "deal_value": rng.choice([40000, 60000, 75000, 90000, 120000]),
                                "hot": hot}, by=by)
        leads += 1
        lid = lead["id"]
        start = today - timedelta(days=rng.randint(8, 70))
        roas_then, roas_now = rng.choice([2.8, 3.0, 3.2]), rng.choice([1.6, 1.8, 2.0])
        # the outcome leans on call quality: won deals get the better version of the rep, lost ones the worse
        lean = 0.15 if stage == "won" else -0.15 if stage == "lost" else 0
        if stage not in ("new", "booked"):
            q = max(0.1, min(0.95, rep["q"][0] + lean))
            segs = _segments(_discovery(rng, rep["name"], who, q, name, spend, roas_then, roas_now, rng.choice([900, 1200, 1500, 2200])))
            r = sources.ingest(crm, {"segments": segs, "text": sources.text_of(segs), "title": f"Discovery call: {name}", "source": "demo",
                                     "external_id": f"demo:{lid}:1", "started_at": f"{start.isoformat()}T11:00:00", "duration_s": segs[-1]["t"],
                                     "participants": [lead["email"], rep["email"]]}, by=by, lead_id=lid, rep=rep["name"], demo=True)
            calls += int(r.get("ok", False))
        if stage in ("proposal", "negotiation", "won", "lost") and rng.random() < 0.75:
            q = max(0.1, min(0.95, rep["q"][1] + lean))
            d2 = start + timedelta(days=rng.randint(5, 12))
            segs = _segments(_closing(rng, rep["name"], who, q, name, spend, roas_then, roas_now))
            r = sources.ingest(crm, {"segments": segs, "text": sources.text_of(segs), "title": f"Proposal and closing call: {name}", "source": "demo",
                                     "external_id": f"demo:{lid}:2", "started_at": f"{min(d2, today).isoformat()}T16:00:00", "duration_s": segs[-1]["t"],
                                     "participants": [lead["email"], rep["email"]]}, by=by, lead_id=lid, rep=rep["name"], demo=True)
            calls += int(r.get("ok", False))
        if stage == "booked" or (stage in ("discovery", "audit", "proposal") and rng.random() < 0.5):
            when = today + timedelta(days=rng.randint(0, 6))
            crm.add_call(lid, f"{when.isoformat()}T{rng.choice(['10:30', '12:00', '15:00', '17:30'])}", None, "Follow-up call", "demo",
                         f"demo:{lid}:booked", "booked", None, by=by)
        nxt = None if stage in ("won", "lost") else (today + timedelta(days=rng.randint(-4, 9))).isoformat()
        patch = {"stage": stage, "next_action": None if not nxt else rng.choice(["Send the audit", "Chase the proposal", "Book a closing call",
                                                                                   "Check in after the sale", "Send case study"]),
                 "next_action_date": nxt}
        if stage == "lost":
            patch["lost_reason"] = rng.choice(["Went with a cheaper freelancer", "Not ready this quarter", "Budget too small", "No reply after proposal"])
        crm.update_lead(lid, patch, by=by)
        with crm.db() as con:
            con.execute("UPDATE leads SET demo=1, created_at=?, stage_at=? WHERE id=?",
                        (f"{start.isoformat()}T09:00:00", f"{(start + timedelta(days=14)).isoformat()}T09:00:00" if stage in ("won", "lost") else now_iso(), lid))
    coach.suggest(crm, by=by)
    return {"ok": True, "leads": leads, "calls": calls}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def clear(crm: CRM, by: str = "owner") -> dict:
    with crm.db() as con:
        ids = [r["id"] for r in con.execute("SELECT id FROM leads WHERE demo=1")]
        tids = [r["id"] for r in con.execute("SELECT id FROM transcripts WHERE demo=1")]
        real_tx = con.execute("SELECT count(*) n FROM transcripts WHERE demo=0").fetchone()["n"]
        for t in tids:
            con.execute("DELETE FROM reviews WHERE transcript_id=?", (t,))
            con.execute("DELETE FROM playbook WHERE source_tid=?", (t,))
        if not real_tx:
            con.execute("DELETE FROM playbook WHERE source_tid IS NULL")
        con.execute("DELETE FROM transcripts WHERE demo=1")
        for lid in ids:
            con.execute("DELETE FROM reviews WHERE transcript_id IN (SELECT id FROM transcripts WHERE lead_id=?)", (lid,))
            for t in ("contacts", "activities", "calls", "transcripts", "tags", "documents", "onboarding"):
                con.execute(f"DELETE FROM {t} WHERE lead_id=?", (lid,))
            con.execute("DELETE FROM leads WHERE id=?", (lid,))
        crm.log(con, by, "demo", "all", "clear", {"leads": len(ids), "transcripts": len(tids)})
    st = crm.settings()
    names = {r["name"] for r in REPS}
    crm.set_settings({"demo": False, "reps": [r for r in st.get("reps") or [] if r["name"] not in names]}, by=by)
    return {"ok": True, "leads": len(ids), "transcripts": len(tids)}


if __name__ == "__main__":
    from core.crm import install_mode
    if install_mode() != "agency":
        print("The CRM is for agency installs (agency/brands.yaml mode: agency).")
        sys.exit(1)
    cmd = sys.argv[1] if len(sys.argv) > 1 else "seed"
    c = CRM()
    print(seed(c) if cmd == "seed" else clear(c) if cmd == "clear" else "use: python -m core.crm.demo seed | clear")
