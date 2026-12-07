"""Contract tests for the seven-day History list."""
from pathlib import Path
import unittest

JS = (Path(__file__).resolve().parents[1] / "custom_components/declan_two/frontend/panel.js").read_text()
TIMELINE = JS.split("  async loadTimeline() {", 1)[1].split("  async loadLearnedIntents() {", 1)[0]
HISTORY = JS.split('id="panel-conversations"', 1)[1].split('id="panel-players"', 1)[0]


class UnifiedTimelineTests(unittest.TestCase):
    def test_initial_mount_activates_selected_tab(self):
        self.assertIn("this.selectTab('overview');", JS)
        self.assertIn("panel.hidden = panel.id !== 'panel-' + name;", JS)
        self.assertIn("this.closePageMenu();", JS)

    def test_history_is_the_conversation_list_without_recordings(self):
        self.assertIn('class="timeline-list"', HISTORY)
        self.assertNotIn("Saved phrase corrections", HISTORY)
        self.assertNotIn("voice-review", TIMELINE)
        self.assertNotIn("recording_ids", TIMELINE)
        self.assertIn("Date.now() - 7 * 24 * 60 * 60 * 1000", TIMELINE)
        self.assertIn("Nothing from the last 7 days.", TIMELINE)

    def test_each_request_can_teach_declan(self):
        for section in ("Teach Declan", "Declan's response"):
            self.assertIn(section, TIMELINE)
        self.assertIn("train.disabled = !verified;", TIMELINE)
        self.assertIn("{turn_id:turnId, target:corrected}", TIMELINE)
        self.assertIn("item.speaker", TIMELINE)  # who spoke, from Ground Control

    def test_settings_does_not_duplicate_review(self):
        settings = JS.split('id="panel-settings"', 1)[1].split('id="panel-updates"', 1)[0]
        self.assertNotIn("Reviewed recordings</h3>", settings)
        # The all-time learned-commands manager (#98) is not a review duplicate:
        # recordings are taught on the timeline, every learned phrase is managed here.
        self.assertIn("Refresh learned commands", settings.split("settings-section--music", 1)[0])
        self.assertNotIn("Conversation archive</h3>", settings)
        self.assertIn('class="page-navigation" aria-label="Declan pages" hidden', JS)


if __name__ == "__main__":
    unittest.main()
