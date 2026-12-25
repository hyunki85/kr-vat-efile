import copy
import json
from pathlib import Path

import pytest

EXAMPLE = json.loads((Path(__file__).parent.parent / "examples/restaurant.json").read_text(encoding="utf8"))


@pytest.fixture
def data():
    return copy.deepcopy(EXAMPLE)


@pytest.fixture
def built(data):
    from krvat import build_filing
    return build_filing(data)
