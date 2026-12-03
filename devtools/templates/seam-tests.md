# Seam tests

A seam is a place where one component's output becomes another's input: an extractor writing JSON a loader reads, a store a search tool queries, a record a renderer prints. Unit tests on each side can all pass while the two sides disagree about the shape in between, because each side's tests build the other side's data by hand. A seam gets three test files, in one folder named after the producer and the consumer:

```
tests/seams/<producer>_<consumer>/
    __init__.py
    test_front.py   the producer emits the contract
    test_back.py    the consumer accepts the stated shape and refuses anything else
    test_seam.py    real producer output crosses into the real consumer
```

- **Front** runs the real producer on a small input and asserts its output is exactly the contract: every key, type and order (`devtools.testkit.assert_matches`), not "contains". A field the producer adds without telling the consumer fails here.
- **Back** feeds the consumer a hand-built instance of the stated shape and asserts the exact result. Then it feeds tampered copies (a key missing, a wrong type, an out-of-range value, a digest that does not match) and asserts each is refused with the exact reason, and leaves no output behind. A consumer that quietly accepts a malformed input fails here.
- **Seam** connects the real producer to the real consumer, with nothing hand-built in between, and asserts the end-to-end result. Front and Back can both pass against a contract written down wrong; this one cannot.

Write the contract down once (a schema, a dataclass, a section of the spec), cite it in each file's docstring, and list the three files in the test map. If Back's hand-built input and Front's real output ever differ, the seam test is the one that says so.

## Skeleton

`tests/seams/extract_load/test_front.py`:

```python
"""Seam extract_load, producing end: extract() emits the document contract (spec 4.1)."""
import unittest

from devtools.testkit import assert_matches
from myproject.extract import extract

PAGE = "<p>Revenue rose.</p><table><tr><td>120</td></tr></table>"


class ExtractFrontTests(unittest.TestCase):
    def test_page_produces_the_exact_contract(self):
        assert_matches(self, extract(PAGE), {
            "version": 1,
            "blocks": [{"kind": "prose", "text": "Revenue rose."},
                       {"kind": "table", "rows": [["120"]]}],
        })
```

`tests/seams/extract_load/test_back.py`:

```python
"""Seam extract_load, consuming end: load() accepts the contract and refuses anything else."""
import copy
import tempfile
import unittest
from pathlib import Path

from myproject.load import LoadRefused, load

STATED = {"version": 1, "blocks": [{"kind": "prose", "text": "Revenue rose."}]}


class LoadBackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "store.sqlite"

    def test_accepts_the_stated_shape(self):
        load(STATED, self.out)
        self.assertTrue(self.out.exists())

    def test_refuses_tampered_input_with_the_exact_reason(self):
        cases = {
            "bad_version": lambda d: d.update(version=2),
            "missing_blocks": lambda d: d.pop("blocks"),
            "bad_block_kind": lambda d: d["blocks"][0].update(kind="image"),
        }
        for reason, tamper in cases.items():
            with self.subTest(reason):
                doc = copy.deepcopy(STATED)
                tamper(doc)
                with self.assertRaises(LoadRefused) as caught:
                    load(doc, self.out)
                self.assertEqual(caught.exception.reason, reason)
                self.assertFalse(self.out.exists())
```

`tests/seams/extract_load/test_seam.py`:

```python
"""Seam extract_load, crossing: real extract() output loads and reads back unchanged."""
import tempfile
import unittest
from pathlib import Path

from myproject.extract import extract
from myproject.load import load, read_back
from tests.seams.extract_load.test_front import PAGE


class ExtractLoadCrossingTests(unittest.TestCase):
    def test_real_output_crosses_into_the_real_loader(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "store.sqlite"
            emitted = extract(PAGE)
            load(emitted, out)
            self.assertEqual(read_back(out), emitted)
```

## In the test map

| Seam | Front | Back | Crossing |
|---|---|---|---|
| `extract_load` | `tests/seams/extract_load/test_front.py::ExtractFrontTests::test_page_produces_the_exact_contract` | `tests/seams/extract_load/test_back.py::LoadBackTests::test_refuses_tampered_input_with_the_exact_reason` | `tests/seams/extract_load/test_seam.py::ExtractLoadCrossingTests::test_real_output_crosses_into_the_real_loader` |
