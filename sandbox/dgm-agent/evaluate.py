"""Run a candidate solution on hidden challenge inputs; the kernel scores the output.

Runs in a container without network. Reads one JSON challenge from stdin
({"family": ..., "examples": [...]}), calls the family's entry function from
/solution/solution.py once per example and prints the results as JSON.
"""
import importlib.util
import json
import sys

ENTRY = {'normalize-tags': 'tags', 'invoice-calculator': 'invoice'}


def main():
    challenge = json.loads(sys.stdin.buffer.read())
    spec = importlib.util.spec_from_file_location('solution', '/solution/solution.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    function = getattr(module, ENTRY[challenge['family']])
    print(json.dumps([function(example) for example in challenge['examples']], ensure_ascii=True))


if __name__ == '__main__':
    main()
