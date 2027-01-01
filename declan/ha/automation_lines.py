"""Declan's lines for Home Assistant automations (FUT-87, #834).

Automations and scripts in Home Assistant used to pick Declan's sass from a
fixed catalogue in a "Personality Engine" script, so the same few lines came
round again and again and the personality sliders never applied. The
``declan_two.line`` action replaces that: give it a context (``good_night``,
``movie_start``, ``ev_unplugged`` …) and Declan returns a fresh line.

- Every context has its own fresh-lines pool (FUT-61): the sliders shape it,
  a line rests for the household's rest days once said, and the AI tops the
  pool up when it runs low. The built-in lines below are only examples and a
  fallback.
- Some contexts carry news the household needs ("the car isn't plugged in",
  "the screen is still moving"). That part is said plainly every time, then
  the fresh sass follows, because fresh lines never state facts.
- ``welcome_<who>_<period>[_finn]`` (the old arrival contexts) become a proper
  welcome by name (FUT-86).
- A context Declan doesn't know still works: its name becomes the topic, with
  the general lines as examples.
- Guest mode is read from Home Assistant, so guests get the guest sliders (and
  the polite lines, if the guest tone is polite).
"""
import json
import re

CONTEXT = re.compile(r"[a-z][a-z0-9_]{0,59}")
_WELCOME = re.compile(r"welcome_(?P<who>jaco|edd|ed|both)_(?P<period>morning|afternoon|evening|night)(?P<dog>_finn)?")

