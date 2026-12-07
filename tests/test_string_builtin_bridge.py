import io
import unittest
from contextlib import redirect_stdout

from ginger.ast import TypeRef
from ginger.core.failure_spec import EMPTY_FAILURES, FailureId, failures
from ginger.eval import eval_program
from ginger.runtime.builtin_bridge import invoke_builtin
from ginger.runtime.context import RuntimeContext
from ginger.runtime.value_contract import ValueContractViolation
from test_failure_contract import checked


class DerivedString(str):
    pass


class StringBuiltinBridgeTests(unittest.TestCase):
    def test_invalid_operands(self):
        for value, reason in [
            ('x' * 65536, 'out_of_range'), ('\ud800', 'invalid_scalar'),
            (1, 'wrong_python_type'), (None, 'wrong_python_type'),
            (b'x', 'wrong_python_type'), (DerivedString('x'), 'wrong_python_type'),
        ]:
            for operation, args, result_type in [
                ('add', [value, ''], 'String'), ('add', ['', value], 'String'),
                ('eq', [value, value], 'Bool'), ('eq', ['', value], 'Bool'),
                ('print', [value], 'Unit'),
            ]:
                implementation = 'core.string.' + operation
                with self.subTest(operation=operation, reason=reason, types=list(map(type, args))):
                    context = RuntimeContext()
                    call_id = context.create_call('external').call_id
                    contract = failures(FailureId.StringOverflow) if operation == 'add' else EMPTY_FAILURES
                    with redirect_stdout(io.StringIO()) as output, self.assertRaises(ValueContractViolation) as caught:
                        invoke_builtin(implementation, args, contract, context, call_id,
                                       return_type=TypeRef(result_type))
                    violation = caught.exception
                    self.assertIs(context.last_value_contract_violation, violation)
                    self.assertEqual((violation.expected_type, violation.implementation,
                                      violation.boundary_kind, violation.violating_call_id, violation.reason),
                                     (TypeRef('String'), implementation, 'argument', call_id, reason))
                    self.assertEqual(context.failure_history, ())
                    self.assertEqual(output.getvalue(), '')

    def test_invalid_internal_alias_snapshots(self):
        for operation, params, args, result_type in [
            ('add', 'Int,Int', '1,2', 'String'), ('eq', 'Int,Int', '1,1', 'Bool'),
            ('print', 'Int', '1', 'Unit'),
        ]:
            implementation = 'core.string.' + operation
            source = (f'sig raw({params}) -> {result_type} {{ builtin {implementation} }}\n'
                      f'var x: {result_type} = raw({args})\nvar after: Int = 1')
            with self.subTest(operation=operation), redirect_stdout(io.StringIO()) as output:
                result = eval_program(checked(source)[0])
                violation = result.value_contract_violation
                self.assertIsNotNone(violation)
                self.assertEqual((violation.expected_type, violation.implementation,
                                  violation.boundary_kind, violation.reason),
                                 (TypeRef('String'), implementation, 'argument', 'wrong_python_type'))
                self.assertEqual(result.call_frames[violation.violating_call_id].function_name, '<program>')
                self.assertNotIn('after', result.environment)
                self.assertIsNone(result.contract_violation)
                self.assertEqual(result.failure_history, ())
                self.assertEqual(output.getvalue(), '')

    def test_undeclared_internal_alias_overflow(self):
        source = ('sig raw(String,String) -> String { builtin core.string.add }\n'
                  f'var x: String = raw("{"A" * 65535}", "B")\nvar after: Int = 1')
        result = eval_program(checked(source)[0])
        violation = result.contract_violation
        self.assertEqual((violation.failure_id, violation.origin, violation.boundary_kind,
                          violation.declared_contract, violation.event_id),
                         (FailureId.StringOverflow, 'core.string.add', 'builtin', EMPTY_FAILURES, None))
        self.assertNotIn('after', result.environment)
        self.assertIsNone(result.value_contract_violation)
        self.assertEqual(result.failure_history, ())
