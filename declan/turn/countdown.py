""""Count down from ten", "count us down": Declan counts out loud, for birthdays, races and party games.

Any number from 3 to 20; ten when nobody says. The reply is the numbers as
words and then a fresh line. Declan's voice in Home Assistant recognises that
and puts each number exactly a second after the last
(``phrase_library.countdown_parts`` in the integration).

"Set a 10 second countdown" is a timer, not this.
"""
import re

WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty")
FEWEST, MOST, USUAL = 3, len(WORDS), 10
_ASK = re.compile(
    r"(?:(?:hey |ok |okay |howzit )?declan,? )?(?:(?:can|could|would|will) you |please )?"
    r"(?:(?:do|give us|give me) a count ?down|count ?down|count (?:us|me|it|everyone) down)"
    r"(?: from (?P<number>\d{1,4}|" + "|".join(WORDS) + r"))?(?: to (?:one|zero|1|0))?"
    r"(?:,? please|,? declan| now)*[.!?]*")
LINES = (
    "There. Counting, the one thing we can all agree I do better than you.",
    "Go on then, do the thing. I didn't count for my health, boet.",
    "And that's zero. Make some noise, you lazy lot.",
    "Done. All the numbers, in the right order. You're welcome.",
)
TOPIC = "having just counted down out loud to zero for people at home"


def match(phrase):
    """The number to count from, or None when it isn't a countdown."""
    text = " ".join(str(phrase or "").casefold().split())
    found = _ASK.fullmatch(text)
    if not found:
        return None
    number = found["number"]
    if number is None:
        return USUAL
    return int(number) if number.isdigit() else WORDS.index(number) + 1


def spoken(number):
    """"Ten. Nine. ... One." """
    return " ".join(word.capitalize() + "." for word in reversed(WORDS[:number]))


def answer(number):
    from declan.ha import household_language
    from declan.turn import line_freshness
    if not FEWEST <= number <= MOST:
        return f"I count down from anything between {FEWEST} and {MOST}. Pick one of those."
    line = line_freshness.pick("countdown", LINES, topic=TOPIC, polite=False)
    return f"{spoken(number)} {household_language.render(line)}"
