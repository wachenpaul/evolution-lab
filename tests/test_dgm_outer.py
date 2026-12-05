"""Regression tests for parent selection in DGM_outer.choose_selfimproves."""
import importlib
import json
import random
import sys
import types

import pytest


@pytest.fixture
def dgm_outer(monkeypatch):
    # self_improve_step pulls in the SWE-bench harness and model clients; parent
    # selection does not need them. utils.docker_utils needs the docker package.
    stub = types.ModuleType('self_improve_step')
    stub.self_improve = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, 'self_improve_step', stub)
    if 'docker' not in sys.modules:
        try:
            importlib.import_module('docker')
        except ImportError:
            monkeypatch.setitem(sys.modules, 'docker', types.ModuleType('docker'))
    monkeypatch.delitem(sys.modules, 'DGM_outer', raising=False)
    return importlib.import_module('DGM_outer')


def write_archive(tmp_path, entries):
    """entries: list of (commit, parent, accuracy, resolved, unresolved, empty)."""
    for commit, parent, accuracy, resolved, unresolved, empty in entries:
        (tmp_path / commit).mkdir()
        metadata = {'overall_performance': {
            'accuracy_score': accuracy,
            'total_resolved_ids': resolved,
            'total_unresolved_ids': unresolved,
            'total_emptypatch_ids': empty,
        }}
        if parent is not None:
            metadata['parent_commit'] = parent
        (tmp_path / commit / 'metadata.json').write_text(json.dumps(metadata))
    return [entry[0] for entry in entries]


def test_cli_accepts_best_as_its_own_choice(dgm_outer, monkeypatch, tmp_path):
    def stop_after_parsing(*args, **kwargs):
        raise SystemExit('parsed')

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dgm_outer, 'initialize_run', stop_after_parsing)
    monkeypatch.setattr(sys, 'argv', ['DGM_outer.py', '--choose_selfimproves_method', 'best'])
    with pytest.raises(SystemExit) as raised:
        dgm_outer.main()
    assert raised.value.code == 'parsed'


def test_best_selects_highest_scores_first(dgm_outer, tmp_path):
    archive = write_archive(tmp_path, [
        ('initial', None, 0.2, ['a'], ['b'], []),
        ('low', 'initial', 0.1, [], ['a', 'b'], []),
        ('high', 'initial', 0.9, ['a', 'b'], ['c'], []),
    ])
    random.seed(0)
    entries = dgm_outer.choose_selfimproves(str(tmp_path), archive, 2, method='best', polyglot=True)
    assert [parent for parent, _ in entries] == ['high', 'initial']


def test_fully_solved_parent_is_skipped_instead_of_crashing(dgm_outer, tmp_path, monkeypatch):
    archive = write_archive(tmp_path, [('initial', None, 1.0, ['a', 'b'], [], [])])
    monkeypatch.setattr(dgm_outer, 'any_exceeding_context_length', lambda *args: False)
    # Force past the stochastic special entries so the unresolved branch is reached.
    monkeypatch.setattr(dgm_outer.random, 'random', lambda: 0.99)
    assert dgm_outer.choose_selfimproves(str(tmp_path), archive, 3, method='random') == []


def test_empty_archive_returns_no_entries(dgm_outer, tmp_path):
    for method in ('random', 'score_prop', 'score_child_prop', 'best'):
        assert dgm_outer.choose_selfimproves(str(tmp_path), [], 2, method=method) == []
    assert dgm_outer.choose_selfimproves(str(tmp_path), [], 2, run_baseline='no_darwin') == []
