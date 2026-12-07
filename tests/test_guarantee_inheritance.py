"""Single-parent Guarantee inheritance is capability inclusion, not impl inheritance."""
import json
import tempfile
import unittest
from pathlib import Path

from ginger.ast import GuaranteeDecl, ImplDecl, ImplMethod, Program, TypeRef
from ginger.core.catalog_loader import load_core_catalog_json
from ginger.errors import TypecheckError
from ginger.parser import parse
from ginger.pipeline import compile
from ginger.symbols_builder import build_symbols
from internal_declarations import run


PARENT = "guarantee Parent { parentMethod(self: Self) -> Self }\n"
CHILD = "guarantee Child extends Parent { childMethod(self: Self) -> Self }\n"


class GuaranteeInheritanceTests(unittest.TestCase):
    def test_source_and_catalog_have_same_parent(self):
        source = parse(CHILD).items[0]
        self.assertEqual(source.extends, "Parent")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "capabilities.json"
            path.write_text(json.dumps({"guarantees": [
                {"name": "Child", "extends": "Parent", "methods": [
                    {"name": "childMethod", "params": [
                        {"name": "self", "type": "Self"}], "ret": "Self"}
                ]}
            ]}), encoding="utf-8")
            catalog = load_core_catalog_json(path)[0]
        self.assertEqual(catalog, source)

    def test_forward_reference_and_empty_child(self):
        compiled = compile("guarantee Child extends Parent {}\n" + PARENT)
        self.assertIsNotNone(compiled)

    def test_ord_automatically_proves_equatable_in_generic_body(self):
        source = (
            "sig same<T>(T,T) -> Bool { require T guarantees Ord }\n"
            "func same(a: T,b: T) { return eq<T>(a,b) }\n"
            "var x: Bool = same<Int>(2,2)\n"
            "var y: Bool = same<Float>(2.0,3.0)\n"
        )
        result = run(source)
        self.assertIs(result.environment["x"].value, True)
        self.assertIs(result.environment["y"].value, False)

    def test_concrete_child_requires_explicit_parent_impl(self):
        items = parse(PARENT + CHILD).items
        items.append(ImplDecl(TypeRef("Int"), "Child", [
            ImplMethod("childMethod", "core.int.neg")]))
        with self.assertRaisesRegex(TypecheckError, "missing impl for parent guarantee 'Parent'"):
            build_symbols(Program(items))

    def test_concrete_and_deferred_inherited_method_dispatch(self):
        source = (
            PARENT + CHILD +
            "impl Int guarantees Parent { parentMethod = builtin core.int.neg }\n"
            "impl Int guarantees Child { childMethod = builtin core.int.neg }\n"
            "sig parentMethod<T>(T) -> T { require T guarantees Child }\n"
            "sig relay<T>(T) -> T { require T guarantees Child }\n"
            "func relay(x: T) { return parentMethod<T>(x) }\n"
            "var concrete: Int = parentMethod<Int>(2)\n"
            "var deferred: Int = relay<Int>(3)\n"
        )
        result = run(source)
        self.assertEqual(result.environment["concrete"].value, -2)
        self.assertEqual(result.environment["deferred"].value, -3)

    def test_inherited_deferred_method_includes_parent_failure_effects(self):
        # A Child requirement dispatches the method from Parent. Its managed
        # failure must be visible to symbolic checking before any call runs.
        declarations = (
            "guarantee Parent { combine(self: Self, other: Self) -> Self }\n"
            "guarantee Child extends Parent {}\n"
            "impl Int guarantees Parent { combine = builtin core.int.add }\n"
            "impl Int guarantees Child {}\n"
            "sig combine<T>(T,T) -> T { require T guarantees Child }\n"
        )
        generic = (
            "sig relay<T>(T,T) -> T { require T guarantees Child }\n"
            "func relay(a: T,b: T) { return combine<T>(a,b) }\n"
        )
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: .*IntegerOverflow"):
            run(declarations + generic)
        # Declaring the propagated failure makes the function well-typed.
        with_failure = generic.replace(
            "require T guarantees Child }",
            "require T guarantees Child failure { IntegerOverflow } }",
        )
        result = run(declarations + with_failure + "var result: Int = relay<Int>(1,2)")
        self.assertEqual(result.environment["result"].value, 3)
        self.assertIsNone(result.contract_violation)

    def test_deferred_inherited_effects_ignore_parent_only_types(self):
        # Int has only Parent: its IntegerOverflow cannot occur in a call
        # constrained to Child. Float has Child: its FloatOverflow must count.
        declarations = (
            "guarantee Parent { combine(self: Self, other: Self) -> Self }\n"
            "guarantee Child extends Parent {}\n"
            "impl Int guarantees Parent { combine = builtin core.int.add }\n"
            "impl Float guarantees Parent { combine = builtin core.float.add }\n"
            "impl Float guarantees Child {}\n"
            "sig combine<T>(T,T) -> T { require T guarantees Child }\n"
        )
        generic = (
            "sig relay<T>(T,T) -> T { require T guarantees Child "
            "failure { FloatOverflow } }\n"
            "func relay(a: T,b: T) { return combine<T>(a,b) }\n"
        )
        result = run(declarations + generic + "var result: Float = relay<Float>(1.0,2.0)")
        self.assertEqual(result.environment["result"].value, 3.0)
        self.assertIsNone(result.contract_violation)
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: .*FloatOverflow"):
            run(declarations + generic.replace("failure { FloatOverflow } ", ""))
        with self.assertRaisesRegex(TypecheckError, "does not guarantee Child"):
            run(declarations + generic + "var result: Int = relay<Int>(1,2)")

    def test_deferred_effects_intersect_selected_type_requirements(self):
        declarations = (
            "guarantee Parent { combine(self: Self, other: Self) -> Self }\n"
            "guarantee Child extends Parent {}\n"
            "guarantee Grandchild extends Child {}\n"
            "impl Int guarantees Parent { combine = builtin core.int.add }\n"
            "impl Float guarantees Parent { combine = builtin core.float.add }\n"
            "impl Int guarantees Child {}\n"
            "impl Float guarantees Child {}\n"
            "impl Float guarantees Grandchild {}\n"
            "typegroup OnlyFloat { Float }\n"
            "typegroup OnlyInt { Int }\n"
        )
        for callee_extra, caller in [
            ("require T in OnlyFloat", "require U guarantees Child require U in OnlyFloat"),
            ("", "require U guarantees Grandchild"),
            ("", "require U guarantees Child require U in OnlyFloat"),
            ("require T in OnlyFloat", "require U guarantees Grandchild require U in OnlyFloat"),
        ]:
            with self.subTest(callee_extra=callee_extra, caller=caller):
                source = (declarations
                          + f"sig combine<T>(T,T) -> T {{ require T guarantees Child {callee_extra} }}\n"
                          + f"sig relay<U>(U,U) -> U {{ {caller} failure {{ FloatOverflow }} }}\n"
                          + "func relay(a: U,b: U) { return combine<U>(a,b) }\n")
                result = run(source + "var result: Float = relay<Float>(1.0,2.0)")
                self.assertEqual(result.environment["result"].value, 3.0)
                with self.assertRaisesRegex(TypecheckError, "undeclared failures: .*FloatOverflow"):
                    run(source.replace("failure { FloatOverflow }", ""))
        empty = (declarations + "sig combine<T>(T,T) -> T { require T guarantees Child }\n"
                 + "sig relay<U>(U,U) -> U { require U guarantees Grandchild require U in OnlyInt }\n"
                 + "func relay(a: U,b: U) { return combine<U>(a,b) }\n")
        run(empty)
        with self.assertRaisesRegex(TypecheckError, "does not guarantee Grandchild"):
            run(empty + "var result: Int = relay<Int>(1,2)")

    def test_unknown_parent_rejected(self):
        with self.assertRaisesRegex(TypecheckError, "unknown parent guarantee 'Missing'"):
            compile("guarantee Child extends Missing { op(self: Self) -> Self }")

    def test_direct_and_indirect_cycles_rejected(self):
        for source in [
            "guarantee A extends A {}",
            "guarantee A extends B {}\nguarantee B extends C {}\nguarantee C extends A {}",
        ]:
            with self.subTest(source=source), self.assertRaisesRegex(TypecheckError, "cyclic guarantee inheritance"):
                compile(source)

    def test_inherited_method_redeclaration_rejected(self):
        source = PARENT + "guarantee Child extends Parent { parentMethod(self: Self) -> Self }"
        with self.assertRaisesRegex(TypecheckError, "redeclares inherited method 'parentMethod'"):
            compile(source)

    def test_equatable_does_not_imply_ord(self):
        source = (
            "sig needsOrd<T>(T,T) -> Ordering { require T guarantees Ord }\n"
            "func needsOrd(a: T,b: T) { return cmp<T>(a,b) }\n"
            'needsOrd<String>("x","y")'
        )
        with self.assertRaisesRegex(TypecheckError, "does not guarantee Ord"):
            compile(source)

    def test_invalid_parent_field_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            path.write_text(json.dumps({"guarantees": [
                {"name": "A", "extends": ["B"], "methods": []}
            ]}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Guarantee.extends must be str"):
                load_core_catalog_json(path)


if __name__ == "__main__":
    unittest.main()
