import subprocess
import sys

import pytest

from minisql import Database, SQLError


@pytest.fixture
def db():
    database = Database()
    database.execute('CREATE TABLE emp (id INTEGER PRIMARY KEY, name TEXT NOT NULL, dept INTEGER, salary REAL)')
    database.execute("INSERT INTO emp VALUES (1, 'Ann', 10, 5000.0), (2, 'Bob', 20, 4000.5), (3, 'Cid', 10, NULL)")
    database.execute('CREATE TABLE dept (id INTEGER PRIMARY KEY, title TEXT)')
    database.execute("INSERT INTO dept VALUES (10, 'Sales'), (30, 'Legal')")
    return database


def test_select_returns_list_of_tuples(db):
    assert db.execute('SELECT id, name FROM emp WHERE dept = 10 ORDER BY id') == [(1, 'Ann'), (3, 'Cid')]


def test_null_comparison_is_not_true(db):
    assert db.execute('SELECT name FROM emp WHERE salary > 100 ORDER BY name') == [('Ann',), ('Bob',)]
    assert db.execute('SELECT salary > 100, salary IS NULL FROM emp WHERE id = 3') == [(None, 1)]


def test_integer_and_real_division(db):
    assert db.execute('SELECT 7 / 2, 7 % 3, 7.0 / 2, 1 / 0') == [(3, 1, 3.5, None)]


def test_order_by_desc_and_limit(db):
    assert db.execute('SELECT name FROM emp ORDER BY dept DESC, name LIMIT 2') == [('Bob',), ('Ann',)]


def test_group_by_with_aggregates(db):
    rows = db.execute('SELECT dept, COUNT(*), SUM(salary), AVG(salary) FROM emp GROUP BY dept ORDER BY dept')
    assert rows == [(10, 2, 5000.0, 5000.0), (20, 1, 4000.5, 4000.5)]


def test_left_join_keeps_unmatched_rows(db):
    rows = db.execute('SELECT d.title, e.name FROM dept d LEFT JOIN emp e ON e.dept = d.id ORDER BY d.title, e.name')
    assert rows == [('Legal', None), ('Sales', 'Ann'), ('Sales', 'Cid')]


def test_errors_have_exact_messages(db):
    with pytest.raises(SQLError) as error:
        db.execute('SELECT * FROM nowhere')
    assert str(error.value) == 'no such table: nowhere'
    with pytest.raises(SQLError) as error:
        db.execute("INSERT INTO emp VALUES (1, 'Dup', 10, 1.0)")
    assert str(error.value) == 'UNIQUE constraint failed: emp.id'
    assert db.execute('SELECT COUNT(*) FROM emp') == [(3,)]


def test_update_and_delete(db):
    db.execute('UPDATE emp SET salary = salary * 2 WHERE dept = 10')
    db.execute('DELETE FROM emp WHERE id = 2')
    assert db.execute('SELECT id, salary FROM emp ORDER BY id') == [(1, 10000.0), (3, None)]


def test_cli_runs_a_script(tmp_path):
    script = tmp_path / 'script.sql'
    script.write_text("CREATE TABLE t (a INTEGER, b TEXT);\n"
                      "INSERT INTO t VALUES (1, 'x;y'), (2, NULL); -- two rows\n"
                      "SELECT a, b FROM t ORDER BY a;\n"
                      "SELECT nope FROM t;\n")
    result = subprocess.run([sys.executable, '-m', 'minisql', str(script)], capture_output=True, text=True)
    assert result.stdout == '1|x;y\n2|\nError: no such column: nope\n'
    assert result.returncode == 1
