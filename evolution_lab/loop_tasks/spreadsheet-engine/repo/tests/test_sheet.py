from sheet import CellError, Sheet


def test_inputs_and_display():
    s = Sheet()
    s.set('A1', '1.50')
    s.set('A2', 'hello')
    s.set('A3', '1e3')
    assert s.value('A1') == 1.5
    assert s.display('A1') == '1.5'
    assert s.get_input('A1') == '1.50'
    assert s.value('A2') == 'hello'
    assert s.display('A3') == '1000'
    assert s.value('B9') is None and s.display('B9') == ''


def test_arithmetic_and_precedence():
    s = Sheet()
    s.set('A1', '=1+2*3')
    s.set('A2', '=2^3^2')
    s.set('A3', '=-2^2')
    s.set('A4', '="a"&1+2')
    s.set('A5', '=1/3')
    assert s.value('A1') == 7.0
    assert s.value('A2') == 512.0
    assert s.value('A3') == 4.0
    assert s.value('A4') == 'a3'
    assert s.display('A5') == '0.333333333333333'


def test_direct_dependents_follow_edits():
    s = Sheet()
    s.set('A1', '1')
    s.set('A2', '=A1*2')
    assert s.value('A2') == 2.0
    s.set('A1', '5')
    assert s.value('A2') == 10.0
    s.set('A1', '')
    assert s.value('A2') == 0.0


def test_functions():
    s = Sheet()
    s.set('B1', '2')
    s.set('B2', 'text')
    s.set('B3', '4')
    s.set('A1', '=SUM(B1:B3)')
    s.set('A2', '=AVERAGE(C1:C3)')
    s.set('A3', '=IF(B1>1, "big", 1/0)')
    s.set('A4', '=ROUND(3.14159, 2)')
    s.set('A5', '=COUNT(B1:B3)')
    assert s.value('A1') == 6.0
    assert s.value('A2') == CellError('#DIV/0!')
    assert s.value('A3') == 'big'
    assert s.value('A4') == 3.14
    assert s.value('A5') == 2.0


def test_errors():
    s = Sheet()
    s.set('A1', '=1/0')
    s.set('A2', '=FOO(1)')
    s.set('A3', '="x"+1')
    s.set('A4', '=A1+1')
    assert s.display('A1') == '#DIV/0!'
    assert s.display('A2') == '#NAME?'
    assert s.display('A3') == '#VALUE!'
    assert s.value('A4') == CellError('#DIV/0!')


def test_cycle():
    s = Sheet()
    s.set('A1', '=B1+1')
    s.set('B1', '=A1+1')
    assert s.display('A1') == '#CYCLE!'
    assert s.display('B1') == '#CYCLE!'
    s.set('B1', '3')
    assert s.value('A1') == 4.0


def test_copy_shifts_relative_references():
    s = Sheet()
    s.set('B1', '=A1+$A$1')
    s.copy('B1', 'C3')
    assert s.get_input('C3') == '=B3+$A$1'


def test_insert_rows_and_delete_columns():
    s = Sheet()
    s.set('A1', '1')
    s.set('A2', '2')
    s.set('B1', '=SUM(A1:A2)')
    s.insert_rows(2)
    assert s.get_input('B1') == '=SUM(A1:A3)'
    assert s.value('A3') == 2.0
    s.set('C1', '=A1+B1')
    s.delete_cols('A')
    assert s.get_input('B1') == '=#REF!+A1'
    assert s.display('B1') == '#REF!'


def test_csv():
    s = Sheet()
    s.set('A1', 'a,b')
    s.set('B2', '=1/4')
    assert s.to_csv() == '"a,b",\n,0.25\n'
