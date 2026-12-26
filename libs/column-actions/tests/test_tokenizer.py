"""column_actions.tokenizer: goldens recorded 2026-12-25 from the old _tokenizer.py copies."""
import unittest

import _libpath  # noqa: F401
from column_actions import tokenizer as tk

K = b"0123456789abcdef0123456789abcdef"


class TestTokenizer(unittest.TestCase):
    def test_tokenizer_golden(self):
        self.assertEqual(tk.token(K, "alice@example.com", "EMAIL"), "EMAIL_e2143b6a7492")
        self.assertEqual(tk.preserve(K, "4111111111111111", "CARD", keep_last=4), "0476530587831111")
        self.assertEqual(tk.shift_days(K, "cust-1", 30), 18)
        self.assertEqual(tk.key_fingerprint(K), "25d1d4867915")


if __name__ == "__main__":
    unittest.main()
