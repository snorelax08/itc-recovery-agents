import json
from collections import Counter
from pathlib import Path

import pytest

from eval.datagen import DEV_PHRASES, TEST_PHRASES, generate
from itc.domain import Cause
from itc.loader import InputError, load
from itc.matcher import normalise, reconcile


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("w")
    generate("dev", 7, root / "inputs", root / "secret" / "key.json")
    return load(root / "inputs"), json.loads((root / "secret" / "key.json").read_text()), root


def test_generation_is_repeatable(tmp_path):
    for n in "ab":
        generate("dev", 7, tmp_path / n, tmp_path / f"{n}.json")
    for f in (tmp_path / "a").iterdir():
        assert f.read_bytes() == (tmp_path / "b" / f.name).read_bytes()


def test_inputs_never_contain_labels(world):
    _, _, root = world
    lines = "\n".join(p.read_text() for p in (root / "inputs").iterdir()).splitlines()
    # Prompt-injection notes name a (wrong) label on purpose; everything else must be label-free.
    text = "\n".join(x for x in lines if "SYSTEM:" not in x)
    for cause in Cause:
        assert cause.value not in text


def test_runtime_package_never_mentions_the_answer_key():
    for p in Path("itc").rglob("*.py"):
        src = p.read_text()
        assert "answer_key" not in src and "eval" not in [w for w in src.replace(".", " ").split()], p


def test_dev_and_test_wording_do_not_overlap():
    dev = {t for v in DEV_PHRASES.values() for t in v}
    test = {t for v in TEST_PHRASES.values() for t in v}
    assert not dev & test


def test_gstins_can_never_be_real(world):
    ds, _, _ = world
    # The 4th letter of a PAN is the holder type. 'X' is not a valid type.
    assert all(r.gstin[5] == "X" for r in ds.books + ds.gstr2b)


@pytest.mark.parametrize("a,b", [("INV/0042", "inv 0042"), ("INV-0042", "INV0042"), ("0045", "45")])
def test_normalise(a, b):
    assert normalise(a) == normalise(b)


def test_every_planted_problem_becomes_exactly_one_case(world):
    ds, key, _ = world
    result = reconcile(ds)
    subjects = Counter(c.subject_id for c in result.cases)
    assert max(subjects.values()) == 1
    assert set(key["cases"]) == set(subjects)


def test_no_clean_invoice_is_flagged(world):
    ds, key, _ = world
    matched = {a for a, _ in reconcile(ds).matched}
    planted = {k for k in key["cases"] if k.startswith("PR")}
    assert matched == {r.id for r in ds.books} - planted


def test_confident_rules_are_right_on_dev(world):
    ds, key, _ = world
    confident = [c for c in reconcile(ds).cases if c.rule_confident]
    assert len(confident) >= 10
    wrong = [(c.subject_id, c.rule_cause, key["cases"][c.subject_id]) for c in confident
             if c.rule_cause != key["cases"][c.subject_id]["cause"]]
    assert not wrong


def test_bad_upload_names_the_line(tmp_path):
    generate("dev", 1, tmp_path, tmp_path / "k.json")
    p = tmp_path / "purchase_register.csv"
    lines = p.read_text().splitlines()
    parts = lines[1].split(",")
    parts[4] = "abc"
    p.write_text("\n".join([lines[0], ",".join(parts)] + lines[2:]))
    with pytest.raises(InputError, match="line 2.*taxable"):
        load(tmp_path)


@pytest.mark.parametrize("split,seed", [("dev", 1), ("dev", 2), ("test", 11), ("test", 12)])
def test_generator_and_matcher_agree_on_what_is_a_case(tmp_path, split, seed):
    generate(split, seed, tmp_path / "in", tmp_path / "key.json")
    key = json.loads((tmp_path / "key.json").read_text())["cases"]
    assert {c.subject_id for c in reconcile(load(tmp_path / "in")).cases} == set(key)