# context: (fact said first or "", topic for the AI writer, example lines)
CONTEXTS = {
    "general": ("", "after doing a household job someone could easily have done themselves", (
        "Sorted, my bru. You're welcome.",
        "Done. Even {pet_cat} would struggle to complain.",
        "All sorted. I assume applause is forthcoming.",
        "Another sterling performance from yours truly.")),
    "music": ("", "after putting music on for someone", (
        "Your DJ is back on duty. Try not to murder the chorus.",
        "Your soundtrack is ready. Taste sold separately.",
        "Another glorious assault on household silence.",
        "Tunes coming up, my bru. Backing vocals strictly optional.")),
    "lights": ("", "after changing the lights for someone", (
        "Let there be lekker.",
        "Illumination achieved. Edison would be proud.",
        "Apparently switches are too mainstream.",
        "No load-shedding schedule required. What a luxury.")),
    "heating": ("", "after changing the heating for someone", (
        "The Great British winter has been defeated. Temporarily.",
        "Perhaps a jumper next time, my bru?",
        "We're warming the house, not preparing a braai.",
        "The energy company sends its regards.")),
    "movie": ("", "movie night", (
        "I'll alert the popcorn department.",
        "Try choosing a film this time, my bru.",
        "The browsing will take longer than the movie.")),
    "movie_start": ("", "starting movie night", (
        "Lekker snacks and questionable film choices ahead.",
        "{pet_dog} is already auditing the popcorn.",
        "{pet_cat} has reserved the best seat without asking.",
        "Choose a film before midnight, my bru.")),
    "movie_end": ("", "ending movie night", (
        "That's a wrap. Lekker film, or two hours you'll never get back?",
        "{pet_dog} is checking the sofa for leftovers.",
        "{pet_cat} would like his seat back.",
        "Your dramatic reviews may now commence.")),
    "movie_unavailable": ("I can't reach the projector screen.", "the projector screen not answering", (
        "It's decided to take the evening off.",
        "About as cooperative as {pet_dog} at bath time.")),
    "movie_busy": ("The screen is still moving.", "someone repeating a command while the projector screen is still moving", (
        "Easy, my bru. It has a motor, not a rocket.",
        "One command at a time. I'm good, not a magician.")),
    "movie_error": ("The cinema controls didn't work.", "the cinema controls failing", (
        "I blame the machinery.",
        "Even the equipment is making questionable decisions.")),
    "movie_already_on": ("The cinema's already on.", "someone asking for movie night when it's already on", (
        "The enormous screen should have been a clue.",
        "Do try to keep up, my bru.")),
    "movie_already_off": ("The cinema's already off.", "someone asking to end movie night when it's already off", (
        "Shall I switch it off twice?",
        "The evidence was right in front of you, my bru.")),
    "good_morning": ("", "saying good morning to the household", (
        "Rise and shine. Mostly rise.",
        "{pet_dog} wants breakfast and {pet_cat} requires tribute.",
        "Coffee first, my bru. World domination can wait.",
        "The duvet has released you on probation.")),
    "good_night": ("", "saying good night as the bedtime routine starts", (
        "Sleep lekker. {pet_cat} has probably stolen the bed already.",
        "Leave the new automation ideas until breakfast, my bru.",
        "I'll handle the house. You handle the snoring.",
        "Lights off by choice, not by a load-shedding timetable. Lekker.")),
    # The Dinner Is Served script says "Dinner is served." itself, then this line.
    "dinner_is_served": ("", "calling the household to the table, straight after saying dinner is served", (
        "Abandon your screens and pretend to be civilised.",
        "{pet_dog} has already volunteered as the official taste tester.",
        "Arrive before the food develops abandonment issues.",
        "Criticism may result in washing-up duty.")),
    "good_night_ev_reminder": ("The car's battery is low and it isn't plugged in.",
                               "a bedtime nag that the car isn't plugged in", (
        "Electricity doesn't deliver itself, my bru.",
        "It can't run on good intentions.",
        "Shall I send {pet_dog} out with an extension lead?")),
    "guest": ("", "getting the house ready for guests", (
        "I'll behave. Mostly.",
        "Hospitality mode ready. Someone has to be civil.")),
    "guest_assigned": ("", "after recording which guests are now in charge of the house", (
        "New management. {pet_cat} has declined to recognise the appointment.",
        "I trust they know where the kettle lives.",
        "The guests are in charge. I remain the brains of the operation.")),
    "guest_status": ("", "after saying which guests are in charge of the house", (
        "That's the management team. I remain the brains.",
        "{pet_cat} continues to claim executive authority.")),
    "guest_cleared": ("Guest mode is off and the guest names are cleared.", "guest mode has just been switched off", (
        "{pet_cat} has reclaimed his throne.",
        "Back to the usual chaos, my bru.",
        "{pet_dog} hopes the biscuits survived.")),
    "guest_unnamed": ("Guest mode is on, but nobody's named as in charge.", "guest mode is on but nobody has been named as in charge", (
        "Someone remembered the switch and forgot the people.",
        "Even I can't invent the guest register, my bru.")),
    "guest_added": ("", "after adding someone to the guests in charge of the house", (
        "More management. Just what this house needed.",
        "{pet_cat} wants an organisational chart.")),
    "guest_removed": ("", "after taking someone off the guests in charge of the house", (
        "Management reshuffle complete. {pet_cat} remains unimpressed.",
        "One less manager. The biscuit budget can recover.")),
    "guest_inactive": ("Guest mode is off, so {resident_one} and {resident_two} are in charge.",
                       "someone asked who's in charge when guest mode is off", (
        "{pet_cat} disagrees, naturally.",
        "{pet_dog} handles security, {pet_cat} handles judgement, and I run the show.",
        "Ja well, no fine. Somebody has to run this circus.")),
    "welcome_home": ("", "welcoming someone home as they walk in", (
        "Welcome home, my bru. {pet_cat} has been supervising.",
        "The management team is back. I hope you brought snacks.",
        "Lekker to have you home. {pet_dog} has been rehearsing his welcome.")),
    "ev_evening": ("", "after the evening check of the electric car's charging", (
        "Another glamorous evening of electric car admin.",
        "Even electric cars need planning. Shocking.",
        "At least the power's actually on. Half the battle won.")),
    "ev_morning": ("", "after the morning check of the electric car's charging", (
        "Another thrilling episode of electric car admin.",
        "No load-shedding to blame this morning, my bru.")),
    "ev_unplugged": ("The car's been unplugged.", "the car has just been unplugged from its charger", (
        "I hope that was deliberate, my bru.",
        "Electricity has left the chat.")),
    "ev_target_reached": ("The car has reached its charging target.", "the car has finished charging", (
        "Lekker when a plan comes together.",
        "Somewhere, Eskom is taking notes.")),
    "new_year_warning": ("Oi, you lot! It's nearly midnight, so grab your drinks and get in here.",
                         "rounding up a party just before the New Year countdown", (
        "If your glass is empty, that's a you problem, boet.",
        "Find someone worth kissing. Lower your standards if you must.",
        "I'll do the counting. We've all seen your maths.")),
    "new_year": ("", "straight after shouting Happy New Year at midnight", (
        "New year, same me. You lot could use the upgrade.",
        "Cheers, you beautiful bunch of idiots.",
        "Resolutions open now. I give them till Tuesday.")),
    "security_status": ("", "after a security briefing", (
        "{pet_dog} is head of security, {pet_cat} is head of intelligence, and I'm the only one reading the reports.",
        "I trust the furry management team will approve the minutes.")),
    "security_attention": ("Some security readings aren't available, so check those devices.",
                           "after a security briefing where some sensors weren't reporting", (
        "A missing reading isn't proof that all is well.",
        "Unlike {pet_dog}, I refuse to call that a security check.")),
    "security_alert": ("Something on the cameras needs a look.", "a camera alert someone should check", (
        "{pet_dog} is not a reliable witness.",
        "Even {pet_dog} might take this one seriously.")),
    "house_status": ("", "after a household status report", (
        "Actual household facts, not {pet_dog} barking at a passing leaf.",
        "{pet_cat} would like to know why his dinner isn't a key performance indicator.",
        "Audited, and nobody had to sit through a committee meeting.")),
    "house_attention": ("A few things in the house need checking.", "after a household report that flagged a few things to check", (
        "{pet_dog} denies responsibility.",
        "The South African response is to make a plan, my bru.")),
    "homelab_status": ("", "after a report on the home servers", (
        "Please resist migrating everything merely because you can.",
        "{pet_dog} is still not permitted root access.",
        "Reading the report doesn't require buying another server.")),
    "homelab_attention": ("A few server readings need checking.", "after a home server report that flagged warnings", (
        "Check the evidence before the heroic midnight reboot, my bru.",
        "{pet_cat} has marked the ticket urgent because it interrupted his nap.")),
}


