"""Regression tests for finite and correlated conditional failure coverage."""

import unittest

from ginger.errors import TypecheckError
from test_failure_contract import checked


class StructuralFailureCoverageTests(unittest.TestCase):
    def test_finite_bound_covers_unconditional_failure_through_sigtype_structure(self):
        # B1: Rule substitutes the conditional subject T with Box<U>.
        source = """
            type Box<T>
            typegroup I { Int }
            typegroup Boxes { Box<Int> }

            sigtype Rule<T,K>() -> Int {
                require K in I
                failure { IOErr when T in Boxes }
            }
            sig outer<U>: Rule<Box<U>,U>

            sig inner() -> Int { failure { IOErr } }
            func inner() { return 1 }
            func outer() { return inner() }

            let x: Int = outer<Int>()
        """
        checked(source)
        # A larger admitted domain makes the same conditional insufficient.
        partially_covered = source.replace("typegroup I { Int }",
                                           "typegroup I { Int, Float }")
        with self.assertRaisesRegex(TypecheckError, "undeclared failures: IOErr"):
            checked(partially_covered)
        # A different, equivalent spelling over K already worked.
        checked(source.replace("when T in Boxes", "when K in I"))

    def test_pair_correlation_is_preserved_in_coverage(self):
        # B2: Pair<U,V> is a correlated group member, never independent
        # candidate sets for U and V.
        source = """
            type Pair<A,B>
            typegroup Pairs { Pair<Int,String> }
            typegroup I { Int }

            sig inner<T>() -> Int { failure { IOErr when T in Pairs } }
            func inner() { return 1 }

            sig outer<U,V>() -> Int { failure { IOErr when U in I } }
            func outer() { return inner<Pair<U,V>>() }

            let x: Int = outer<Int,String>()
        """
        checked(source)
        checked(source.replace("let x: Int = outer<Int,String>()",
                               "let x: Int = outer<Float,String>()"))
        # The second candidate has a non-Int U, so U in I no longer covers it.
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source.replace("Pairs { Pair<Int,String> }",
                                   "Pairs { Pair<Int,String>, Pair<Float,String> }"))
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source.replace("failure { IOErr when U in I }",
                                   "failure { Never }"))

    def test_pair_correlation_survives_generic_relay(self):
        source = """
            type Pair<A,B>
            typegroup Pairs { Pair<Int,String> }
            typegroup I { Int }
            sig inner<T>() -> Int { failure { IOErr when T in Pairs } }
            func inner() { return 1 }
            sig outer<U,V>() -> Int { failure { IOErr when U in I } }
            func outer() { return inner<Pair<U,V>>() }
            sig relay<X,Y>() -> Int { failure { IOErr when X in I } }
            func relay() { return outer<X,Y>() }
            let x: Int = relay<Int,String>()
            let y: Int = relay<Float,String>()
        """
        checked(source)
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source.replace("Pairs { Pair<Int,String> }",
                                   "Pairs { Pair<Int,String>, Pair<Float,String> }"))

    def test_candidate_with_nested_opaque_thunk_is_not_discarded(self):
        # Guard against regression of the Codex P2 while changing coverage.
        source = """
            type Pair<A,B>
            sigtype Saved() -> Int { failure { Never } }
            typegroup Pairs { Pair<Int,Thunk<Saved>> }
            typegroup I { Int }
            sig inner<T>() -> Int { failure { IOErr when T in Pairs } }
            func inner() { return 1 }
            sig outer<U>() -> Int { failure { IOErr when U in I } }
            func outer() { return inner<Pair<U,Thunk<Saved>>>() }
            let x: Int = outer<Int>()
        """
        checked(source)
        with self.assertRaisesRegex(TypecheckError, "IOErr"):
            checked(source.replace("failure { IOErr when U in I }",
                                   "failure { Never }"))


if __name__ == "__main__":
    unittest.main()
