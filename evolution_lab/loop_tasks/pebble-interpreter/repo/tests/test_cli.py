import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(tmp_path, source):
    program = tmp_path / 'program.pb'
    program.write_text(source)
    result = subprocess.run([sys.executable, '-m', 'pebble', str(program)], cwd=ROOT, capture_output=True,
                            text=True, timeout=60)
    return result.stdout, result.stderr, result.returncode


def test_arithmetic_and_printing(tmp_path):
    out, err, code = run(tmp_path, 'print(1 + 2 * 3, 7 / 2, 7 % 3, "a" + "b", [1, "x", nil, true], {"k": [2]});\n')
    assert (out, err, code) == ('7 3 1 ab [1, "x", nil, true] {"k": [2]}\n', '', 0)


def test_fizzbuzz_example():
    result = subprocess.run([sys.executable, '-m', 'pebble', 'examples/fizzbuzz.pb'], cwd=ROOT,
                            capture_output=True, text=True, timeout=60)
    assert result.stdout.split('\n')[:6] == ['1', '2', 'Fizz', '4', 'Buzz', 'Fizz']
    assert result.stdout.split('\n')[14] == 'FizzBuzz'


def test_functions_and_recursion(tmp_path):
    source = 'fn fib(n) {\n    if n < 2 { return n; }\n    return fib(n - 1) + fib(n - 2);\n}\nprint(fib(15));\n'
    assert run(tmp_path, source) == ('610\n', '', 0)


def test_closure_counter_example():
    result = subprocess.run([sys.executable, '-m', 'pebble', 'examples/closures.pb'], cwd=ROOT,
                            capture_output=True, text=True, timeout=60)
    assert result.stdout == '2 3\none 1\ntwo 2\n'


def test_lists_maps_and_methods(tmp_path):
    source = ('let xs = [3, 1, 2];\nxs.push(0);\nxs.sort();\nlet m = {"b": 1};\nm["a"] = 2;\n'
              'print(xs, xs.pop(), len(xs), m, m.keys(), "a-b".split("-"), "Hi".upper());\n')
    assert run(tmp_path, source) == ('[0, 1, 2] 3 3 {"b": 1, "a": 2} ["b", "a"] ["a", "b"] HI\n', '', 0)


def test_strings_index_and_slice(tmp_path):
    assert run(tmp_path, 'let s = "pebble";\nprint(s[0], s[-1], s[1:3], s[3:]);\n') == ('p e eb ble\n', '', 0)


def test_runtime_error_reports_line(tmp_path):
    source = 'print("before");\nlet x = 1;\nprint(x + "one");\nprint("after");\n'
    assert run(tmp_path, source) == ('before\n', 'line 3: TypeError: cannot add int and string\n', 1)


def test_syntax_error_reports_line(tmp_path):
    out, err, code = run(tmp_path, 'print(1);\nlet = 2;\n')
    assert out == '' and code == 1 and err.startswith('line 2: SyntaxError: ') and err.count('\n') == 1


def test_for_range_break_continue(tmp_path):
    source = 'for i in range(10) {\n    if i == 2 { continue; }\n    if i == 5 { break; }\n    print(i);\n}\n'
    assert run(tmp_path, source) == ('0\n1\n3\n4\n', '', 0)
