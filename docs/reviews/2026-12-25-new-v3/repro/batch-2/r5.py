import sys, os as _os, traceback; sys.path.insert(0, _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "..", "..", "..", "..", "..", "new-v3", "capabilities"))
import opaque_failure as of
try:
    try: raise RuntimeError("https://x/secret-id")
    except RuntimeError: of.clean_raise(ValueError,"/p/{id}","net")
except ValueError as e:
    out="".join(traceback.format_exception(type(e),e,e.__traceback__))
    print(sys.version_info[:2], "secret-id" in out, "During handling" in out, e.__context__)
    print(out)
