"""
app/services/sm2.py

Pure implementation of the SM-2 spaced-repetition algorithm.
Same algorithm used by Anki.

Rating scale (maps from frontend buttons):
  0 = Again   (complete blackout)
  1 = Hard    (significant difficulty)
  2 = Good    (correct with effort)
  3 = Easy    (perfect recall)
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass
class SM2Result:
    ease_factor:  float   # new EF (≥1.3)
    interval:     int     # days until next review
    repetitions:  int     # successful reviews in a row
    due_date:     datetime


def review(
    rating: int,          # 0-3
    ease_factor: float,   # current EF (default 2.5)
    interval: int,        # current interval in days
    repetitions: int,     # current streak
) -> SM2Result:
    """
    Apply one SM-2 review step and return the updated scheduling values.
    """
    # Clamp rating
    q = max(0, min(3, rating))

    if q < 1:
        # Again — reset streak
        new_reps     = 0
        new_interval = 1
    else:
        # Correct response
        if repetitions == 0:
            new_interval = 1
        elif repetitions == 1:
            new_interval = 6
        else:
            new_interval = round(interval * ease_factor)
        new_reps = repetitions + 1

    # Update ease factor (SM-2 formula)
    new_ef = ease_factor + (0.1 - (3 - q) * (0.08 + (3 - q) * 0.02))
    new_ef = max(1.3, round(new_ef, 4))

    now      = datetime.now(timezone.utc)
    due_date = now + timedelta(days=new_interval)

    return SM2Result(
        ease_factor  = new_ef,
        interval     = new_interval,
        repetitions  = new_reps,
        due_date     = due_date,
    )
