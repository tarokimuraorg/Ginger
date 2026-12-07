import unittest
from unittest.mock import Mock, patch

import ginger.eval as evaluator
from ginger.ast import StringLit, TypeRef
from ginger.core.failure_spec import FailureId, failures
from ginger.runtime.builtin_bridge import invoke_builtin
from ginger.runtime.context import RuntimeContext
from ginger.runtime.results import EvalResult, Value
from ginger.runtime.value_contract import ValueContractViolation, validate_runtime_value
from test_failure_contract import checked


STRING = TypeRef("String")


class StringPreparationTests(unittest.TestCase):
    def setUp(self):
        self.context = RuntimeContext()
        token = evaluator._active_runtime.set(self.context)
        self.addCleanup(evaluator._active_runtime.reset, token)
        self.enterContext(self.context.call("test"))

    def prepare(self, value, source, target):
        return evaluator.prepare_typed_value(value, source, target,
                                             boundary="binding_write", implementation="x")

    def test_same_string(self):
        for value in ["", "ASCII", "日本語", "😀", "か\u3099", "😀" * 65535]:
            with self.subTest(length=len(value)), patch.object(
                    evaluator, "validate_runtime_value", wraps=validate_runtime_value) as validate:
                result = self.prepare(value, STRING, STRING)
                validate.assert_called_once_with(value, STRING, implementation="x",
                                                 call_id=self.context.current_call_id,
                                                 boundary_kind="binding_write")
                self.assertIs(result, value)
                self.assertEqual(list(map(ord, result)), list(map(ord, value)))

    def test_assignment_argument_and_return_preserve_scalars(self):
        for value in ["", "ASCII", "日本語", "😀", "か\u3099", "😀" * 65535]:
            source = ('sig identity(String) -> String {}\n'
                      'func identity(s: String) { return s }\n'
                      f'var initial: String = "{value}"\n'
                      'var result: String = "previous"\nresult = identity(initial)')
            with self.subTest(length=len(value)):
                result = evaluator.eval_program(checked(source)[0])
                self.assertEqual(result.environment["initial"].value, value)
                self.assertEqual(result.environment["result"].value, value)
                self.assertEqual(result.failure_history, ())

    def test_other_contracts(self):
        decorated = TypeRef("String", (TypeRef("Int"),))
        for value, source, target in [
                (1, TypeRef("Int"), TypeRef("Int")), (1, TypeRef("Int"), TypeRef("Float")),
                ("x", decorated, STRING), ("x", STRING, decorated), ("x", decorated, decorated)]:
            with self.subTest(source=source, target=target), patch.object(
                    evaluator, "validate_runtime_value", wraps=validate_runtime_value) as validate:
                result = self.prepare(value, source, target)
                self.assertEqual([c.args for c in validate.call_args_list],
                                 [(value, source), (result, target)])
                if target == TypeRef("Float"):
                    self.assertIs(type(result), float)

    def test_equal_replacement(self):
        value = "日本語"
        replacement = value.encode().decode()
        self.assertIsNot(replacement, value)
        self.assertEqual(replacement, value)
        with patch.object(evaluator, "widen_value", return_value=replacement), patch.object(
                evaluator, "validate_runtime_value", wraps=validate_runtime_value) as validate:
            self.assertIs(self.prepare(value, STRING, STRING), replacement)
        first, second = validate.call_args_list
        self.assertIs(first.args[0], value)
        self.assertIs(second.args[0], replacement)

    def test_invalid_string_stops_before_publication(self):
        class DerivedString(str):
            pass

        program, _ = checked('var x: String = "ok"\nvar later: Int = 1')
        original = evaluator.eval_expr
        for value, reason in [("x" * 65536, "out_of_range"), ("\ud800", "invalid_scalar"),
                              (DerivedString("x"), "wrong_python_type"),
                              (1, "wrong_python_type"), (None, "wrong_python_type")]:
            def inject(expr, *args):
                if isinstance(expr, StringLit):
                    return EvalResult(Value(value))
                return original(expr, *args)

            context = RuntimeContext()
            env = {}
            with self.subTest(reason=reason, typ=type(value)), patch.object(
                    evaluator, "eval_expr", side_effect=inject), patch.object(
                    evaluator, "widen_value") as widen, self.assertRaises(ValueContractViolation) as caught:
                evaluator._eval_program_with_context(program, context, env)
            widen.assert_not_called()
            violation = caught.exception
            self.assertIs(context.last_value_contract_violation, violation)
            self.assertEqual((violation.reason, violation.boundary_kind, violation.implementation),
                             (reason, "binding_write", "x"))
            self.assertEqual(context.get_call(violation.violating_call_id).function_name, "<program>")
            self.assertEqual(env, {})
            self.assertEqual(context.failure_history, ())

    def test_direct_bridge_validates_arguments_and_return(self):
        validate = Mock(wraps=validate_runtime_value)
        call_id = self.context.current_call_id
        with patch("ginger.runtime.builtin_bridge.validate_runtime_value", validate), patch(
                "ginger.runtime.value_contract.validate_runtime_value", validate):
            invoke_builtin("core.string.add", ["日", "😀"], failures(FailureId.StringOverflow),
                           self.context, call_id, return_type=STRING)
        self.assertEqual([(c.args, c.kwargs.get("boundary_kind", "builtin"), c.kwargs["call_id"])
                          for c in validate.call_args_list],
                         [(("日", STRING), "argument", call_id), (("😀", STRING), "argument", call_id),
                          (("日😀", STRING), "builtin", call_id)])
