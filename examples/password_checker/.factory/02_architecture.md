# Architecture Specification: Password Strength Checker

## 1. File Layout
The project workspace root will contain the following files:
```
password_checker.py
test_password_checker.py
requirements.txt
```

- `password_checker.py`: Core module implementing password evaluation logic.
- `test_password_checker.py`: Comprehensive unit test suite using `pytest`.
- `requirements.txt`: Project dependencies (e.g., `pytest`).

---

## 2. Module Design: `password_checker.py`

### 2.1 Public API Signatures

```python
from typing import Dict, List, Any

def check_strength(password: str) -> Dict[str, Any]:
    """
    Evaluates the strength of a given password based on length, character variety,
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
    pass
```

### 2.2 Internal Helper Functions (Suggested)

- `_check_length(password: str) -> int`: Evaluates length contribution.
- `_check_variety(password: str) -> int`: Checks for lowercase, uppercase, digits, and special characters.
- `_check_patterns(password: str) -> List[str]`: Detects common sequences, repetitions, or keyboard patterns.
- `_score_to_label(score: int) -> str`: Maps integer score (0-4) to label string.

### 2.3 Scoring & Label Mapping Rules
- **Score 0**: Label `"weak"`
- **Score 1**: Label `"weak"`
- **Score 2**: Label `"fair"`
- **Score 3**: Label `"good"`
- **Score 4**: Label `"strong"`

---

## 3. Error Handling Strategy

1. **Non-String Input**: 
   - If `password` is `None` or an instance of any type other than `str`, raise a `TypeError("Password must be a string")`.
2. **Empty String (`""`)**:
   - Returns score `0`, label `"weak"`, and feedback `["Password cannot be empty."]`.
3. **Whitespace handling**:
   - Leading/trailing whitespace or spaces within passwords are analyzed. Feedback may warn against excessive spaces if appropriate.

---

## 4. Test Suite Design: `test_password_checker.py`

Using `pytest`, the test suite will cover:
1. **Empty Password**: Verifies score 0, label `"weak"`, and appropriate feedback.
2. **Non-String Inputs**: Verifies `TypeError` is raised for `None`, `int`, `list`, etc.
3. **Short / Weak Passwords**: Passwords under 6 characters (e.g., `"abc"`, `"12345"`).
4. **Fair Passwords**: Passwords with moderate length or limited character sets (e.g., `"password123"`, `"abcdefgh"`).
5. **Good Passwords**: Passwords with good length and mixed character types (e.g., `"P@ssw0rd99"`).
6. **Strong Passwords**: Passwords meeting high entropy and complexity standards (e.g., `"C0mpl3x!P@ss#2024"`).
7. **Feedback Content**: Verifies specific feedback messages are returned for missing criteria (e.g., missing uppercase, missing numbers, missing special characters).
