# Password Strength Checker (`password_checker.py`)

A lightweight, robust Python module for evaluating password strength based on length, character variety, and common weakness heuristics (patterns, character repetition).

---

## Project Overview & Features

`password_checker` assesses passwords against security best practices and returns a structured evaluation dictionary containing:
- **`score`**: An integer score ranging from `0` (extremely weak) to `4` (very strong).
- **`label`**: A descriptive strength label (`"weak"`, `"fair"`, `"good"`, `"strong"`).
- **`feedback`**: A list of actionable suggestions and warnings (e.g., missing uppercase letters, presence of common keyboard patterns, short length).

### Key Features
- **Deterministic Heuristic Evaluation**: Combines length scoring, character variety checks (lowercase, uppercase, digits, symbols), and detection of common weak patterns & excessive character repetition.
- **Strict Input Validation**: Raises `TypeError` for non-string inputs (`None`, `int`, `list`, etc.).
- **Graceful Edge-Case Handling**: Fully tested handling for empty strings (`""`), short passwords, and complex enterprise-grade passphrases.
- **Developer-Friendly**: Fully typed API and comprehensive unit test suite.

---

## Architecture & Module Breakdown

The project follows a clean, single-module architecture with supporting unit tests:

```
├── password_checker.py        # Core strength-checking module & heuristics
├── test_password_checker.py   # Comprehensive unit test suite (unittest / pytest)
├── requirements.txt           # Project dependencies
└── README.md                  # Project documentation
```

### Module API: `password_checker.py`

#### `check_strength(password: str) -> Dict[str, Any]`
Evaluates the given password string.

- **Parameters**: 
  - `password` (`str`): The password string to evaluate.
- **Returns**: 
  - `dict`: A dictionary structured as:
    ```python
    {
        "score": int,        # 0 to 4
        "label": str,        # "weak", "fair", "good", "strong"
        "feedback": list     # List of str suggestions/warnings
    }
    ```
- **Raises**: 
  - `TypeError`: If `password` is not a string (`None`, integer, etc.).

---

## Installation & Usage Examples

### Requirements
- Python 3.8+
- `pytest` (optional, for running automated tests)

### Installation
Clone or place `password_checker.py` in your Python project directory.

### Usage Example

```python
from password_checker import check_strength

# 1. Evaluate a weak password
result = check_strength("123456")
print(result)
# Output:
# {
#     'score': 0,
#     'label': 'weak',
#     'feedback': [
#         'Password is too short. Use at least 8-12 characters.',
#         'Include uppercase letters (A-Z).',
#         'Include special characters (!@#$...).',
#         'Password contains a common sequence or weak pattern.'
#     ]
# }

# 2. Evaluate a strong password
result = check_strength("C0mpl3x!P@ss#2024")
print(result)
# Output:
# {
#     'score': 4,
#     'label': 'strong',
#     'feedback': []
# }

# 3. Handling invalid inputs
try:
    check_strength(None)
except TypeError as e:
    print(e)  # Output: Password must be a string.
```

---

## How to Run the Automated Test Suite

The test suite covers empty strings, short passwords, character variety feedback, pattern/repetition warnings, and invalid input types.

Run tests using `pytest` or Python's built-in `unittest`:

### Using `pytest`
```bash
pytest test_password_checker.py -v
```

### Using Python `unittest`
```bash
python3 -m unittest test_password_checker.py -v
```
