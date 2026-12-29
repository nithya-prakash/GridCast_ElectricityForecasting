"""Each promotion rule must be able to stop a model on its own."""

import numpy as np
import pandas as pd
import pytest

from gridcast.mlops.promotion import decide

PRICE = pd.Series(np.linspace(-20, 180, 672))  # 67 negative hours
NEGATIVE, HIGH = PRICE < 0, PRICE >= PRICE.quantile(0.95)
CHAMPION = PRICE + 10


def off_by(miss, **special):
    predicted = PRICE + miss
    for hours, value in special.values():
        predicted[hours] = PRICE[hours] + value
    return predicted


@pytest.mark.parametrize(
    "new, fair, failed, broken",
    [
        (off_by(9), True, 0, None),
        (off_by(9.95), True, 0, "overall"),  # better, but by less than 1%
        (off_by(10), True, 0, "overall"),  # the same model again
        (off_by(9, negative=(NEGATIVE, 10.4)), True, 0, None),  # 4% worse there: allowed
        (off_by(5, negative=(NEGATIVE, 11)), True, 0, "negative prices"),
        (off_by(5, high=(HIGH, 11)), True, 0, "high prices"),
        (off_by(5), False, 0, "fair comparison"),
        (off_by(5), True, 1, "clean data"),
    ],
)
def test_one_broken_rule_is_enough(new, fair, failed, broken):
    result = decide(PRICE, new, CHAMPION, fair, failed)
    assert [name for name, rule in result["rules"].items() if not rule["passed"]] == (
        [broken] if broken else []
    )
    assert result["promote"] == (broken is None)


def test_a_few_negative_hours_decide_nothing():
    price = pd.Series(np.linspace(-1, 200, 672))
    result = decide(price, price + 5, price + 10, True, 0)
    assert "not checked" in result["rules"]["negative prices"]["note"]
