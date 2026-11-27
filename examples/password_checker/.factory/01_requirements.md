# Requirements Specification: Password Strength Checker

## 1. Problem Summary & Goals
Users need a reliable, programmatic way to assess the strength of passwords in Python applications. 
The goal is to provide a Python module `password_checker.py` with a main function `check_strength(password)` that evaluates a password against standard security heuristics (length, character variety, common patterns, etc.) and returns a score (0-4), a descriptive label (`weak`, `fair`, `good`, `strong`), and actionable feedback messages. Additionally, comprehensive unit tests must be provided.

## 2. Functional Requirements
- **FR-1:** Provide a module named `password_checker.py`.
- **FR-2:** Expose a public function `check_strength(password: str) -> dict` (or tuple/object containing score, label, feedback). Let's standardize the return format as a dictionary:
  ```python
  {
      "score": int,      # 0 to 4
      "label": str,      # "weak", "fair", "good", "strong"
      "feedback": list   # list of str containing suggestions/warnings
  }
  ```
- **FR-3:** Scoring criteria (0-4 scale, similar to Zxcvbn or standard entropy/heuristic checkers):
  - **Score 0 (Weak):** Empty password, very short (< 6 characters), or consists entirely of repeated characters / very common sequences.
  - **Score 1 (Weak/Fair):** Short passwords (6-7 chars) or missing variety (only lowercase or only numbers).
  - **Score 2 (Fair):** Moderate length (8+ chars) with at least two character types (e.g. letters and numbers).
  - **Score 3 (Good):** Good length (10+ chars) with mixed case, numbers, and/or symbols.
  - **Score 4 (Strong):** Robust length (12+ chars), containing uppercase, lowercase, numbers, and special symbols, without obvious patterns.
- **FR-4:** Feedback generation:
  - Provide specific, constructive feedback strings (e.g., "Password should be at least 8 characters long", "Include uppercase letters", "Include numbers", "Include special characters", "Avoid common keyboard patterns").

## 3. Edge Cases & Validation Rules
- **Non-string inputs:** If `password` is `None` or not a `str`, raise a `TypeError` or handle gracefully with score 0 and feedback. Raising `TypeError` or returning score 0 with appropriate feedback should be tested. Let's raise `TypeError` for non-string inputs.
- **Empty string (`""`):** Score `0`, label `"weak"`, feedback indicating password cannot be empty.
- **Whitespace-only passwords:** Score `0` or `1`, with feedback warning about whitespace/spaces.
- **Extremely long passwords:** Handle gracefully without performance degradation (e.g., up to 1000+ characters).

## 4. Acceptance Criteria
- **AC-1:** `password_checker.py` exists and is importable.
- **AC-2:** `check_strength(password)` correctly evaluates passwords and returns a dictionary with keys `score`, `label`, and `feedback`.
- **AC-3:** Scores strictly fall within `0 <= score <= 4`.
- **AC-4:** Labels correspond correctly to scores:
  - 0, 1 -> `"weak"` or `"fair"` (let's define: 0 = "weak", 1 = "weak" or "fair", 2 = "fair", 3 = "good", 4 = "strong"). Let's map explicitly:
    - 0: `"weak"`
    - 1: `"weak"` (or `"fair"`)
    - 2: `"fair"`
    - 3: `"good"`
    - 4: `"strong"`
- **AC-5:** Unit tests cover edge cases (empty strings, short passwords, strong passwords, non-string inputs) and pass successfully via `pytest`.
