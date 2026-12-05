"""The Sheet: cell storage, dependency graph and incremental recalculation."""
from __future__ import annotations

from .evaluate import evaluate_formula, range_cells
from .formula import FormulaSyntaxError, RefPart, parse, references, tokenize
from .refs import MAX_COL, MAX_ROW, col_to_index, index_to_col, parse_address
from .values import CYCLE, EMPTY, NAME, CellError, parse_input_number, to_text


class Formula:
    __slots__ = ('node', 'precedents')

    def __init__(self, node, precedents):
        self.node = node
        self.precedents = precedents


def _address(addr) -> tuple[int, int]:
    if not isinstance(addr, str):
        raise TypeError('address must be a string')
    return parse_address(addr)


def _count(count) -> int:
    if type(count) is not int or count < 1:
        raise ValueError('count must be a positive integer')
    return count


def format_ref(part: RefPart) -> str:
    return ('$' if part.abs_col else '') + index_to_col(part.col) + ('$' if part.abs_row else '') + str(part.row)


def rewrite_formula(text: str, transform):
    """Re-emit every reference of a formula through ``transform``; None if the formula does not parse.

    ``transform(token)`` returns the replacement text for a REF or RANGE token."""
    body = text[1:]
    try:
        parse(body)
        tokens = tokenize(body)
    except FormulaSyntaxError:
        return None
    out = []
    last = 0
    for token in tokens:
        if token.kind in ('REF', 'RANGE'):
            out.append(body[last:token.start])
            out.append(transform(token))
            last = token.end
    out.append(body[last:])
    return '=' + ''.join(out)


