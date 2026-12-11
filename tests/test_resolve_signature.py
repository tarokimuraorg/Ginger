"""Compile-only acceptance criteria for issue #123."""
import unittest

from ginger.errors import TypecheckError
from test_failure_contract import checked


class ResolveSignatureTests(unittest.TestCase):
    def test_target_signature_in_both_resolve_forms(self):
        identity = 'sig identity<T>(T) -> T { %s } func identity(x:T) { return x } '
        process = 'sig process(Float) -> Float { %s } func process(x:Float) { return %s } '
        declared = 'failure { DivideByZero }'
        nested = 'process(div(1.0,0.0))'
        cases = [
            ('', '5.0', 'must be a function call'),
            (identity % '', 'identity<Float>(5.0)', 'does not declare DivideByZero'),
            (identity % declared, 'identity<Float>(5.0)', None),
            (process % (declared, 'x'), nested, None),
            (process % ('', 'x'), nested, 'does not declare DivideByZero'),
            (process % ('', 'div(x,0.0)'), 'process(5.0)', 'does not declare DivideByZero'),
            ('', 'div(1.0,0.0)', None),
        ]
        for prefix, target, error in cases:
            for assignment, body in [('', ''), ('let value: Float = ', 'return 0.0')]:
                source = prefix + f'{assignment}resolve {target} {{ DivideByZero {{ {body} }} }}'
                with self.subTest(source=source):
                    if error:
                        with self.assertRaisesRegex(TypecheckError, error):
                            checked(source)
                    else:
                        checked(source)

    def test_body_can_call_div_without_declaring_failures(self):
        checked('sig calculate(Float) -> Float {} func calculate(x:Float) { return div(x,0.0) }')

    def test_mixed_handlers(self):
        for assignment, body in [('', ''), ('let value: Float = ', 'return 0.0')]:
            with self.subTest(assignment=assignment), self.assertRaisesRegex(TypecheckError, 'does not declare IOErr'):
                checked(f'{assignment}resolve div(1.0,0.0) {{ DivideByZero {{ {body} }} IOErr {{ {body} }} }}')
