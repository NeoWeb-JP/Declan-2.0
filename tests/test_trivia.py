"""FUT-73: facts, jokes and "on this day" (UK, then South Africa, then the world), with or without Conversation."""
import io
import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from declan.core import history
from declan.turn import household_settings, trivia

NOW = datetime(2026, 12, 6, 9, 0).astimezone().timestamp()


def FIRST(lines):
    return lines[0]


def reply(data):
    return {"status": "completed", "usage": {"input_tokens": 300, "output_tokens": 80},
            "output": [{"type": "message", "role": "assistant",
                        "content": [{"type": "output_text", "text": json.dumps(data)}]}]}


class Feed:
    def __init__(self, events, *, down=False):
        self.body, self.down, self.urls = json.dumps({"events": events}).encode(), down, []

    def open(self, request, timeout=None):
        self.urls.append((request.full_url, request.get_header("User-agent")))
        if self.down:
            raise OSError("offline")
        return io.BytesIO(self.body)


EVENTS: list[dict[str, Any]] = [
    {"year": 2004, "text": "A world event happens in Peru", "pages": [{"title": "Peru", "description": "Country"}]},
    {"year": 1994, "text": "Nelson Mandela opens something in Pretoria", "pages": []},
    {"year": 1953, "text": "The Queen visits Wales", "pages": []},
    {"year": 1921, "text": "A treaty is signed", "pages": [{"titles": {"normalized": "Anglo-Irish Treaty"},
                                                              "description": "1921 treaty between the United Kingdom and Ireland"}]},
]


class TriviaTestCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.path = folder / "trivia.sqlite3"
        self.enterContext(patch.object(trivia, "PATH", self.path))
        self.enterContext(patch.object(history, "DATABASE", folder / "conversations.sqlite3"))
        self.enterContext(patch.object(household_settings, "PATH", folder / "household.json"))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("declan.ai.ai_pricing.rate_pair", return_value=(1, 1)))
        self.enterContext(patch("declan.ai.ai_pricing.charge", return_value=1500))
        self.config = {"model": "gpt-5-mini", "profile": {}, "key": "k", "monthly": 20_000_000, "ceiling": 50_000}

    def ask(self, kind, topic=None, *, answers, now=NOW, config="default"):
        send = Mock(side_effect=[reply(answer) for answer in answers])
        text = trivia.answer((kind, topic), now=now, config=self.config if config == "default" else config,
                             send=send, choose=FIRST)
        return text, send


class MatchTests(TriviaTestCase):
    def test_phrases(self):
        cases = {"Tell me an interesting fact": ("fact", None), "tell me a fact about sharks": ("fact", "sharks"),
                 "tell me something interesting about the moon": ("fact", "moon"),
                 "Tell me a joke.": ("joke", None), "tell me a joke about braais": ("joke", "braais"),
                 "make me laugh": ("joke", None), "What happened on this day?": ("history",),
                 "what happened today in history": ("history",), "on this day in history": ("history",),
                 "turn on the lights": None, "play another one": None, "another one": None}
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(trivia.match(phrase, now=NOW), expected)

    def test_another_one_repeats_the_last_kind_for_ten_minutes(self):
        self.ask("joke", "braais", answers=[{"joke": "Why did the braai cross the road?"}])
        self.assertEqual(trivia.match("another one", now=NOW + 60), ("joke", "braais"))
        self.assertIsNone(trivia.match("another one", now=NOW + 11 * 60))


