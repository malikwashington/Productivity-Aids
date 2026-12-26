import sys, os as _os; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
import monolith_pin as mp
src="def f(x=1, *a, y: int=2):\n    return [i for i in x]\nclass C:\n    z=1\nX=1\n"
p=mp.pin(src)
print(sys.version_info[:2], p.definitions, p.module_level_digest)
import oracle_independence as oi
print(len(oi.stdlib_names()))
