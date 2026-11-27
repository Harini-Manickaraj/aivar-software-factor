"""Password Strength Checker Module.

Provides functions to evaluate password strength based on length, character
variety, and common weakness heuristics, returning a score (0-4), label,
and actionable feedback.
"""

import re
from typing import Any, Dict, List

# Common weak patterns or sequences to detect
COMMON_SEQUENCES = [
    "123456",
    "12345678",
    "123456789",
    "qwerty",
    "password",
    "admin",
    "welcome",
    "letmein",
    "abc123",
]


def _check_length(password: str) -> tuple[int, List[str]]:
    """Evaluates password length and returns points (0-2) and length feedback."""
    feedback = []
    length = len(password)

    if length == 0:
        feedback.append("Password cannot be empty.")
        return 0, feedback
    elif length < 6:
        feedback.append("Password is too short. Use at least 8-12 characters.")
        return 0, feedback
    elif length < 8:
        feedback.append("Password should be at least 8 characters long.")
        return 1, feedback
    elif length < 10:
        return 2, feedback
    elif length < 12:
        return 3, feedback
    else:
        return 4, feedback


def _check_variety(password: str) -> tuple[int, List[str]]:
    """Evaluates character variety (lowercase, uppercase, digits, symbols)."""
    feedback = []
    variety_score = 0

    has_lower = bool(re.search(r"[a-z]", password))
    has_upper = bool(re.search(r"[A-Z]", password))
    has_digit = bool(re.search(r"\d", password))
    has_symbol = bool(re.search(r"[!@#\$%\^&\*\(\)_\+\-=\[\]\{\};':\",\./<>?~`\\|]", password))

    if not has_lower:
        feedback.append("Include lowercase letters (a-z).")
    else:
        variety_score += 1

    if not has_upper:
        feedback.append("Include uppercase letters (A-Z).")
    else:
        variety_score += 1

    if not has_digit:
        feedback.append("Include numbers (0-9).")
    else:
        variety_score += 1

    if not has_symbol:
        feedback.append("Include special characters (e.g. !@#$%).")
    else:
        variety_score += 1

    # Map variety count (0-4) to a 0-2 contribution if needed, or use directly
    return variety_score, feedback


def _check_patterns(password: str) -> List[str]:
    """Detects common patterns, repetitions, or predictable sequences."""
    feedback = []
    lower_pw = password.lower()

    # Check common sequences
    for seq in COMMON_SEQUENCES:
        if seq in lower_pw:
            feedback.append("Avoid common dictionary words or predictable sequences.")
            break

    # Check repetitive characters (e.g. "aaaa", "1111")
    if re.search(r"(.)\1{2,}", password):
        feedback.append("Avoid repeating characters consecutively.")

    return feedback


def _score_to_label(score: int) -> str:
    """Maps an integer score (0-4) to a descriptive label."""
    if score <= 1:
        return "weak"
    elif score == 2:
        return "fair"
    elif score == 3:
        return "good"
    else:
        return "strong"


def check_strength(password: str) -> Dict[str, Any]:
    """Evaluates the strength of a given password based on length, character variety,

    and common weakness heuristics.

    Args:
        password (str): The password string to evaluate.

    Returns:
        dict: A dictionary containing:
            - "score" (int): Integer score from 0 to 4.
            - "label" (str): Descriptive label ("weak", "fair", "good", "strong").
            - "feedback" (list of str): Actionable suggestions or warnings.

    Raises:
        TypeError: If password is not a string.
    """
    if password is None or not isinstance(password, str):
        raise TypeError("Password must be a string.")

    if len(password) == 0:
        return {
            "score": 0,
            "label": "weak",
            "feedback": ["Password cannot be empty."],
        }

    length_points, length_feedback = _check_length(password)
    variety_count, variety_feedback = _check_variety(password)
    pattern_feedback = _check_patterns(password)

    # Combine feedback
    feedback = []
    # Deduplicate feedback while preserving order
    seen = set()
    for item in length_feedback + variety_feedback + pattern_feedback:
        if item not in seen:
            seen.add(item)
            feedback.append(item)

    # Calculate overall score (0 to 4)
    # Base score heuristics:
    # Length contributes up to 4 points (capped at 4)
    # Variety contributes up to 4 points
    # Let's synthesize a balanced score from 0 to 4:
    # - Length: <8 (0), 8-9 (1), 10-11 (2), 12+ (3)
    # - Variety: 1-2 types (0), 3 types (1), 4 types (2)
    # Combined raw points mapped to 0-4.

    raw_score = 0
    length = len(password)

    if length >= 12:
        raw_score += 2
    elif length >= 8:
        raw_score += 1

    raw_score += max(0, variety_count - 1)  # 4 types adds 3, 3 types adds 2, etc.

    if pattern_feedback:
        raw_score = max(0, raw_score - 1)

    # Ensure score is strictly between 0 and 4
    # If empty or extremely short (<6), force score 0 or 1
    if length < 6:
        score = 0
    else:
        score = min(4, max(0, raw_score))

    # Adjust label
    label = _score_to_label(score)

    return {"score": score, "label": label, "feedback": feedback}