class FactAndJokeTests(TriviaTestCase):
    def test_fact_is_sass_then_the_fact(self):
        text, send = self.ask("fact", "sharks", answers=[{"sass": "Fin-tastic news, boet.",
                                                           "fact": "Sharks have been around longer than trees"}])
        self.assertEqual(text, "Fin-tastic news, boet. Sharks have been around longer than trees.")
        body = send.call_args.args[0]
        self.assertIn("about sharks", body["instructions"])
        self.assertIn("no made-up numbers", body["instructions"])
        self.assertTrue(0 < trivia.month_spent(now=NOW) <= 1500)

    def test_sass_with_numbers_is_replaced_and_unsure_is_honest(self):
        text, _ = self.ask("fact", answers=[{"sass": "99% of people don't know this.", "fact": "Owls can't move their eyes."}])
        self.assertEqual(text, "Right, brain food. Owls can't move their eyes.")
        text, _ = self.ask("fact", "quantum knitting", answers=[{"unsure": True}])
        self.assertIn("not making it up", text)

    def test_nothing_told_twice_on_the_same_topic(self):
        self.ask("joke", "braais", answers=[{"joke": "The braai is the only fire we start on purpose."}])
        text, send = self.ask("joke", "braais", answers=[{"joke": "The braai is the only fire we start on purpose!"},
                                                          {"joke": "Charcoal never lies."}], now=NOW + 60)
        self.assertEqual(text, "Charcoal never lies.")
        self.assertIn("The braai is the only fire", send.call_args_list[0].args[0]["instructions"])  # asked to avoid it
        # A different topic is its own list.
        text, _ = self.ask("joke", "sharks", answers=[{"joke": "The braai is the only fire we start on purpose."}])
        self.assertTrue(text)

    def test_jokes_follow_the_sliders(self):
        from declan.turn import personality_dials
        clean = {**personality_dials.dials("household"), "swearing": 1}
        with patch.object(personality_dials, "dials", return_value=clean):
            text, send = self.ask("joke", answers=[{"joke": "Bloody hell, the fridge is running again."},
                                                    {"joke": "The fridge is running again. Go catch it."}])
        self.assertEqual(text, "The fridge is running again. Go catch it.")
        self.assertIn("Swearing: none at all.", send.call_args_list[0].args[0]["instructions"])

    def test_no_ai_uses_built_in_ones_and_a_topic_says_so(self):
        text, send = self.ask("joke", answers=[], config=None)
        self.assertIn(text, trivia.FALLBACK["joke"])
        send.assert_not_called()
        text, _ = self.ask("fact", "sharks", answers=[], config=None)
        self.assertIn("can't look up a fact about sharks", text)

    def test_own_budget_slice(self):
        with patch.dict(os.environ, {trivia.BUDGET_ENVIRONMENT: "0"}):
            text, send = self.ask("joke", answers=[{"joke": "x"}])
        send.assert_not_called()
        self.assertIn(text, trivia.FALLBACK["joke"])
        self.assertEqual(trivia.spend_summary(now=NOW)["budget_micro_usd"], 500_000)


class OnThisDayTests(TriviaTestCase):
    def test_order_uk_then_south_africa_then_world(self):
        events = [(event["year"], event["text"], " ".join(page.get("description", "") for page in event["pages"]))
                  for event in EVENTS]
        self.assertEqual([year for year, _, _ in trivia.order(events)], [1953, 1921, 1994, 2004])

    def test_south_africa_when_nothing_uk_and_the_world_when_neither(self):
        self.assertEqual(trivia.order([(1, "In Peru", ""), (2, "In Durban", "")])[0][0], 2)
        self.assertEqual(trivia.order([(1, "In Peru", ""), (2, "In Chile", "")])[0][0], 1)

    def test_says_the_source_exactly_caches_and_another_moves_on(self):
        feed = Feed(EVENTS)
        first = trivia.answer(("history",), now=NOW, opener=feed, choose=FIRST)
        self.assertEqual(first, "History lesson. On this day in 1953: The Queen visits Wales.")
        self.assertIn("/feed/onthisday/events/12/06", feed.urls[0][0])
        self.assertIn("Declan", feed.urls[0][1])
        self.assertEqual(trivia.match("another one", now=NOW + 30), ("history",))
        second = trivia.answer(("history",), now=NOW + 30, opener=Feed([], down=True), choose=FIRST)
        self.assertEqual(second, "History lesson. On this day in 1921: A treaty is signed.")  # from the cache
        self.assertEqual(len(feed.urls), 1)

    def test_source_down_says_so(self):
        text = trivia.answer(("history",), now=NOW, opener=Feed([], down=True), choose=FIRST)
        self.assertIn("history books are offline", text)


class TurnWiringTests(unittest.TestCase):
    def test_reply_goes_through_the_turn(self):
        from declan.core.execution_results import Outcome
        from declan.turn import turn_http_entry
        services = Mock()
        services.read_guest_mode.return_value = "off"
        with patch.object(trivia, "answer", return_value="Owls can't move their eyes.") as answer:
            result = turn_http_entry._trivia(("fact", None), services)
        self.assertEqual((result.reply, result.outcome), ("Owls can't move their eyes.", Outcome.CHAT_ANSWER))
        answer.assert_called_once_with(("fact", None), guest=False)


if __name__ == "__main__":
    unittest.main()
