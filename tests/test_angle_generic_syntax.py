import unittest

from ginger.ast import TypeRef
from ginger.errors import TypecheckError
from ginger.parser import parse
from ginger.pipeline import compile, run


class AngleGenericSyntaxTests(unittest.TestCase):
    def test_full_example_with_zero_argument_sigtype(self):
        source = """
type Box<T>
sigtype Deferred<T> -> T { failure { Never } }
sig identity<T>(T) -> T { failure { Never } }
func identity(x: T) { return x }
var a: Int = identity<Int>(10)
var t: Thunk<Deferred<Int>> = thunk(10)
var result: Int = force(t)
"""
        result = run(source)
        self.assertEqual(result.environment["a"].value, 10)
        self.assertEqual(result.environment["result"].value, 10)

    def test_nested_type_and_contract_references(self):
        source = """
type Box<T>
type Pair<T, U>
sigtype Deferred<T> -> T {}
sig f(Pair<Box<Int>, Thunk<Deferred<Float>>>) -> Unit {}
"""
        decl = parse(source).items[-1]
        self.assertEqual(decl.params[0].args, (
            TypeRef("Box", (TypeRef("Int"),)),
            TypeRef("Thunk", sigtype_name="Deferred", sigtype_args=(TypeRef("Float"),)),
        ))
        compile(source)

    def test_named_contract_specialization_and_call(self):
        source = """
sigtype Identity<T>(T) -> T {}
sig identity<Value>: Identity<Value>
func identity(x: Value) { return x }
var value: Float = identity<Float>(1.5)
"""
        self.assertEqual(run(source).environment["value"].value, 1.5)

    def test_sigtype_omits_value_parameter_parentheses_only_when_empty(self):
        source = """
sigtype Deferred -> Int {}
sigtype Explicit() -> Float {}
sigtype Identity(Int) -> Int {}
"""
        decls = parse(source).items
        self.assertEqual([len(d.params) for d in decls], [0, 0, 1])
        compile(source)
        with self.assertRaises(SyntaxError):
            parse("sig identity -> Int {}")

    def test_explicit_types_and_exact_arity_still_required(self):
        prefix = """
type Box<T>
sigtype Deferred<T> -> T {}
sig identity<T>(T) -> T {}
func identity(x: T) { return x }
"""
        cases = (
            ("var value = identity<Int>(10)", SyntaxError),
            ("var value: Int = identity(10)", TypecheckError),
            ("sig f(Box) -> Unit {}", TypecheckError),
            ("sig f(Box<Int, Float>) -> Unit {}", TypecheckError),
            ("var value: Thunk<Deferred> = thunk(10)", TypecheckError),
            ("sigtype Missing -> T {}", TypecheckError),
        )
        for source, error in cases:
            with self.subTest(source=source), self.assertRaises(error):
                compile(prefix + source)

    def test_malformed_angle_arguments(self):
        for source in (
            "type Box<>",
            "type Box<T,>",
            "sigtype Deferred<T,> -> T {}",
            "identity<>(10)",
            "identity<Int>",
            "identity<Int(10)",
            "identity<Int>(10",
            "var value: Thunk<Deferred<Int> = thunk(10)",
        ):
            with self.subTest(source=source), self.assertRaises(SyntaxError):
                parse(source)

    def test_square_brackets_are_syntax_errors(self):
        for source in (
            "type Box[T]",
            "sigtype Deferred[T]() -> T {}",
            "sig identity[T](T) -> T {}",
            "sig f<T>: Contract[T]",
            "var a: Int = identity[Int](10)",
            "var t: Thunk[Deferred[Int]] = thunk(10)",
            "var t: Thunk<Deferred[Int]> = thunk(10)",
            "var t: Thunk[Int]<IntegerOverflow> = thunk(10)",
        ):
            with self.subTest(source=source), self.assertRaisesRegex(SyntaxError, "<.*>"):
                parse(source)

    def test_nested_thunk_specialization(self):
        source = """
var t: Thunk<Deferred<Thunk<Deferred<Int>>>> = thunk(thunk(10))
var result: Int = force(force(t))
sigtype Deferred<T> -> T {}
"""
        self.assertEqual(run(source).environment["result"].value, 10)

    def test_deprecated_failure_postfix_is_not_reintroduced(self):
        source = """
sigtype Deferred -> Int {}
var t: Thunk<Deferred><IntegerOverflow> = thunk(1)
"""
        with self.assertRaisesRegex(SyntaxError, "failure postfix"):
            compile(source)
