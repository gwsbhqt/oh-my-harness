"""Tests for shared safe sizing and signature formatting in `python_repl_core.introspect`."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from python_repl_core.introspect import DISPLAY_BUDGET_CHARS, format_signature, measure_size


class IntrospectTests(unittest.TestCase):
    def test_format_signature_handles_type_checking_long_str_and_hostile_metaclass(self) -> None:
        calls: list[str] = []

        class HostileMeta(type):
            def __hash__(cls) -> int:
                calls.append("meta_hash")
                raise AssertionError("metaclass __hash__ invoked")

            def __eq__(cls, other: object) -> bool:
                calls.append("meta_eq")
                raise AssertionError("metaclass __eq__ invoked")

        class Arg(metaclass=HostileMeta):
            def __repr__(self) -> str:
                calls.append("repr")
                return "Arg()"

        ns: dict[str, object] = {"Arg": Arg}
        exec(
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n"
            "    from collections.abc import Sequence\n"
            "def f(xs: Sequence[str], /, a=2, b=Arg(), *, big=10**5000, txt='长' * 10000, flag: bool = False) -> int:\n"
            "    return len(xs)\n",
            ns,
        )
        fn = ns["f"]
        sig_e = format_signature("f", fn, default_mode="ellipsis")
        sig_t = format_signature("f", fn, default_mode="type")
        self.assertEqual(sig_e, "f(xs, /, a=2, b=..., *, big=..., txt=..., flag=False)")
        self.assertEqual(sig_t, "f(xs, /, a=2, b=<Arg>, *, big=<int>, txt=<str>, flag=False)")
        self.assertEqual(measure_size(Arg())["status"], "unknown")
        self.assertEqual(calls, [])

    def test_measure_size_distinguishes_length_chars_and_budget_safely(self) -> None:
        s_small = measure_size([1, 2, 3])
        self.assertEqual(s_small["type"], "list")
        self.assertEqual(s_small["length"], 3)
        self.assertEqual(s_small["chars"], 9)
        self.assertFalse(s_small["over_budget"])
        self.assertEqual(s_small["status"], "exact")

        s_over = measure_size([0] * 200_000)
        self.assertEqual(s_over["length"], 200_000)
        self.assertIsNone(s_over["chars"])
        self.assertTrue(s_over["over_budget"])
        self.assertEqual(s_over["status"], "over_budget")

        gen = (x for x in range(3))
        for unknown_val in (10**5000, gen):
            s_unk = measure_size(unknown_val)
            self.assertIsNone(s_unk["length"])
            self.assertIsNone(s_unk["chars"])
            self.assertIsNone(s_unk["over_budget"])
            self.assertEqual(s_unk["status"], "unknown")
        self.assertEqual(list(gen), [0, 1, 2])

        class CustomList(list):
            pass

        s_view = measure_size(CustomList([1, 2]), list_types=(CustomList,))
        self.assertEqual(s_view["type"], "CustomList")
        self.assertEqual(s_view["length"], 2)
        self.assertEqual(s_view["status"], "unknown")
        self.assertEqual(s_view["budget"], DISPLAY_BUDGET_CHARS)


if __name__ == "__main__":
    unittest.main()