class Sheet:
    def __init__(self):
        self._inputs: dict[tuple[int, int], str] = {}
        self._formulas: dict[tuple[int, int], Formula] = {}
        self._values: dict[tuple[int, int], object] = {}
        self._dependents: dict[tuple[int, int], set] = {}

    # public API ---------------------------------------------------------------------
    def set(self, addr, text):
        pos = _address(addr)
        if not isinstance(text, str):
            raise TypeError('cell text must be a string')
        self._unlink(pos)
        self._store(pos, text)
        self._recalculate({pos})

    def get_input(self, addr) -> str:
        return self._inputs.get(_address(addr), '')

    def value(self, addr):
        value = self._values.get(_address(addr), EMPTY)
        return None if value is EMPTY else value

    def display(self, addr) -> str:
        return to_text(self._values.get(_address(addr), EMPTY))

    def copy(self, source, target):
        src, dst = _address(source), _address(target)
        text = self._inputs.get(src, '')
        if text.startswith('='):
            shifted = self._shift_formula(text, dst[0] - src[0], dst[1] - src[1])
            text = text if shifted is None else shifted
        self.set(target, text)

    def insert_rows(self, row, count=1):
        if type(row) is not int or not 1 <= row <= MAX_ROW:
            raise ValueError('bad row')
        self._structural('row', row, _count(count), insert=True)

    def delete_rows(self, row, count=1):
        if type(row) is not int or not 1 <= row <= MAX_ROW:
            raise ValueError('bad row')
        self._structural('row', row, _count(count), insert=False)

    def insert_cols(self, col, count=1):
        self._structural('col', self._column(col), _count(count), insert=True)

    def delete_cols(self, col, count=1):
        self._structural('col', self._column(col), _count(count), insert=False)

    def to_csv(self) -> str:
        if not self._inputs:
            return ''
        rows = max(r for r, _ in self._inputs)
        cols = max(c for _, c in self._inputs)
        lines = []
        for r in range(1, rows + 1):
            fields = []
            for c in range(1, cols + 1):
                text = to_text(self._values.get((r, c), EMPTY))
                if any(ch in text for ch in ',"\r\n'):
                    text = '"' + text.replace('"', '""') + '"'
                fields.append(text)
            lines.append(','.join(fields) + '\n')
        return ''.join(lines)

    # storage and graph --------------------------------------------------------------
    @staticmethod
    def _column(col) -> int:
        if not isinstance(col, str) or not 1 <= len(col) <= 2 or not col.isascii() or not col.isalpha():
            raise ValueError('bad column')
        return col_to_index(col)

    def _unlink(self, pos):
        formula = self._formulas.pop(pos, None)
        if formula is not None:
            for precedent in formula.precedents:
                users = self._dependents.get(precedent)
                if users is not None:
                    users.discard(pos)
                    if not users:
                        del self._dependents[precedent]

    def _store(self, pos, text):
        self._values.pop(pos, None)
        if text == '':
            self._inputs.pop(pos, None)
            return
        self._inputs[pos] = text
        if text.startswith('='):
            try:
                node = parse(text[1:])
            except FormulaSyntaxError:
                node = None
            precedents = set()
            if node is not None:
                for ref in references(node, []):
                    if ref.kind == 'ref':
                        precedents.add((ref.value.row, ref.value.col))
                    elif ref.kind == 'range':
                        precedents.update(range_cells(ref))
            self._formulas[pos] = Formula(node, precedents)
            for precedent in precedents:
                self._dependents.setdefault(precedent, set()).add(pos)
            return
        number = parse_input_number(text)
        self._values[pos] = text if number is None else number

    def _recalculate(self, changed):
        # every cell whose value may change: the changed cells and everything depending on them
        dirty = set()
        stack = list(changed)
        while stack:
            pos = stack.pop()
            if pos in dirty:
                continue
            dirty.add(pos)
            stack.extend(self._dependents.get(pos, ()))
        pending = [pos for pos in dirty if pos in self._formulas]
        for pos in pending:
            self._values.pop(pos, None)
        for component in self._components(pending, dirty):
            if len(component) > 1 or component[0] in self._formulas[component[0]].precedents:
                for pos in component:
                    self._values[pos] = CYCLE
            else:
                self._evaluate(component[0])

    def _components(self, nodes, inside):
        formulas = self._formulas
        index_of, low = {}, {}
        on_stack, stack, result = set(), [], []

        def visit(node):
            index_of[node] = low[node] = len(index_of)
            stack.append(node)
            on_stack.add(node)
            for child in sorted(p for p in formulas[node].precedents if p in inside and p in formulas):
                if child not in index_of:
                    visit(child)
                    low[node] = min(low[node], low[child])
                elif child in on_stack:
                    low[node] = min(low[node], index_of[child])
            if low[node] == index_of[node]:
                component = []
                while True:
                    item = stack.pop()
                    on_stack.discard(item)
                    component.append(item)
                    if item == node:
                        break
                result.append(component)

        for root in sorted(nodes):
            if root not in index_of:
                visit(root)
        return result

    def _components_iterative(self, nodes, inside):
        """Strongly connected components of the dirty formula cells (edges: cell -> precedent), emitted so
        that precedents come first. Iterative Tarjan."""
        formulas = self._formulas
        index_of, low = {}, {}
        on_stack, stack, result = set(), [], []
        counter = 0
        for root in sorted(nodes):
            if root in index_of:
                continue
            work = [(root, iter(sorted(p for p in formulas[root].precedents if p in inside and p in formulas)))]
            index_of[root] = low[root] = counter
            counter += 1
            stack.append(root)
            on_stack.add(root)
            while work:
                node, children = work[-1]
                advanced = False
                for child in children:
                    if child not in index_of:
                        index_of[child] = low[child] = counter
                        counter += 1
                        stack.append(child)
                        on_stack.add(child)
                        work.append((child, iter(sorted(p for p in formulas[child].precedents
                                                        if p in inside and p in formulas))))
                        advanced = True
                        break
                    if child in on_stack:
                        low[node] = min(low[node], index_of[child])
                if advanced:
                    continue
                work.pop()
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
                if low[node] == index_of[node]:
                    component = []
                    while True:
                        item = stack.pop()
                        on_stack.discard(item)
                        component.append(item)
                        if item == node:
                            break
                    result.append(component)
        return result

    def _evaluate(self, pos):
        formula = self._formulas[pos]
        if formula.node is None:
            self._values[pos] = NAME
            return
        values = self._values

        def lookup(row, col):
            return values.get((row, col), EMPTY)

        self._values[pos] = evaluate_formula(formula.node, lookup)

    # copy and structural changes ---------------------------------------------------
    def _shift_formula(self, text, drow, dcol):
        def move(part: RefPart):
            row = part.row if part.abs_row else part.row + drow
            col = part.col if part.abs_col else part.col + dcol
            if not (1 <= row <= MAX_ROW and 1 <= col <= MAX_COL):
                return None
            return RefPart(row, col, part.abs_row, part.abs_col)

        def transform(token):
            if token.kind == 'REF':
                moved = move(token.value)
                return '#REF!' if moved is None else format_ref(moved)
            first, second = move(token.value[0]), move(token.value[1])
            if first is None or second is None:
                return '#REF!'
            return format_ref(first) + ':' + format_ref(second)

        return rewrite_formula(text, transform)

    def _structural(self, axis, start, count, insert):
        row_axis = axis == 'row'
        limit = MAX_ROW if row_axis else MAX_COL
        end = start + count - 1  # last deleted index

        def coordinate(part):
            return part.row if row_axis else part.col

        def rebuild(part, value):
            if row_axis:
                return RefPart(value, part.col, part.abs_row, part.abs_col)
            return RefPart(part.row, value, part.abs_row, part.abs_col)

        def map_index(value):
            """New index, or None if deleted / pushed out of the sheet."""
            if insert:
                value = value + count if value >= start else value
                return value if value <= limit else None
            if value < start:
                return value
            if value <= end:
                return None
            return value - count

        def transform(token):
            if token.kind == 'REF':
                new = map_index(coordinate(token.value))
                return '#REF!' if new is None else format_ref(rebuild(token.value, new))
            first, second = token.value
            a, b = coordinate(first), coordinate(second)
            if insert:
                new_a, new_b = map_index(a), map_index(b)
                if new_a is None or new_b is None:
                    return '#REF!'
            else:
                low, high = min(a, b), max(a, b)
                new_low = map_index(low) if map_index(low) is not None else start
                new_high = map_index(high) if map_index(high) is not None else start - 1
                if new_low > new_high:
                    return '#REF!'
                new_a, new_b = (new_low, new_high) if a <= b else (new_high, new_low)
            return format_ref(rebuild(first, new_a)) + ':' + format_ref(rebuild(second, new_b))

        if insert and any(map_index(r if row_axis else c) is None for r, c in self._inputs):
            raise ValueError('a non-empty cell would move out of the sheet')

        moved = {}
        for (r, c), text in self._inputs.items():
            index = r if row_axis else c
            new = map_index(index)
            if new is None:
                continue
            if text.startswith('='):
                rewritten = rewrite_formula(text, transform)
                if rewritten is not None:
                    text = rewritten
            moved[(new, c) if row_axis else (r, new)] = text
        self._inputs = {}
        self._formulas = {}
        self._values = {}
        self._dependents = {}
        for pos, text in moved.items():
            self._store(pos, text)
        self._recalculate(set(self._formulas))


__all__ = ['Sheet', 'CellError']
