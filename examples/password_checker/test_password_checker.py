"""Unit tests for password_checker.py using unittest."""

import unittest
from password_checker import check_strength


class TestPasswordChecker(unittest.TestCase):
    """Test suite for password_checker module."""

    def test_non_string_input(self):
        """Verify TypeError is raised for non-string inputs."""
        with self.assertRaises(TypeError):
            check_strength(None)  # type: ignore

        with self.assertRaises(TypeError):
            check_strength(12345)  # type: ignore

        with self.assertRaises(TypeError):
            check_strength(["password"])  # type: ignore

    def test_empty_password(self):
        """Verify handling of empty string."""
        result = check_strength("")
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["label"], "weak")
        self.assertIn("Password cannot be empty.", result["feedback"])

    def test_short_password(self):
        """Verify handling of short passwords (< 6 chars)."""
        result = check_strength("abc")
        self.assertEqual(result["score"], 0)
        self.assertEqual(result["label"], "weak")
        self.assertTrue(any("short" in f.lower() for f in result["feedback"]))

    def test_fair_password(self):
        """Verify handling of moderate passwords."""
        result = check_strength("password123")
        self.assertGreaterEqual(result["score"], 1)
        self.assertIn(result["label"], ["weak", "fair"])
        self.assertTrue(any("sequence" in f.lower() or "uppercase" in f.lower() or "special" in f.lower() for f in result["feedback"]))

    def test_good_password(self):
        """Verify handling of good passwords."""
        result = check_strength("P@ssw0rd99")
        self.assertGreaterEqual(result["score"], 3)
        self.assertIn(result["label"], ["good", "strong"])

    def test_strong_password(self):
        """Verify handling of robust strong passwords."""
        result = check_strength("C0mpl3x!P@ss#2024")
        self.assertEqual(result["score"], 4)
        self.assertEqual(result["label"], "strong")
        self.assertIsInstance(result["feedback"], list)

    def test_character_variety_feedback(self):
        """Verify specific feedback for missing character types."""
        # Only lowercase letters
        result = check_strength("abcdefghijk")
        feedback = result["feedback"]
        self.assertTrue(any("uppercase" in f.lower() for f in feedback))
        self.assertTrue(any("numbers" in f.lower() for f in feedback))
        self.assertTrue(any("special" in f.lower() for f in feedback))

    def test_pattern_and_repetition_feedback(self):
        """Verify feedback for common patterns and character repetition."""
        result = check_strength("aaaa123456")
        feedback = result["feedback"]
        self.assertTrue(any("repeating" in f.lower() or "sequence" in f.lower() or "dictionary" in f.lower() for f in feedback))


if __name__ == "__main__":
    unittest.main()
