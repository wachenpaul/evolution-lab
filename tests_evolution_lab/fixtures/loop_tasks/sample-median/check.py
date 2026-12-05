import statistics


def build(rng):
    cases, expected = [], {}
    for index in range(30):
        values = [rng.randint(-50, 50) for _ in range(rng.randint(1, 9))]
        cases.append({'name': f'random-{index}', 'values': values})
        expected[f'random-{index}'] = float(statistics.median(values))
    cases.append({'name': 'even-odd-sum', 'values': [1, 2]})
    expected['even-odd-sum'] = 1.5
    return cases, expected, {'note.txt': b'assets reach the driver'}


def compare(case, observation, expected):
    return None if observation == expected else f'expected {expected!r}, got {observation!r}'
