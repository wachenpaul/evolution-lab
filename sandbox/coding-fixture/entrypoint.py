#!/usr/bin/python3.13 -ISB
"""Bound the trusted coding fixture's stdin and invoke the reviewed program."""

import json
import sys


def main():
    if sys.argv[1:] != ['fixture-v1']:
        return 2
    raw = sys.stdin.buffer.read(16_385)
    if len(raw) > 16_384:
        return 2
    try:
        envelope = json.loads(raw)
        if (type(envelope) is not dict or set(envelope) != {'schema_version', 'case_id', 'inputs'}
                or type(envelope['schema_version']) is not int or envelope['schema_version'] != 1
                or envelope['case_id'] != 'coding-fixture-v1' or type(envelope['inputs']) is not dict
                or set(envelope['inputs']) != {'challenge'} or type(envelope['inputs']['challenge']) is not str):
            return 2
        challenge = json.loads(envelope['inputs']['challenge'])
        if (type(challenge) is not dict or set(challenge) != {'family', 'examples'}
                or type(challenge['examples']) is not list or not 1 <= len(challenge['examples']) <= 5):
            return 2
        sys.path.append('/usr/local/lib/evolution-lab')
        from coding_reference import tags, invoice
        process = {'normalize-tags': tags, 'invoice-calculator': invoice}[challenge['family']]
        results = [process(example) for example in challenge['examples']]
        print(json.dumps(results, ensure_ascii=True))
    except (AttributeError, ArithmeticError, KeyError, TypeError, RecursionError, ValueError):
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
