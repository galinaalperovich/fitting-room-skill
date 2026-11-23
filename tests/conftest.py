import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
FIX = os.path.join(ROOT, "tests", "fixtures")
DEMO = os.path.join(ROOT, "examples", "demo")


def lines(name):
    return open(os.path.join(FIX, name), encoding="utf-8").read().splitlines()


@pytest.fixture
def demo_catalog():
    from fittingroom.catalog import Catalog
    return Catalog.load([os.path.join(DEMO, "skills")], [os.path.join(DEMO, "mcp_tools.json")])
