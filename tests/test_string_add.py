import json
import unittest
from unittest.mock import Mock, patch

from ginger.builtin import BUILTINS, builtin_failure_contract
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId, failures
from ginger.errors import TypecheckError
from ginger.eval import UninitializedBinding, eval_program
from ginger.runtime.failures import FailureStatus
from test_failure_contract import checked, recorded


class StringAddTests(unittest.TestCase):
    def test_unicode_sequences_and_immutable_operands(self):
        for left, right in [('Hello', ' World'), ('こん', 'にちは'), ('🍮', '😀'),
                            ('👩', '\u200d💻'), ('', ''), ('', 'A'), ('B', ''),
                            ('a\n', '\tb'), ('が', 'か\u3099'), ('か', '\u3099')]:
            with self.subTest(left=left, right=right):
                program, _ = checked(
                    f'var a: String = {json.dumps(left, ensure_ascii=False)}\n'
                    f'var b: String = {json.dumps(right, ensure_ascii=False)}\n'
                    'var c: String = a + b\nprint<String>(add<String>(a,b))')
                env, context, stdout = recorded(program)
                self.assertEqual([env[k].value for k in 'abc'], [left, right, left + right])
                self.assertEqual(stdout, left + right + '\n')
                self.assertFalse(context.failure_history)

    def test_scalar_length_boundaries(self):
        for left, right, succeeds in [
                ('😀' * 65534, 'A', True), ('👩‍💻' * 21845, '', True),
                ('👩‍💻' * 21845, 'B', False), ('あ' * 40000, '😀' * 25535, True),
                ('あ' * 40000, '😀' * 25536, False), ('😀' * 65535, 'BB', False)]:
            with self.subTest(left_length=len(left), right_length=len(right)):
                program, _ = checked(f'var x: String = "{left}" + "{right}"')
                result = eval_program(program)
                if succeeds:
                    self.assertEqual(result.environment['x'].value, left + right)
                    self.assertFalse(result.failure_history)
                else:
                    event, = result.unresolved_events
                    self.assertEqual(event.failure_id, FailureId.StringOverflow)
                    self.assertNotIn('x', result.environment)
                    self.assertEqual(result.missing_value_error.cause_event_id, event.event_id)

    def test_left_associative_chain_stops_at_failure(self):
        for first, expected_calls in [('A', 2), ('A' * 65535, 1)]:
            with self.subTest(length=len(first)):
                program, _ = checked(f'var x: String = "{first}" + "B" + "C"')
                add = Mock(wraps=BUILTINS['core.string.add'])
                with patch.dict(BUILTINS, {'core.string.add': add}):
                    result = eval_program(program)
                self.assertEqual(add.call_count, expected_calls)
                if expected_calls == 2:
                    self.assertEqual(add.call_args.args, ('AB', 'C'))
                    self.assertEqual(result.environment['x'].value, 'ABC')
                else:
                    self.assertNotIn('x', result.environment)
                    self.assertEqual(result.missing_value_error.cause_event_id, 1)

    def test_short_literal_warning_and_direct_alias_contract(self):
        _, diagnostics = checked('var x: String = "A" + "B"')
        warning, = diagnostics.items
        self.assertEqual((warning.code, warning.message),
                         ('UNHANDLED_FAILURES', 'unhandled failures: StringOverflow'))
        for direct, expected in [(False, failures(FailureId.StringOverflow)), (True, EMPTY_FAILURES)]:
            self.assertEqual(builtin_failure_contract(EMPTY_FAILURES, 'core.string.add',
                                                      direct_builtin=direct), expected)

    def test_type_mismatches(self):
        for expression in ['"A" + 1', '1 + "A"', '"A" + 1.0', '"A" - "B"']:
            with self.subTest(expression=expression), self.assertRaises(TypecheckError):
                checked('var x: String = ' + expression)

    def test_reassignment_and_recovery(self):
        source = f'var x: String = "{"A" * 65535}"\nx = x + "B"\n'
        result = eval_program(checked(source)[0])
        event, = result.failure_history
        self.assertEqual((event.origin, event.status), ('core.string.add', FailureStatus.UNRESOLVED))
        self.assertEqual(result.environment['x'].value, 'A' * 65535)
        self.assertEqual(result.missing_value_error.cause_event_id, event.event_id)
        result = eval_program(checked(source.split('\n')[0] + ' x = resolve x + "B" { StringOverflow { return "recovered" } }')[0])
        self.assertEqual(result.environment['x'].value, 'recovered')
        event, = result.failure_history
        self.assertEqual(event.status, FailureStatus.RESOLVED)
        self.assertFalse(result.unresolved_events)

    def test_failure_inside_handler(self):
        source = f'var big: String = "{"A" * 65535}"\nvar x: String = resolve big + "B"\n'
        result = eval_program(checked(source + '{ StringOverflow { return big + "C" } }')[0])
        original, replacement = result.unresolved_events
        self.assertEqual(replacement.caused_by, original.event_id)
        self.assertEqual(result.missing_value_error.cause_event_id, replacement.event_id)

    def test_function_contract(self):
        source = ('sig join(String,String) -> String { %s }\n'
                  'func join(a: String,b: String) { return a + b }\n'
                  'var x: String = join("a","b")')
        result = eval_program(checked(source % 'failure { StringOverflow }')[0])
        self.assertEqual(result.environment['x'].value, 'ab')
        with self.assertRaisesRegex(TypecheckError, 'undeclared failures: StringOverflow'):
            checked(source % '')

    def test_generic_add_specialization(self):
        from test_conditional_failures import addition
        for typ, args, value, failure in [('String', '"a","b"', 'ab', 'StringOverflow'),
                                          ('Float', '1.0,2.0', 3.0, 'FloatOverflow'),
                                          ('Int', '1,2', 3, 'IntegerOverflow')]:
            with self.subTest(typ=typ):
                program, diagnostics = checked(addition() + f'var x: {typ} = addTwo<{typ}>({args})')
                self.assertEqual([d.message for d in diagnostics], ['unhandled failures: ' + failure])
                self.assertEqual(eval_program(program).environment['x'].value, value)