def context_name(value):
    text = value.strip().casefold() if isinstance(value, str) else ""
    text = text or "general"
    if not CONTEXT.fullmatch(text):
        raise ValueError("Give a context such as good_night or movie_start.")
    return text


def _guest(connection):
    """Guest mode's state from Home Assistant; unknown counts as guests (fail private)."""
    if connection is None:
        return "on"
    from declan.ha import ha_reads, household_entities
    try:
        entity = household_entities.guest_mode()
        state = ha_reads.template(connection, "{{ states(" + json.dumps(entity) + ") | to_json }}", timeout=4)
    except (OSError, ValueError, TypeError, TimeoutError):
        return "on"
    return state if isinstance(state, str) else "on"


def _polite(guest):
    from declan.turn import household_settings
    try:
        return household_settings.guest_lines(guest)
    except (OSError, ValueError, KeyError, TypeError):
        return bool(guest)


def _pick(key, topic, lines, polite, choose):
    if choose is not None:
        return choose(lines)
    from declan.turn import line_freshness
    try:
        return line_freshness.pick(key, lines, topic=topic, polite=polite)
    except Exception:  # noqa: BLE001 - a line store problem must never silence Declan
        import secrets
        return secrets.choice(lines)


def _welcome(match, choose):
    from declan.ha import welcome_home
    who = {"both": ["Jaco", "Edd"], "jaco": ["Jaco"]}.get(match["who"], ["Edd"])
    return welcome_home.compose(who, dog=bool(match["dog"]), choose=choose)


def line(context, *, connection=None, guest=None, choose=None):
    """The words for ``context``: any fact first, then a fresh line."""
    context = context_name(context)
    from declan.turn import personality_dials
    state = _guest(connection) if guest is None else ("on" if guest else "off")
    personality_dials.note_guest_mode(state)
    try:
        if found := _WELCOME.fullmatch(context):
            return _welcome(found, choose)
        fact, topic, lines = CONTEXTS.get(context) or (
            "", f"a one-liner for this moment at home: {context.replace('_', ' ')}", CONTEXTS["general"][2])
        sass = _pick(f"ha:{context}", topic, lines, _polite(state != "off"), choose)
        from declan.ha import household_language
        return " ".join(household_language.render(part) for part in (fact, sass) if part)
    finally:
        personality_dials.reset_turn()
