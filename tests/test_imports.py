"""Tests for package and subpackage imports."""

import importlib

import pytest

import modelship

SUBPACKAGES = [
    "modelship.bench",
    "modelship.candidate",
    "modelship.cli",
    "modelship.contracts",
    "modelship.data",
    "modelship.deploy",
    "modelship.gates",
    "modelship.monitor",
    "modelship.preprocess",
    "modelship.receipts",
    "modelship.serve",
    "modelship.train",
]


def test_top_level_exports() -> None:
    assert isinstance(modelship.__version__, str)
    assert modelship.__version__ != ""
    assert callable(modelship.load_config)
    assert callable(modelship.configure_logging)


@pytest.mark.parametrize("module_name", SUBPACKAGES)
def test_subpackage_imports(module_name: str) -> None:
    module = importlib.import_module(module_name)
    assert module.__name__ == module_name
