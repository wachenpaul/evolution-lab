import sys


def run(case, repo, assets):
    assert (assets / 'note.txt').read_bytes() == b'assets reach the driver'
    sys.path.insert(0, str(repo))
    import stats
    return stats.median(case['values'])
