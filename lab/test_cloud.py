import json
import os
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from PIL import Image

from . import assistant

GOOD = {
    "title": "RL low-pass",
    "netlist": "V1 in 0 0\nL1 in out 100m\nR1 out 0 1k",
    "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
    "other_circuits": [{"figure": "Fig. 2", "netlist": "V1 in 0 0\nR1 in out 1k\nC1 out 0 1u"}],
}


def reply(obj, fence=False):
    text = json.dumps(obj)
    if fence:
        text = "```json\n" + text + "\n```"
    response = MagicMock()
    response.json.return_value = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    return response


@patch.dict(os.environ, {"ENABLE_GEMINI": "1", "GEMINI_API_KEY": "test-key"})
class CloudVisionTests(SimpleTestCase):
    def test_disabled_without_key(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertFalse(assistant.cloud_enabled())

    @patch("lab.assistant.requests.post")
    def test_json_reply_and_image_part(self, post):
        post.return_value = reply(GOOD, fence=True)
        data = assistant.cloud("read", [Image.new("RGB", (8, 8))], True)
        self.assertEqual(data["title"], "RL low-pass")
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        self.assertIn("inline_data", body["contents"][0]["parts"][1])
        self.assertEqual(post.call_args.kwargs["headers"]["x-goog-api-key"], "test-key")

    @patch("lab.assistant.requests.post")
    def test_bad_reply_raises_value_error(self, post):
        post.return_value.json.return_value = {"candidates": []}
        with self.assertRaises(ValueError):
            assistant.cloud("read", [], True)

    @patch("lab.assistant.vision")
    def test_self_check_repairs_once(self, vision):
        vision.return_value = GOOD
        notes = []
        broken = {"netlist": "V1 in 0 0\nR1 in", "config": {}}
        fixed = assistant.self_check("read", [], broken, notes)
        self.assertEqual(fixed["netlist"], GOOD["netlist"])
        self.assertEqual(vision.call_count, 1)
        self.assertTrue(notes)

    @patch("lab.assistant.vision")
    def test_self_check_keeps_valid_netlist(self, vision):
        self.assertEqual(assistant.self_check("read", [], GOOD, []), GOOD)
        vision.assert_not_called()
