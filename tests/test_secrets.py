import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from toolledger.secrets import classify_secret, is_placeholder, length_class


class SecretClassificationTests(unittest.TestCase):
    def test_key_name_detection(self):
        self.assertEqual(classify_secret("OPENAI_API_KEY", "abc12345")[0], "api_key")
        self.assertEqual(classify_secret("DB_PASSWORD", "hunter2hunter")[0], "password")
        self.assertEqual(classify_secret("MY_TOKEN", "abc12345")[0], "token")
        self.assertEqual(classify_secret("Authorization", "abc12345")[0], "bearer_token")

    def test_value_shape_detection_with_innocent_key(self):
        self.assertEqual(classify_secret("REGION", "sk-abcdefgh12345678")[0], "api_key")
        self.assertEqual(classify_secret("NOTE", "ghp_abcdefgh12345678")[0], "token")
        self.assertEqual(
            classify_secret("KEY_FILE", "-----BEGIN PRIVATE KEY-----")[0], "private_key"
        )

    def test_innocent_values_not_flagged(self):
        self.assertIsNone(classify_secret("REGION", "us-east-1"))
        self.assertIsNone(classify_secret("LOG_LEVEL", "debug"))
        self.assertIsNone(classify_secret("API_KEY", ""))
        self.assertIsNone(classify_secret("API_KEY", None))
        self.assertIsNone(classify_secret("API_KEY", True))

    def test_placeholders_not_flagged(self):
        for value in ("${API_KEY}", "$API_KEY", "<your key>", "your-api-key", "changeme"):
            with self.subTest(value=value):
                self.assertTrue(is_placeholder(value))
                self.assertIsNone(classify_secret("API_KEY", value))

    def test_length_classes(self):
        self.assertEqual(length_class("abc"), "short")
        self.assertEqual(length_class("a" * 16), "medium")
        self.assertEqual(length_class("a" * 64), "long")


if __name__ == "__main__":
    unittest.main()
